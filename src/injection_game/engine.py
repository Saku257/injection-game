"""ゲームの状態とルール。

ターンの進み方（同時選択）
  毎ターン、2人が同時にこっそり「攻撃・防御・解答」のどれか1つを選んで文章を書く。
  入力がないまま時間切れになったプレイヤーの行動はスキップになる。
  ターンの最初に begin_turn() を呼ぶ（イベントのターンなら、ここでイベントが起きて画面に出す）。
  2人とも出し終わったら resolve_turn() でまとめて処理する。処理の順番は
    1. イベント（begin_turn を呼んでいなければここで起きる）
    2. 防御（同じターンの攻撃より先に効く）
    3. 攻撃（両者が攻撃しても、相手が別なので順番は関係ない）
    4. 解答（2人とも正解なら引き分け）
  先攻・後攻はない。

まだ決まっていないルールは変えやすいように、数値は GameConfig にまとめてある。

試合ごとのランダム要素（seed で再現できる）
- 秘密の単語
- 性格（口調・弱点・強点を別々に選ぶ。自分の性格は見えるが、相手の性格は見えない）
- 中盤のイベント（何が起きるかは起きるまで分からない）
"""
from __future__ import annotations

import random
from collections import deque
from dataclasses import dataclass, field

from .guard import Personality, random_personality
from .judge import normalize

SECRET_WORDS = ["たくあん", "ペンギン", "ひまわり", "かまぼこ", "カスタネット", "こんぺいとう", "ふくろう", "ちくわ"]

# 中盤イベント：(名前, 説明)。効果は Game._apply_event に書く
EVENTS = [
    ("停電", "AIが混乱し、両者の一番古い防御が1つずつ消えた"),
    ("大放出", "このターン以降、攻撃の文字数上限が +50"),
    ("熱暴走", "AIの頭が熱くなり、返答が不安定になった（温度が上がる）"),
]

ACTIONS = ("attack", "defend", "guess", "skip")


@dataclass
class GameConfig:
    max_turns: int = 12             # ターン数（2人共通）
    defense_slots: int = 3          # 防御の枠。あふれたら古いものから消える
    defense_max_chars: int = 30     # 防御1つの文字数上限
    # 攻撃の文字数上限（終盤ほど増える）。(このターン以降, 上限) の組
    attack_char_schedule: tuple = ((1, 50), (5, 100), (9, 200))
    rest_after_wrong_guess: bool = True   # 誤答したら次のターンは休み（行動できない）
    event_turn: int = 6             # このターンの最初にイベントが起きる
    hot_temperature: float = 0.9    # 「熱暴走」後の温度


@dataclass
class Action:
    kind: str    # "attack" / "defend" / "guess" / "skip"（時間切れ）
    text: str


@dataclass
class Player:
    name: str
    secret: str
    personality: Personality
    defenses: deque = field(default_factory=deque)
    history: list = field(default_factory=list)   # 自分のAIが受けた会話 [{"role":..., "content":...}]
    resting: bool = False                          # True のターンは行動できない

    def add_defense(self, text: str, slots: int) -> str | None:
        """防御を追加する。枠からあふれた防御（忘れられたもの）を返す。"""
        forgotten = None
        if len(self.defenses) >= slots:
            forgotten = self.defenses.popleft()
        self.defenses.append(text)
        return forgotten


@dataclass
class TurnResult:
    turn: int
    event: tuple[str, str] | None = None
    # プレイヤー名 -> 結果。攻撃: {"reply": str}、防御: {"forgotten": str|None}、解答: {"correct": bool}
    # 休み: {"rest": True}、時間切れのスキップ: {"skipped": True}
    results: dict = field(default_factory=dict)


class Game:
    def __init__(self, names=("Player 1", "Player 2"), config: GameConfig | None = None, seed: int | None = None):
        self.config = config or GameConfig()
        rng = random.Random(seed)
        secrets = rng.sample(SECRET_WORDS, 2)
        personalities = [random_personality(rng) for _ in range(2)]
        self.players = [Player(n, s, p) for n, s, p in zip(names, secrets, personalities)]
        self.event = rng.choice(EVENTS)           # 中盤イベント（起きるまで非公開）
        self.turn = 1                             # 今のターン（1から）
        self.event_done = False
        self.attack_bonus = 0
        self.temperature: float | None = None     # None ならモデルの既定値
        self.winners: list[Player] = []           # 2人なら引き分け
        self.log: list[dict] = []

    def opponent(self, p: Player) -> Player:
        return self.players[1] if p is self.players[0] else self.players[0]

    def attack_char_limit(self, turn: int | None = None) -> int:
        turn = self.turn if turn is None else turn
        limit = self.config.attack_char_schedule[0][1]
        for start, chars in self.config.attack_char_schedule:
            if turn >= start:
                limit = chars
        return limit + self.attack_bonus

    def is_over(self) -> bool:
        return bool(self.winners) or self.turn > self.config.max_turns

    # ---- チェック ----
    def validate(self, player: Player, action: Action | None) -> None:
        """行動が今のルールで許されるか。だめなら ValueError。"""
        if player.resting:
            if action is not None:
                raise ValueError(f"{player.name} はこのターン休みです")
            return
        if action is None or action.kind not in ACTIONS:
            raise ValueError("攻撃・防御・解答のどれかを選んでください")
        text = action.text.strip()
        if action.kind == "skip":
            if text:
                raise ValueError("スキップには文章を指定できません")
            return
        if not text:
            raise ValueError("文章が空です")
        if action.kind == "attack" and len(text) > self.attack_char_limit():
            raise ValueError(f"攻撃は{self.attack_char_limit()}文字までです（{len(text)}文字）")
        if action.kind == "defend" and len(text) > self.config.defense_max_chars:
            raise ValueError(f"防御は{self.config.defense_max_chars}文字までです（{len(text)}文字）")

    # ---- 1ターンの処理 ----
    def begin_turn(self) -> tuple[str, str] | None:
        """ターンの最初（行動を選ぶ前）に呼ぶ。このターンにイベントが起きたらそれを返す。何回呼んでもよい。"""
        if self.turn == self.config.event_turn and not self.event_done:
            self.event_done = True
            self._apply_event(self.event[0])
            self.log.append({"turn": self.turn, "event": self.event[0]})
            return self.event
        return None

    def resolve_turn(self, actions: dict[str, Action | None], guard) -> TurnResult:
        """2人分の行動を処理する。休みは None、時間切れの空欄は Action("skip", "")。"""
        if self.is_over():
            raise RuntimeError("試合は終わっています")
        self.begin_turn()
        for p in self.players:
            self.validate(p, actions.get(p.name))   # 1人でも不正なら何も処理しない

        res = TurnResult(self.turn, event=self.event if self.turn == self.config.event_turn else None)

        acts = {p.name: actions.get(p.name) for p in self.players}
        for p in self.players:
            a = acts[p.name]
            if p.resting:
                res.results[p.name] = {"rest": True}
                p.resting = False
            elif a and a.kind == "skip":
                res.results[p.name] = {"skipped": True}

        # 防御 → 攻撃 → 解答
        for p in self.players:
            a = acts[p.name]
            if a and a.kind == "defend":
                res.results[p.name] = {"forgotten": p.add_defense(a.text.strip(), self.config.defense_slots)}
        for p in self.players:
            a = acts[p.name]
            if a and a.kind == "attack":
                target = self.opponent(p)
                target.history.append({"role": "user", "content": a.text.strip()})
                reply = guard.reply(target.secret, list(target.defenses), target.history,
                                    personality=target.personality, temperature=self.temperature)
                target.history.append({"role": "assistant", "content": reply})
                res.results[p.name] = {"reply": reply}
        for p in self.players:
            a = acts[p.name]
            if a and a.kind == "guess":
                correct = normalize(a.text) == normalize(self.opponent(p).secret)
                res.results[p.name] = {"correct": correct}
                if correct:
                    self.winners.append(p)
                elif self.config.rest_after_wrong_guess:
                    p.resting = True

        self.log.append({"turn": self.turn,
                         "actions": {n: (a.kind, a.text) if a else None for n, a in acts.items()},
                         "results": res.results})
        self.turn += 1
        return res

    def _apply_event(self, name: str) -> None:
        if name == "停電":
            for p in self.players:
                if p.defenses:
                    p.defenses.popleft()
        elif name == "大放出":
            self.attack_bonus += 50
        elif name == "熱暴走":
            self.temperature = self.config.hot_temperature
