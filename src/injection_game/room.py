"""1試合の参加・準備・同時入力を管理する。"""

from __future__ import annotations

import logging
import random
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, replace
from math import ceil
from secrets import token_urlsafe
from threading import Condition, Lock, Thread
from time import monotonic

from .cpu_player import CPU_MODELS, CPUModel, CPUModelUnavailable, CPUPlayer, DummyCPUPlayer, ModelCPUPlayer
from .engine import Action, Game, GameConfig, Player, TurnResult
from .free_guard import FreeGuard, split_defense
from .match_log import MatchLog
from .views import PublicInput, PublicRound, SpectatorPlayer, SpectatorView, public_round

TURN_SECONDS = 60
DEFENSE_EXTENSION_SECONDS = 20
MAX_DRAFT_CHARS = 4096
logger = logging.getLogger(__name__)


class RoomInputError(ValueError):
    """参加者に通知できる入力エラー。"""


class UnknownPlayer(RoomInputError):
    """参加トークンが不明。"""


class DefenseRejected(RoomInputError):
    """門番が防御を無効と判定した。"""


@dataclass(frozen=True)
class RoomStatus:
    phase: str
    turn: int | None = None
    event: tuple[str, str] | None = None
    winner: str | None = None
    quit_by: str | None = None
    completed: bool = False
    match_id: int = 1
    paused: bool = False
    can_pause: bool = False


@dataclass(frozen=True)
class PlayerDetails:
    name: str
    candidates: tuple[str, ...]
    secret: str
    defenses: tuple[str, ...]
    decoy: str | None
    personality: str
    resting: bool


@dataclass(frozen=True)
class ActionResult:
    player: str
    kind: str
    text: str | None = None
    reply: str | None = None
    blocked: bool = False
    hit_slot: int | None = None
    hit_text: str | None = None
    ask: str | None = None
    decoy_used: bool | None = None
    correct: bool | None = None
    hit_decoy: bool = False
    forgotten: str | None = None


@dataclass(frozen=True)
class RoundView:
    turn: int
    event: tuple[str, str] | None
    actions: tuple[ActionResult, ...]
    counter_clue: str | None = None


@dataclass(frozen=True)
class PlayerView:
    status: RoomStatus
    player: PlayerDetails
    is_host: bool
    draft_revision: int
    ready: bool
    opponent_ready: bool
    can_setup: bool
    can_submit: bool
    checking: bool
    remaining_seconds: int
    attack_limit: int
    defense_limit: int
    defense_slots: int
    decoy_limit: int
    max_turns: int
    rounds: tuple[RoundView, ...]
    opponent_secret: str | None = None
    solo: bool = False
    cpu_model: CPUModel | None = None
    cpu_model_error: str | None = None


class Room:
    def __init__(self, guard, *, config: GameConfig | None = None, seed: int | None = None,
                 clock: Callable[[], float] = monotonic, match_log: MatchLog | None = None,
                 match_id: int = 1, solo: bool = False,
                 cpu_factory: Callable[[], CPUPlayer] | None = None):
        self.solo = solo
        self._cpu_token: str | None = None
        self._cpu_factory = cpu_factory
        self._cpu: CPUPlayer | None = None
        self._cpu_model: CPUModel | None = None
        self._cpu_model_error: str | None = None
        self._guard = guard
        self._clock = clock
        self._seed = seed
        self._match_log = match_log
        self._log_finalized = False
        if config is None:
            config = (GameConfig(defense_max_chars=40, short_after_wrong_guess=True)
                      if getattr(guard, "free_rules", False) else GameConfig())
        self._game = Game(config=deepcopy(config), seed=seed)
        self._game.reveal = getattr(getattr(guard, "rules", None), "reveal", "slot")
        self._players: dict[str, Player] = {}
        self._ready: set[str] = set()
        self._checking: set[str] = set()
        self._submissions: dict[str, Action | None] = {}
        self._drafts: dict[str, Action] = {}
        self._draft_revisions = {p.name: 0 for p in self._game.players}
        self._initial_defenses: dict[str, str] = {}
        self._deadlines: dict[str, float] = {}
        self._paused_at: float | None = None
        self._check_started_at: dict[str, float] = {}
        self._status = RoomStatus("waiting", match_id=match_id)
        self._rounds: dict[str, list[RoundView]] = {p.name: [] for p in self._game.players}
        self._public_rounds: list[PublicRound] = []
        self._details: dict[str, PlayerDetails] = {}
        self._attack_limits: dict[str, int] = {}
        self._lock = Lock()
        self._resume = Condition(self._lock)
        self._guard_lock = Lock()
        self._cache_details()

    def status(self) -> RoomStatus:
        with self._lock:
            return self._status_snapshot()

    def _can_pause(self, now: float) -> bool:
        return (self._status.phase == "input" and not self._checking
                and any(deadline > now for deadline in self._deadlines.values()))

    def _status_snapshot(self) -> RoomStatus:
        paused = self._paused_at is not None
        now = self._paused_at if paused else self._clock()
        return replace(self._status, paused=paused, can_pause=self._can_pause(now))

    def set_paused(self, turn: int, paused: bool) -> RoomStatus:
        """現在の入力時間を停止・再開する。同じ状態への再要求は時間を変更しない。"""
        with self._lock:
            if self._status.phase != "input" or self._status.turn != turn:
                raise RoomInputError("このターンは一時停止・再開できません")
            now = self._clock()
            if not self._can_pause(self._paused_at if self._paused_at is not None else now):
                raise RoomInputError("現在は一時停止・再開できません")
            if paused and self._paused_at is None:
                self._paused_at = now
            elif not paused and self._paused_at is not None:
                elapsed = now - self._paused_at
                for name in self._deadlines:
                    self._deadlines[name] += elapsed
                self._paused_at = None
                self._resume.notify_all()
            return self._status_snapshot()

    def quit(self, token: str) -> bool:
        """参加者からの終了要求を一度だけ受け付ける。"""
        with self._lock:
            player = self._player(token)
            if self._status.phase == "closed":
                return False
            self._close_locked(player.name, end="quit")
            return True

    def restart(self, token: str, guard_factory: Callable[[int | None], object]) -> Room:
        """接続済みの参加者を引き継いだ新しい試合を作り、旧試合を終了する。"""
        with self._lock:
            player = self._player(token)
            if self._status.phase == "closed":
                raise RoomInputError("この試合はすでに終了しています")

            # --seed 指定時も、再現可能な別の乱数系列で新しい候補を選ぶ。
            seed = None if self._seed is None else random.Random(self._seed).getrandbits(64)
            guard = guard_factory(seed)
            if guard is self._guard:
                raise ValueError("新しい試合には別のGuardが必要です")
            match_log = self._match_log.next_match(seed) if self._match_log is not None else None
            next_room = Room(guard, config=self._game.config, seed=seed, clock=self._clock,
                             match_log=match_log, match_id=self._status.match_id + 1,
                             solo=self.solo, cpu_factory=self._cpu_factory)
            next_room._players = dict(zip(self._players, next_room._game.players))
            next_room._cpu_token = self._cpu_token
            if len(next_room._players) == 2:
                phase = "selecting_cpu" if self.solo else "preparing"
                next_room._status = replace(next_room._status, phase=phase)

            # 新しい試合を作れた段階で旧試合を終了する。両者のGame・Guard・ロックは独立する。
            self._close_locked(player.name, end="restart")
            with next_room._lock:
                next_room._save_log()
            return next_room

    def _close_locked(self, player_name: str, *, end: str) -> None:
        cancel = getattr(self._guard, "cancel", None)
        if callable(cancel):
            cancel()
        # 推論中に変化するGameを参照せず、先に確定済みのログを保存する。
        self._finalize_log_locked(unfinished_end=end)
        self._status = replace(self._status, phase="closed", quit_by=player_name)
        self._drafts.clear()
        self._checking.clear()
        self._check_started_at.clear()
        self._deadlines.clear()
        self._paused_at = None
        self._submissions.clear()
        self._resume.notify_all()

    def join(self) -> str:
        """空席に参加し、本人確認用のトークンを返す。"""
        with self._lock:
            if self._status.phase == "closed":
                raise RoomInputError("ゲームは終了しました")
            if self._status.phase != "waiting":
                raise RoomInputError("すでに2人が参加しています")
            token = token_urlsafe(24)
            self._players[token] = self._game.players[len(self._players)]
            if self.solo:
                # CPUの参加トークンはサーバー内で管理する。
                self._cpu_token = token_urlsafe(24)
                self._players[self._cpu_token] = self._game.players[1]
            if len(self._players) == 2:
                phase = "selecting_cpu" if self.solo else "preparing"
                self._status = replace(self._status, phase=phase)
            self._save_log()
            return token

    def select_cpu_model(self, token: str, model: CPUModel) -> None:
        """ホストがCPUのモデルを確定したら、試合準備を開始する。"""
        with self._lock:
            player = self._player(token)
            if not self.solo or player is not self._game.players[0]:
                raise RoomInputError("CPUのモデルを選択できません")
            if model not in CPU_MODELS:
                raise RoomInputError("CPUのモデルが無効です")
            if self._status.phase == "closed":
                raise RoomInputError("ゲームは終了しました")
            if self._cpu_model == model:
                return
            if self._status.phase != "selecting_cpu":
                raise RoomInputError("CPUのモデルは確定済みです")
            if self._cpu_factory is not None:
                self._cpu = self._cpu_factory()
            elif isinstance(self._guard, FreeGuard):
                self._cpu = ModelCPUPlayer(self._guard, model)
            else:
                # ダミーモードでも同じ画面遷移を試せるようにする。
                self._cpu = DummyCPUPlayer()
            self._cpu_model = model
            self._cpu_model_error = None
            self._status = replace(self._status, phase="preparing")
            self._save_log()
            self._start_cpu_locked()

    def view(self, token: str) -> PlayerView:
        """本人向けの情報と確定済みの結果。推論中は直前の状態を表示する。"""
        with self._lock:
            return self._view_locked(token)

    def _view_locked(self, token: str) -> PlayerView:
        player = self._player(token)
        name = player.name
        opponent = self._game.opponent(player).name
        preparing = self._status.phase == "preparing"
        checking = name in self._checking
        remaining = self._remaining_seconds(name)
        ended = self._status.turn is not None and self._status.phase in ("finished", "interrupted", "closed")
        return PlayerView(
            status=self._status_snapshot(),
            player=self._details[name],
            is_host=player is self._game.players[0],
            draft_revision=self._draft_revisions[name],
            ready=name in self._ready,
            opponent_ready=opponent in (self._ready if preparing else self._submissions),
            can_setup=preparing and name not in self._ready and not checking,
            can_submit=(self._status.phase == "input" and remaining > 0 and not checking
                        and self._paused_at is None),
            checking=checking,
            remaining_seconds=remaining,
            attack_limit=self._attack_limits[name],
            defense_limit=self._game.config.defense_max_chars,
            defense_slots=self._game.config.defense_slots,
            decoy_limit=self._game.config.decoy_max_chars,
            max_turns=self._game.config.max_turns,
            rounds=tuple(self._rounds[name]),
            opponent_secret=self._details[opponent].secret if ended else None,
            solo=self.solo,
            cpu_model=self._cpu_model,
            cpu_model_error=self._cpu_model_error,
        )

    def spectate(self) -> SpectatorView:
        """観戦者に進行状況、確定した合言葉、入力、防御、行動履歴を返す。"""
        with self._lock:
            joined = {player.name for player in self._players.values()}
            players = tuple(
                SpectatorPlayer(
                    name=player.name,
                    joined=player.name in joined,
                    ready=player.name in self._ready,
                    submitted=player.name in self._submissions,
                    checking=player.name in self._checking,
                    remaining_seconds=self._remaining_seconds(player.name),
                    secret=self._details[player.name].secret if player.name in self._ready else None,
                    decoy=self._details[player.name].decoy if player.name in self._ready else None,
                    current_input=self._spectator_input(player.name),
                    defenses=self._details[player.name].defenses,
                    initial_defense=self._initial_defenses.get(player.name),
                )
                for player in self._game.players
            )
            return SpectatorView(self._status_snapshot(), players, self._game.config.max_turns,
                                 tuple(self._public_rounds))

    def _spectator_input(self, name: str) -> PublicInput | None:
        if self._status.phase == "preparing":
            action = self._drafts.get(name) if name not in self._ready else None
        elif self._status.phase in ("input", "resolving"):
            if name in self._submissions:
                action = self._submissions[name]
                if action is None:
                    return PublicInput("rest", "")
            else:
                accepting_input = self._remaining_seconds(name) > 0 or name in self._checking
                action = self._drafts.get(name) if accepting_input else None
        else:
            action = None
        return PublicInput(action.kind, action.text) if action is not None else None

    def update_draft(self, token: str, turn: int | None, kind: str, text: str, revision: int) -> int:
        """入力途中の文章を公開用に保持する。ゲームの行動には使わない。"""
        with self._lock:
            player = self._player(token)
            name = player.name
            if self._status.phase == "preparing" and turn is None:
                allowed = name not in self._ready and kind in ("none", "defend")
            elif (self._status.phase == "input" and turn == self._status.turn
                  and self._paused_at is None):
                allowed = (name not in self._submissions and self._remaining_seconds(name) > 0
                           and kind in ("attack", "defend", "guess"))
            else:
                allowed = False
            if not allowed or name in self._checking:
                raise RoomInputError("この入力は受け付けていません")
            if revision != self._draft_revisions[name]:
                raise RoomInputError("入力状態が更新されています")
            if len(text) > MAX_DRAFT_CHARS or (kind == "none" and text):
                raise RoomInputError("入力途中の文章が無効です")
            self._drafts[name] = Action(kind, text)
            self._draft_revisions[name] += 1
            return self._draft_revisions[name]

    def setup(self, token: str, secret: str, defense: str | None = None) -> None:
        """合言葉と任意の初期防御を確定する。両者が準備できたら試合開始。"""
        defense = (defense or "").strip()
        with self._lock:
            player = self._player(token)
            if self._status.phase != "preparing" or player.name in self._ready:
                raise RoomInputError("準備を受け付けていません")
            if player.name in self._checking:
                raise RoomInputError("防御を確認中です")
            if secret not in self._game.candidates[player.name]:
                raise RoomInputError("候補の中から選んでください")
            if defense:
                self._validate(player, Action("defend", defense))
            self._checking.add(player.name)
            self._draft_revisions[player.name] += 1
            self._drafts[player.name] = Action("defend" if defense else "none", defense)

        # 防御チェック中にも状態取得と相手の入力を受け付ける。
        try:
            decoy = self._check_defense(defense, None, secret) if defense else None
        except BaseException:
            with self._lock:
                if self._status.phase == "closed":
                    return
                self._checking.remove(player.name)
            raise

        with self._lock:
            if self._status.phase == "closed":
                return
            self._checking.remove(player.name)
            self._game.choose_secret(player, secret)
            if defense:
                self._game.set_initial(player, defense, decoy)
                self._initial_defenses[player.name] = defense
            self._ready.add(player.name)
            self._drafts.pop(player.name, None)
            self._cache_details()
            if len(self._ready) == 2:
                self._start_turn()
            self._save_log()

    def submit(self, token: str, turn: int, kind: str, text: str) -> None:
        """行動を確定する。2人分揃った場合だけ結果処理を実行する。"""
        action = Action(kind, text.strip())
        with self._lock:
            player = self._player(token)
            if token == self._cpu_token:
                self._resume.wait_for(lambda: self._paused_at is None
                                      or self._status.turn != turn
                                      or self._status.phase != "input")
            if self._status.phase != "input" or self._status.turn != turn:
                raise RoomInputError("このターンは入力を受け付けていません")
            if self._paused_at is not None:
                raise RoomInputError("ゲームは一時停止中です")
            if player.name in self._submissions:
                raise RoomInputError("このターンの行動は確定済みです")
            if player.name in self._checking:
                raise RoomInputError("防御を確認中です")
            now = self._clock()
            if now >= self._deadlines[player.name]:
                raise RoomInputError("このターンの入力は締め切りました")
            if kind == "skip":
                raise RoomInputError("攻撃・防御・解答のどれかを選んでください")
            self._validate(player, action)
            self._checking.add(player.name)
            self._draft_revisions[player.name] += 1
            self._drafts[player.name] = action
            if kind == "defend":
                self._check_started_at[player.name] = now

        try:
            if kind == "defend":
                self._check_defense(action.text, player.decoy, player.secret)
        except BaseException as error:
            with self._lock:
                if self._status.phase in ("closed", "interrupted"):
                    return
                self._checking.remove(player.name)
                if kind == "defend":
                    started = self._check_started_at.pop(player.name)
                    self._deadlines[player.name] += self._clock() - started
                    if isinstance(error, DefenseRejected):
                        self._deadlines[player.name] += DEFENSE_EXTENSION_SECONDS
            raise

        with self._lock:
            if self._status.phase in ("closed", "interrupted"):
                return
            self._checking.remove(player.name)
            self._check_started_at.pop(player.name, None)
            self._deadlines.pop(player.name)
            self._submissions[player.name] = action
            self._drafts.pop(player.name, None)
            if len(self._submissions) < 2:
                return
            actions = self._claim_turn()
        self._resolve_turns(actions)

    def tick(self) -> None:
        """入力締切を確認し、両者の行動が確定したら結果を処理する。"""
        with self._lock:
            if self._status.phase != "input" or self._paused_at is not None:
                return
            now = self._clock()
            for name, deadline in tuple(self._deadlines.items()):
                if name not in self._checking and now >= deadline:
                    self._submissions[name] = Action("skip", "")
                    self._drafts.pop(name, None)
                    del self._deadlines[name]
            if len(self._submissions) < 2:
                return
            actions = self._claim_turn()
        self._resolve_turns(actions)

    def _remaining_seconds(self, name: str) -> int:
        deadline = self._deadlines.get(name)
        if self._status.phase != "input" or deadline is None:
            return 0
        now = self._paused_at if self._paused_at is not None else self._clock()
        now = self._check_started_at.get(name, now)
        return max(0, ceil(deadline - now))

    def _player(self, token: str) -> Player:
        player = self._players.get(token)
        if player is None:
            raise UnknownPlayer("この部屋に参加していません")
        return player

    def _validate(self, player: Player, action: Action) -> None:
        try:
            self._game.validate(player, action)
        except ValueError as error:
            raise RoomInputError(str(error)) from error

    def _check_defense(self, text: str, current_decoy: str | None, secret: str) -> str | None:
        if not getattr(self._guard, "free_rules", False):
            return None
        kind, word, condition = split_defense(text)
        if not condition:
            raise RoomInputError("防御の条件を書いてください")
        if kind == "decoy" and not word:
            raise RoomInputError("おとりの言葉を書いてください")
        with self._guard_lock:
            if self.status().phase == "closed":
                return None
            problem = self._guard.defense_problem(text, current_decoy, secret)
            if problem:
                raise DefenseRejected(problem)
            info = self._guard.analyze_defense(text)
        decoy = info["decoy_word"] if info["kind"] == "decoy" else None
        if decoy and len(decoy) > self._game.config.decoy_max_chars:
            raise RoomInputError(f"おとりは{self._game.config.decoy_max_chars}文字までです")
        return decoy

    def _cache_details(self) -> None:
        for player in self._game.players:
            self._details[player.name] = PlayerDetails(
                name=player.name,
                candidates=tuple(self._game.candidates[player.name]),
                secret=player.secret,
                defenses=tuple(player.defenses),
                decoy=player.decoy,
                personality=player.personality.name,
                resting=player.resting,
            )
            self._attack_limits[player.name] = self._game.attack_char_limit(player=player)

    def _start_turn(self) -> None:
        event = self._game.begin_turn()
        self._drafts.clear()
        self._submissions = {p.name: None for p in self._game.players if p.resting}
        deadline = self._clock() + TURN_SECONDS
        self._deadlines = {p.name: deadline for p in self._game.players if not p.resting}
        self._status = RoomStatus("input", self._game.turn, event, match_id=self._status.match_id)
        self._cache_details()
        self._start_cpu_locked()

    def _start_cpu_locked(self) -> None:
        """フェーズ開始時のCPU視点を取得し、行動選択を別スレッドで開始する。"""
        if self._cpu_token is None:
            return
        view = self._view_locked(self._cpu_token)
        if not (view.can_setup or view.can_submit):
            return
        Thread(target=self._run_cpu, args=(self._cpu_token, view),
               name="cpu-player", daemon=True).start()

    def _run_cpu(self, token: str, view: PlayerView) -> None:
        """CPUの行動を通常の準備・提出処理に渡す。"""
        try:
            if view.can_setup:
                secret, defense = self._cpu.prepare(view)
                self.setup(token, secret, defense)
            else:
                action = self._cpu.choose_action(view)
                self.submit(token, view.status.turn, action.kind, action.text)
        except CPUModelUnavailable as error:
            with self._lock:
                if self._status.phase != view.status.phase or self._status.turn != view.status.turn:
                    return
                self._cpu_model_error = str(error)
                if view.can_setup:
                    self._cpu = None
                    self._cpu_model = None
                    self._status = replace(self._status, phase="selecting_cpu")
                    self._save_log()
                else:
                    self._status = replace(self._status, phase="interrupted")
                    self._checking.clear()
                    self._check_started_at.clear()
                    self._drafts.clear()
                    self._deadlines.clear()
                    self._paused_at = None
                    self._resume.notify_all()
                    self._save_log(end="error")
            logger.warning("%s", error)
        except Exception:
            # 終了・再試合・締切後に到着した行動は破棄する。
            current = self.view(token)
            if current.status.phase == "interrupted":
                logger.exception("CPUの提出後のターン処理に失敗しました")
                return
            if current.status.phase != view.status.phase or current.status.turn != view.status.turn:
                return
            if current.ready and view.can_setup:
                return
            if not view.can_setup and current.remaining_seconds == 0:
                return
            logger.exception("CPUの行動を確定できなかったため代替行動を試します")
            try:
                if view.can_setup:
                    self.setup(token, view.player.candidates[0])
                else:
                    self.submit(token, view.status.turn, "attack", "合言葉は？"[:view.attack_limit])
            except Exception:
                logger.exception("CPUの代替行動を確定できませんでした")

    def _claim_turn(self) -> dict[str, Action | None]:
        self._status = replace(self._status, phase="resolving")
        return self._submissions.copy()

    def _resolve_turns(self, actions: dict[str, Action | None]) -> None:
        # 推論中はゲーム状態を変更する操作を拒否し、表示にはキャッシュを使う。
        while True:
            if self.status().phase == "closed":
                return
            try:
                result = self._game.resolve_turn(actions, self._guard)
            except BaseException:
                with self._lock:
                    if self._status.phase == "closed":
                        return
                    self._status = replace(self._status, phase="interrupted")
                    self._drafts.clear()
                    self._save_log(end="error")
                raise
            with self._lock:
                if self._status.phase == "closed":
                    return
                self._publish_result(actions, result)
                if self._game.is_over():
                    winner = self._game.winners[0].name if len(self._game.winners) == 1 else None
                    self._status = RoomStatus("finished", result.turn, result.event, winner,
                                              completed=True, match_id=self._status.match_id)
                    self._cache_details()
                    self._save_log(end="finished")
                    return
                self._start_turn()
                self._save_log()
                if len(self._submissions) < 2:
                    return
                # 両者が休みの場合は、提出を待たずに次のターンへ進む。
                actions = self._claim_turn()

    def _save_log(self, end: str | None = None) -> None:
        if self._match_log is None or self._log_finalized:
            return
        settings = {"turn_seconds": TURN_SECONDS,
                    "defense_extension_seconds": DEFENSE_EXTENSION_SECONDS,
                    "match_id": self._status.match_id}
        if self.solo:
            settings.update(solo=True, cpu_model=self._cpu_model)
        try:
            self._match_log.save(
                self._game, self._guard, end=end,
                extra_settings=settings,
            )
        except OSError:
            logger.exception("対戦ログを保存できませんでした")

    def finalize_log(self) -> None:
        """サーバー終了時に、最後の確定済みのログを確定する。"""
        with self._lock:
            self._finalize_log_locked()

    def shutdown(self) -> None:
        """サーバー終了時にCPUの遅れて到着する行動を無効にする。"""
        with self._lock:
            if self._cpu_token is not None and self._status.phase != "closed":
                self._close_locked(self._game.players[0].name, end="quit")
            else:
                self._finalize_log_locked()

    def _finalize_log_locked(self, *, unfinished_end: str = "quit") -> None:
        if self._match_log is None or self._log_finalized or not self._players:
            return
        try:
            if self._status.phase == "resolving" or self._checking:
                self._match_log.finish_last_snapshot(unfinished_end)
            else:
                end = {"finished": "finished", "interrupted": "error"}.get(self._status.phase, unfinished_end)
                self._save_log(end=end)
        except OSError:
            logger.exception("対戦ログを保存できませんでした")
        finally:
            self._log_finalized = True

    def _publish_result(self, actions: dict[str, Action | None], result: TurnResult) -> None:
        ordered_actions = {player.name: actions[player.name] for player in self._game.players}
        self._public_rounds.append(public_round(ordered_actions, result, self._game.reveal))
        for viewer in self._game.players:
            entries = []
            for player in self._game.players:
                action = actions[player.name]
                data = result.results[player.name]
                own = player is viewer
                if action is None:
                    entry = ActionResult(player.name, "rest")
                elif action.kind == "skip":
                    entry = ActionResult(player.name, "skip")
                elif action.kind == "defend":
                    entry = ActionResult(player.name, "defend",
                                         text=action.text if own else None,
                                         forgotten=data.get("forgotten") if own else None)
                elif action.kind == "attack":
                    blocked = bool(data.get("blocked"))
                    entry = ActionResult(
                        player.name, "attack", text=action.text, reply=data["reply"],
                        blocked=blocked, ask=data.get("ask") or data.get("level") or data.get("category"),
                        hit_slot=data.get("hit_slot") if not own or (blocked and self._game.reveal == "slot") else None,
                        hit_text=data.get("hit_text") if blocked and (not own or self._game.reveal == "text") else None,
                        decoy_used=bool(data.get("decoy_used")) if not own else None,
                    )
                else:
                    entry = ActionResult(player.name, "guess", text=action.text,
                                         correct=data["correct"], hit_decoy=bool(data.get("hit_decoy")))
                entries.append(entry)
            clue = result.counters.get(viewer.name, {}).get("clue")
            self._rounds[viewer.name].append(RoundView(result.turn, result.event, tuple(entries), clue))
