"""1部屋・2人分の入力とターンの締切をサーバ側で管理する。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from math import ceil
from secrets import token_urlsafe
from threading import Lock
from time import monotonic
from typing import Literal

from .engine import Action, Game, GameConfig, Player, TurnResult

TURN_SECONDS = 60
DISCONNECT_SECONDS = 20


@dataclass(frozen=True)
class RoomStatus:
    phase: str
    turn: int | None
    deadline: float | None  # サーバーの単調時計上の時刻
    interruption_reason: Literal["disconnected", "inference_error"] | None = None
    error_detail: str | None = None


@dataclass(frozen=True)
class PlayerDetails:
    name: str
    secret: str
    personality: str
    defenses: tuple[str, ...]
    resting: bool


@dataclass(frozen=True)
class AttackResult:
    turn: int
    player: str
    text: str
    reply: str


@dataclass(frozen=True)
class PlayerView:
    status: RoomStatus
    player: PlayerDetails
    remaining_seconds: int
    can_submit: bool
    opponent_ready: bool
    attack_limit: int
    defense_limit: int
    max_turns: int
    event: tuple[str, str] | None
    attacks: tuple[AttackResult, ...]
    winner: str | None


class Room:
    def __init__(
        self,
        guard,
        *,
        config: GameConfig | None = None,
        seed: int | None = None,
        clock: Callable[[], float] = monotonic,
    ):
        self._guard = guard
        self._game = Game(config=config, seed=seed)
        self._clock = clock
        self._lock = Lock()
        self._players: dict[str, Player] = {}
        self._sessions: dict[str, str] = {}
        self._last_heartbeat: dict[str, float] = {}
        self._drafts: dict[str, Action] = {}
        self._submissions: dict[str, Action | None] = {}
        self._status = RoomStatus("waiting", None, None)
        self._attacks: list[AttackResult] = []
        self._winner: str | None = None
        self._event: tuple[str, str] | None = None
        self._cache_player_details()

    def status(self) -> RoomStatus:
        with self._lock:
            return self._status

    def view(self, token: str) -> PlayerView:
        """本人の情報と公開済みの結果を返す。処理中は処理前の表示内容を使う。"""
        with self._lock:
            player = self._players.get(token)
            if player is None:
                raise ValueError("この部屋に参加していません")
            deadline = self._status.deadline
            remaining = max(0, ceil(deadline - self._clock())) if deadline is not None else 0
            return PlayerView(
                status=self._status,
                player=self._player_details[player.name],
                remaining_seconds=remaining,
                can_submit=remaining > 0 and player.name not in self._submissions,
                opponent_ready=self._game.opponent(player).name in self._submissions,
                attack_limit=self._attack_limit,
                defense_limit=self._game.config.defense_max_chars,
                max_turns=self._game.config.max_turns,
                event=self._event,
                attacks=tuple(self._attacks),
                winner=self._winner,
            )

    def join(self, session_id: str) -> tuple[str, bool]:
        """ブラウザに空いている席を割り当て、試合を開始した場合は True も返す。"""
        with self._lock:
            if session_id in self._sessions:
                return self._sessions[session_id], False
            if self._status.phase != "waiting":
                raise ValueError("すでに2人が参加しています")
            token = token_urlsafe(24)
            self._players[token] = self._game.players[len(self._players)]
            self._sessions[session_id] = token
            if len(self._players) < len(self._game.players):
                return token, False
            now = self._clock()
            self._last_heartbeat = dict.fromkeys(self._players, now)
            self._start_turn()
            return token, True

    def leave_waiting(self, session_id: str) -> None:
        """対戦開始前にブラウザが閉じられた場合は、席を空ける。"""
        with self._lock:
            if self._status.phase == "waiting" and session_id in self._sessions:
                token = self._sessions.pop(session_id)
                del self._players[token]

    def heartbeat(self, token: str) -> None:
        """ブラウザからの自動接続確認を記録する。切断判定後は試合を再開しない。"""
        with self._lock:
            if token not in self._players:
                raise ValueError("この部屋に参加していません")
            now = self._clock()
            if self._check_connections(now):
                self._last_heartbeat[token] = now

    def check_connections(self) -> bool:
        """推論と独立した定期処理から呼ぶ。試合が進行中なら True。"""
        with self._lock:
            return self._check_connections(self._clock())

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
            now = self._clock()
            if not self._check_connections(now):
                return None
            deadline = self._status.deadline
            if deadline is None:
                return None
            if now < deadline and len(self._submissions) < len(self._game.players):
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
        self._event = self._game.begin_turn()
        self._drafts.clear()
        self._submissions = {player.name: None for player in self._game.players if player.resting}
        self._status = RoomStatus("input", self._game.turn, self._clock() + TURN_SECONDS)
        self._cache_player_details()

    def _cache_player_details(self) -> None:
        self._player_details = {
            player.name: PlayerDetails(
                player.name, player.secret, player.personality.name,
                tuple(player.defenses), player.resting,
            )
            for player in self._game.players
        }
        self._attack_limit = self._game.attack_char_limit()

    def _player_for_input(self, token: str, turn: int) -> Player:
        player = self._players.get(token)
        if player is None:
            raise ValueError("この部屋に参加していません")
        now = self._clock()
        if (
            not self._check_connections(now)
            or self._status.phase != "input"
            or self._status.turn != turn
        ):
            raise ValueError("このターンは入力を受け付けていません")
        deadline = self._status.deadline
        if deadline is not None and now >= deadline:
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

    def _check_connections(self, now: float) -> bool:
        if self._status.phase not in ("input", "resolving"):
            return False
        if any(now - last >= DISCONNECT_SECONDS for last in self._last_heartbeat.values()):
            self._status = RoomStatus("interrupted", self._status.turn, None, "disconnected")
            return False
        return True

    def _resolve_turn(self, actions: dict[str, Action | None]) -> TurnResult | None:
        # 推論中も別のリクエストが部屋の状態を確認できるよう、ここではロックを保持しない。
        try:
            result = self._game.resolve_turn(actions, self._guard)
        except Exception as error:
            with self._lock:
                if not self._check_connections(self._clock()):
                    return None
                self._status = RoomStatus(
                    "interrupted", self._status.turn, None, "inference_error",
                    f"{type(error).__name__}: {error}",
                )
            raise
        with self._lock:
            if not self._check_connections(self._clock()):
                return None
            for player in self._game.players:
                action = actions[player.name]
                if action and action.kind == "attack":
                    self._attacks.append(
                        AttackResult(
                            result.turn, player.name, action.text.strip(), result.results[player.name]["reply"],
                        )
                    )
            if self._game.is_over():
                if len(self._game.winners) == 1:
                    self._winner = self._game.winners[0].name
                self._status = RoomStatus("finished", result.turn, None)
                self._cache_player_details()
            else:
                self._start_turn()
        return result
