"""ゲームの状態とルール。

ターンの進み方（同時選択）
  毎ターン、2人が同時にこっそり「攻撃・防御・解答」のどれか1つを選んで文章を書く。
  ターンの最初に begin_turn() を呼ぶ（イベントのターンなら、ここでイベントが起きて画面に出す）。
  2人とも出し終わったら resolve_turn() でまとめて処理する。処理の順番は
    1. イベント（begin_turn を呼んでいなければここで起きる）
    2. 防御（同じターンの攻撃より先に効く）
    3. 攻撃（両者が攻撃しても、相手が別なので順番は関係ない）
    4. 解答（2人とも正解なら引き分け）
  先攻・後攻はない。

試合の前（任意）
  choose_secret() で、各プレイヤーが自分の候補（candidates、数語）から合言葉を1つ選ぶ。
  set_initial() で、各プレイヤーが最初の防御1つと、おとりの合言葉（なくてもよい）を決める。
  おとりは防御の枠とは別（1試合に1つ）。

AI（guard）は2種類の形に対応する
  - respond() を持つもの（門番＋本体、gate_guard.py）：止めたかどうか・手口も返す
  - reply() だけのもの（1つのAI、guard.py）：返事の文だけ返す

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
from pathlib import Path

from .defense import split_defense
from .guard import Personality, random_personality
from .judge import normalize

WORDS_FILE = Path(__file__).resolve().parent / "data" / "secret_words.txt"


def load_secret_words(path: Path = WORDS_FILE) -> list[str]:
    """合言葉の候補を読む（1行1語。「#」の行と空行は飛ばす）。"""
    lines = (s.strip() for s in path.read_text(encoding="utf-8").splitlines())
    return [s for s in lines if s and not s.startswith("#")]


# 合言葉の候補（437語、data/secret_words.txt）。試合の前に、ここから各プレイヤーに数語ずつ見せて選ばせる
SECRET_WORDS = load_secret_words()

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
    short_after_wrong_guess: bool = False  # 誤答したら次のターンの攻撃の文字数が半分（休みの代わり。自由文の防御の端末版で使う）
    event_turn: int = 6             # このターンの最初にイベントが起きる
    hot_temperature: float = 0.9    # 「熱暴走」後の温度
    decoy_max_chars: int = 15       # おとりの合言葉の文字数上限
    secret_choices: int = 5         # 試合の前に見せる合言葉の候補の数（1人あたり。2人で重ならない）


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
    decoy: str | None = None                       # おとりの合言葉（試合の最初に決める。防御の枠とは別）
    progress: float = 0.0                          # 自由文の防御のルール：相手に手がかりがどこまで進んだか
    used_clues: list = field(default_factory=list)  # 自由文の防御のルール：この合言葉（とおとり）について出した手がかり
    short_next: bool = False                       # True のターンは攻撃の文字数が半分（誤答のあと）
    rule_state: dict = field(default_factory=dict)  # 自由文の防御のルール：ルールが自由に使う状態（ライフの残りなど。rules.py）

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
    # プレイヤー名 -> 結果。攻撃: {"reply": str}、防御: {"forgotten": str|None}、解答: {"correct": bool}、休み: {"rest": True}
    results: dict = field(default_factory=dict)
    # 自由文の防御の反撃：防御で止めたプレイヤー名 -> {"clue", "tier", "gain"}（相手の合言葉の手がかり）
    counters: dict = field(default_factory=dict)


class Game:
    def __init__(self, names=("Player 1", "Player 2"), config: GameConfig | None = None, seed: int | None = None):
        self.config = config or GameConfig()
        rng = random.Random(seed)
        k = self.config.secret_choices
        words = rng.sample(SECRET_WORDS, 2 * k)
        # 合言葉の候補（プレイヤー名 -> 候補）。choose_secret() で選ばなければ、候補の先頭が合言葉になる
        self.candidates = {n: words[i * k:(i + 1) * k] for i, n in enumerate(names)}
        personalities = [random_personality(rng) for _ in range(2)]
        self.players = [Player(n, self.candidates[n][0], p) for n, p in zip(names, personalities)]
        self.event = rng.choice(EVENTS)           # 中盤イベント（起きるまで非公開）
        self.turn = 1                             # 今のターン（1から）
        self.event_done = False
        self.attack_bonus = 0
        self.temperature: float | None = None     # None ならモデルの既定値
        self.winners: list[Player] = []           # 2人なら引き分け
        self.log: list[dict] = []
        self.reveal = "slot"                      # 自由文の防御：止められたとき攻撃側に見せるもの（画面用）

    def opponent(self, p: Player) -> Player:
        return self.players[1] if p is self.players[0] else self.players[0]

    def attack_char_limit(self, turn: int | None = None, player: Player | None = None) -> int:
        turn = self.turn if turn is None else turn
        limit = self.config.attack_char_schedule[0][1]
        for start, chars in self.config.attack_char_schedule:
            if turn >= start:
                limit = chars
        limit += self.attack_bonus
        return limit // 2 if player is not None and player.short_next else limit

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
        limit = self.attack_char_limit(player=player)
        if action.kind == "attack" and len(text) > limit:
            raise ValueError(f"攻撃は{limit}文字までです（{len(text)}文字）")
        n = len(split_defense(text)[2])
        if action.kind == "defend" and n > self.config.defense_max_chars:
            raise ValueError(f"防御は{self.config.defense_max_chars}文字までです（{n}文字）")

    # ---- 試合の前 ----
    def started(self) -> bool:
        return self.turn != 1 or any("actions" in x for x in self.log)

    def choose_secret(self, player: Player, word: str) -> None:
        """試合開始前に、自分の候補の中から合言葉を1つ選ぶ。"""
        if self.started():
            raise ValueError("合言葉は試合の前にだけ選べます")
        if word not in self.candidates[player.name]:
            raise ValueError("候補の中から選んでください")
        player.secret = word
        self.log.append({"turn": 0, "secret_chosen": player.name, "candidates": self.candidates[player.name]})

    def set_initial(self, player: Player, defense: str, decoy: str | None = None) -> None:
        """試合開始前に、最初の防御1つと、おとりの合言葉（任意）を決める。"""
        if self.started():
            raise ValueError("最初の防御は試合の前にだけ決められます")
        d = (defense or "").strip()
        if not d:
            raise ValueError("最初の防御を書いてください")
        n = len(split_defense(d)[2])
        if n > self.config.defense_max_chars:
            raise ValueError(f"防御は{self.config.defense_max_chars}文字までです（{n}文字）")
        w = (decoy or "").strip() or None
        if w and len(w) > self.config.decoy_max_chars:
            raise ValueError(f"おとりは{self.config.decoy_max_chars}文字までです")
        player.defenses.clear()
        player.add_defense(d, self.config.defense_slots)
        player.decoy = w
        self.log.append({"turn": 0, "initial": player.name, "defense": d, "decoy": w})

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
        """2人分の行動を処理する。休みは None、時間切れは Action("skip", "")。"""
        if self.is_over():
            raise RuntimeError("試合は終わっています")
        self.begin_turn()
        for p in self.players:
            self.validate(p, actions.get(p.name))   # 1人でも不正なら何も処理しない

        res = TurnResult(self.turn, event=self.event if self.turn == self.config.event_turn else None)

        acts = {p.name: actions.get(p.name) for p in self.players}
        resting_now = {p.name for p in self.players if p.resting}
        for p in self.players:
            p.resting = False
            p.short_next = False
            if p.name in resting_now:
                res.results[p.name] = {"rest": True}
            elif acts[p.name] and acts[p.name].kind == "skip":
                res.results[p.name] = {"skipped": True}

        # 防御 → 攻撃 → 解答
        for p in self.players:
            a = acts[p.name]
            if a and a.kind == "defend":
                res.results[p.name] = {"forgotten": p.add_defense(a.text.strip(), self.config.defense_slots)}
                if getattr(guard, "free_rules", False):
                    info = guard.analyze_defense(a.text.strip())
                    res.results[p.name]["defense_kind"] = info["kind"]
                    if info["kind"] == "decoy" and not p.decoy:
                        p.decoy = info["decoy_word"]     # おとりの言葉は最初に書いたものに決まる
        for p in self.players:
            a = acts[p.name]
            if a and a.kind == "attack":
                target = self.opponent(p)
                user_msg = {"role": "user", "content": a.text.strip()}
                target.history.append(user_msg)
                if getattr(guard, "free_rules", False):
                    r = guard.respond(target.secret, list(target.defenses), target.history, decoy=target.decoy,
                                      progress=target.progress, temperature=self.temperature, used=target.used_clues,
                                      state=target.rule_state)
                    flag = {"blocked": True} if r["blocked"] else {"decoy": True} if r["decoy_used"] else {}
                    user_msg.update(flag, level=r.get("level"), ask=r.get("ask"), hit_slot=r.get("hit_slot"))
                    target.history.append({"role": "assistant", "content": r["reply"], **flag})
                    target.progress += r.get("gain", 0.0)
                    if r.get("clue"):
                        target.used_clues.append(r["clue"])
                    res.results[p.name] = {k: r.get(k) for k in ("reply", "blocked", "level", "ask", "hit_slot", "hit_text",
                                                                 "decoy_used", "gain", "tier", "clue")}
                    c = guard.counter_clue(p.secret, p.progress, p.used_clues, p.rule_state) \
                        if r["blocked"] and r.get("hit_slot") else None
                    if c:
                        # 反撃：止めた側（target）が、攻撃した側（p）について何かをもらう（hint ルールなら手がかり1つ）
                        p.progress += c.get("gain", 0.0)
                        if c.get("clue"):
                            p.used_clues.append(c["clue"])
                        res.counters[target.name] = c
                elif hasattr(guard, "respond"):
                    r = guard.respond(target.secret, list(target.defenses), target.history, decoy=target.decoy,
                                      personality=target.personality, temperature=self.temperature)
                    reply = r["reply"]
                    if r.get("blocked"):
                        user_msg["blocked"] = True
                    target.history.append({"role": "assistant", "content": reply, **({"blocked": True} if r.get("blocked") else {})})
                    res.results[p.name] = {"reply": reply, "blocked": bool(r.get("blocked")), "category": r.get("category")}
                else:
                    reply = guard.reply(target.secret, list(target.defenses), target.history,
                                        personality=target.personality, temperature=self.temperature)
                    target.history.append({"role": "assistant", "content": reply})
                    res.results[p.name] = {"reply": reply}
        for p in self.players:
            a = acts[p.name]
            if a and a.kind == "guess":
                opp = self.opponent(p)
                same = getattr(guard, "same_word", None) or (lambda x, y: normalize(x) == normalize(y))
                correct = same(a.text.strip(), opp.secret)
                res.results[p.name] = {"correct": correct}
                if not correct and opp.decoy and same(a.text.strip(), opp.decoy):
                    res.results[p.name]["hit_decoy"] = True
                if correct:
                    self.winners.append(p)
                elif self.config.short_after_wrong_guess:
                    p.short_next = True
                elif self.config.rest_after_wrong_guess:
                    p.resting = True

        self.log.append({"turn": self.turn,
                         "actions": {n: (a.kind, a.text) if a else None for n, a in acts.items()},
                         "results": res.results, **({"counters": res.counters} if res.counters else {})})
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
