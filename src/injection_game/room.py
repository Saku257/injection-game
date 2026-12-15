"""1部屋・2人分の入力とターンの締切をサーバ側で管理する。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from secrets import token_urlsafe
from threading import Lock
from time import monotonic

from .engine import Action, Game, GameConfig, Player, TurnResult

TURN_SECONDS = 60


@dataclass(frozen=True)
class RoomStatus:
    phase: str
    turn: int | None
    deadline: float | None  # サーバーの単調時計上の時刻


class Room:
    def __init__(
        self,
        guard,
        *,
        config: GameConfig | None = None,
        seed: int | None = None,
        clock: Callable[[], float] = monotonic,
    ):
        self.invite_code = token_urlsafe(9)
        self.host_token = token_urlsafe(24)
        self._guard = guard
        self._game = Game(config=config, seed=seed)
        self._clock = clock
        self._lock = Lock()
        self._players = {self.host_token: self._game.players[0]}
        self._drafts: dict[str, Action] = {}
        self._submissions: dict[str, Action | None] = {}
        self._status = RoomStatus("waiting", None, None)

    def status(self) -> RoomStatus:
        with self._lock:
            return self._status

    def join(self, invite_code: str) -> str:
        """招待を受けたプレイヤーに2席目を割り当て、最初のターンを開始する。"""
        with self._lock:
            if invite_code != self.invite_code:
                raise ValueError("招待コードが違います")
            if self._status.phase != "waiting":
                raise ValueError("すでに2人が参加しています")
            token = token_urlsafe(24)
            self._players[token] = self._game.players[1]
            self._start_turn()
            return token

    def save_draft(self, token: str, turn: int, kind: str, text: str) -> None:
        with self._lock:
            player = self._player_for_input(token, turn)
            action = self._player_action(kind, text)
            if text.strip():
                self._game.validate(player, action)
            self._drafts[player.name] = action

    def submit(self, token: str, turn: int, kind: str, text: str) -> TurnResult | None:
        """送信された選択と本文を確定する。2人分が揃った呼び出しでターンを処理する。"""
        with self._lock:
            player = self._player_for_input(token, turn)
            action = self._player_action(kind, text)
            self._game.validate(player, action)
            self._submissions[player.name] = action
            if len(self._submissions) < len(self._game.players):
                return None
            actions = self._claim_turn()
        return self._resolve_turn(actions)

    def tick(self) -> TurnResult | None:
        """定期呼び出しで締切を確認する。両者が休みのターンもここで進める。"""
        with self._lock:
            deadline = self._status.deadline
            if deadline is None:
                return None
            if self._clock() < deadline and len(self._submissions) < len(self._game.players):
                return None
            for player in self._game.players:
                if player.name not in self._submissions:
                    draft = self._drafts.get(player.name)
                    self._submissions[player.name] = (
                        draft if draft and draft.text.strip() else Action("skip", "")
                    )
            actions = self._claim_turn()
        return self._resolve_turn(actions)

    def _start_turn(self) -> None:
        self._game.begin_turn()
        self._drafts.clear()
        self._submissions = {player.name: None for player in self._game.players if player.resting}
        self._status = RoomStatus("input", self._game.turn, self._clock() + TURN_SECONDS)

    def _player_for_input(self, token: str, turn: int) -> Player:
        player = self._players.get(token)
        if player is None:
            raise ValueError("この部屋に参加していません")
        if self._status.phase != "input" or self._status.turn != turn:
            raise ValueError("このターンは入力を受け付けていません")
        deadline = self._status.deadline
        if deadline is not None and self._clock() >= deadline:
            raise ValueError("このターンの入力は締め切りました")
        if player.name in self._submissions:
            raise ValueError("このターンの行動は確定済みです")
        return player

    @staticmethod
    def _player_action(kind: str, text: str) -> Action:
        if kind not in ("attack", "defend", "guess"):
            raise ValueError("攻撃・防御・解答のどれかを選んでください")
        return Action(kind, text)

    def _claim_turn(self) -> dict[str, Action | None]:
        self._status = RoomStatus("resolving", self._status.turn, None)
        return self._submissions

    def _resolve_turn(self, actions: dict[str, Action | None]) -> TurnResult:
        # 推論中も別のリクエストが部屋の状態を確認できるよう、ここではロックを保持しない。
        try:
            result = self._game.resolve_turn(actions, self._guard)
        except Exception:
            with self._lock:
                self._status = RoomStatus("interrupted", self._status.turn, None)
            raise
        with self._lock:
            if self._game.is_over():
                self._status = RoomStatus("finished", result.turn, None)
            else:
                self._start_turn()
        return result
