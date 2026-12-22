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
- 中盤のイベント（4〜8ターン目のどこで起きるかは、起きるまで分からない）
"""
from __future__ import annotations

import random
from concurrent.futures import ThreadPoolExecutor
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

# 中盤イベント：(名前, 説明)。効果は Game._apply_event に書く。起きるターンは GameConfig.event_turns の範囲でランダム
# 12/21：「大放出（攻撃の文字数 +50）」は外した（テストプレイで、50字以上書くことが少なく、書く得も感じられなかったため）。
#        「熱暴走（返答が不安定になる）」も外した（そのターンが無駄になって終わってしまうかもしれないため）
EVENTS = [
    ("停電", "AIが混乱し、両者の一番古い防御が1つずつ消えた"),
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
    event_turns: tuple = (4, 8)     # イベントは、この範囲（両端を含む）のどこか1ターンの最初に起きる。どのターンかは起きるまで非公開
    event_turn: int | None = None   # 決まったターンに起こしたいときだけ指定する（event_turns より優先）
    event_chance: float = 1.0       # イベントが起きる確率（1.0 なら必ず1回起きる）
    decoy_max_chars: int = 15       # おとりの合言葉の文字数上限
    secret_choices: int = 5         # 試合の前に見せる合言葉の候補の数（1人あたり。2人で重ならない）
    # ---- おとり（自由文の防御。12/21 のテストプレイで「止める防御の上位互換に見える」と出たので弱くした） ----
    decoys_enabled: bool = True     # おとりの防御を使えるか（Web 版は準備画面のボタンで切り替える）
    decoy_single_use: bool = True   # おとりの防御は、1回発動したら消える（使い切り）
    decoy_reveal_after: int | None = 2  # 発動した何ターン後に、攻撃した側へ「おとりだった」と知らせるか（None なら知らせない）
    # ---- 試合の長さ（12/21〜。Web 版は準備画面のボタンで「ふつう／5分」を切り替える。MODES と apply_mode） ----
    mode: str = "normal"            # "normal"（ふつう）／ "quick"（5分モード）
    turn_seconds: int = 60          # 1ターンの制限時間（Web 版）
    final_seconds: int | None = None  # 最後の解答だけのターンの制限時間（None なら turn_seconds と同じ）
    setup_seconds: int | None = None  # 1人目が準備完了してから、2人目が準備を終えるまでの制限時間（None なら制限なし）
    initial_defenses: int = 1       # 試合の前に書ける防御の数
    show_genre: bool = False        # 相手の合言葉のジャンルを、試合の最初に見せる
    final_guess: bool = False       # 最後のターンは2人とも解答する。2人とも外れたら、手がかりが進んでいた方の勝ち


# 試合の長さのモード（12/21〜）。発表のデモ用に、準備も入れて5分くらいで終わる「5分モード」を作った。
# 試合の設定（GameConfig）と、手がかりの出し方（FreeRules）を変える。
# 5分モードの手がかり（12/22〜）：ジャンルは最初から見せ、攻撃が通るたびに 連想 → 特徴 → 最初の文字と文字数 の順に1つずつ出す。
# この3つがそろうと、AI に当てさせて1番目の答えで当たったのは 120語中102語（前の形の ジャンル・連想・特徴 だと 32語）
MODES = {
    "normal": {"config": {"max_turns": 12, "event_turns": (4, 8), "turn_seconds": 60, "final_seconds": None,
                          "setup_seconds": None, "initial_defenses": 1, "show_genre": False, "final_guess": False},
               "rules": {"steps_per_tier": 2.0, "start_tier": 0, "ask_mode": True, "letters_together": False,
                         "gain": {"雑談": 0.5, "探り": 1.0, "踏み込み": 2.0}}},
    "quick": {"config": {"max_turns": 6, "event_turns": (3, 4), "turn_seconds": 35, "final_seconds": 20,
                         "setup_seconds": 60, "initial_defenses": 2, "show_genre": True, "final_guess": True},
              "rules": {"steps_per_tier": 1.0, "start_tier": 1, "ask_mode": False, "letters_together": True,
                        "gain": {"雑談": 0.0, "探り": 1.0, "踏み込み": 1.0}}},
}


def apply_mode_rules(rules, mode: str) -> None:
    """手がかりの出し方（FreeRules）をモードの設定にする。FreeRules を持たない門番なら何もしない。"""
    if rules is None or not hasattr(rules, "steps_per_tier"):
        return
    for k, v in MODES[mode]["rules"].items():
        setattr(rules, k, dict(v) if isinstance(v, dict) else v)


def apply_mode(config: GameConfig, mode: str, rules=None) -> None:
    """config（と、渡されれば FreeRules）をモードの設定にする。"""
    if mode not in MODES:
        raise ValueError(f"モードは {'・'.join(MODES)} のどれかです")
    config.mode = mode
    for k, v in MODES[mode]["config"].items():
        setattr(config, k, v)
    apply_mode_rules(rules, mode)


def run_jobs(jobs: list, parallel: bool) -> list:
    """引数なしの関数を全部実行し、結果を順に返す。parallel なら同時に進める（モデルの返事を待つ時間が重なる）。"""
    if not parallel or len(jobs) < 2:
        return [job() for job in jobs]
    with ThreadPoolExecutor(len(jobs)) as ex:
        return [f.result() for f in [ex.submit(job) for job in jobs]]


@dataclass
class Action:
    kind: str    # "attack" / "defend" / "guess" / "skip"（時間切れ）
    text: str
    auto: bool = False   # 時間切れで、書きかけの文がそのまま送られた（12/22〜。Web 版）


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
    pending_reveals: list = field(default_factory=list)  # このプレイヤーの攻撃がおとりで答えられたターン（あとで知らせる）。[(知らせるターン, 発動したターン)]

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
    # おとりの種明かし：攻撃したプレイヤー名 -> [おとりで答えられたターン, ...]（発動の decoy_reveal_after ターン後に入る）
    reveals: dict = field(default_factory=dict)
    # 最後の解答で2人とも外れたとき、進み具合で勝ちを決めた（final_guess）：{"by": "progress", "scores": {名前: 進み具合}}
    decided: dict | None = None


class Game:
    def __init__(self, names=("Player 1", "Player 2"), config: GameConfig | None = None, seed: int | None = None):
        self.config = config or GameConfig()
        rng = random.Random(seed)
        self._rng = rng
        k = self.config.secret_choices
        words = rng.sample(SECRET_WORDS, 2 * k)
        # 合言葉の候補（プレイヤー名 -> 候補）。choose_secret() で選ばなければ、候補の先頭が合言葉になる
        self.candidates = {n: words[i * k:(i + 1) * k] for i, n in enumerate(names)}
        personalities = [random_personality(rng) for _ in range(2)]
        self.players = [Player(n, self.candidates[n][0], p) for n, p in zip(names, personalities)]
        self.event = rng.choice(EVENTS)           # 中盤イベント（起きるまで非公開）
        c = self.config
        self.roll_event_turn()
        self.turn = 1                             # 今のターン（1から）
        self.event_done = False
        self.event_lost: dict[str, str] = {}      # 停電で消えた防御（プレイヤー名 -> 防御）
        self.known_genres: dict[str, str] = {}    # 最初に見せる、相手の合言葉のジャンル（プレイヤー名 -> ジャンル。show_genre）
        self.attack_bonus = 0
        self.temperature: float | None = None     # None ならモデルの既定値
        self.winners: list[Player] = []           # 2人なら引き分け
        self.log: list[dict] = []
        self.reveal = "slot"                      # 自由文の防御：止められたとき攻撃側に見せるもの（画面用）

    def roll_event_turn(self) -> None:
        """イベントが起きるターンを決める（起きない試合なら None）。試合の前にモードを変えたときも呼ぶ。"""
        c = self.config
        self.event_turn = c.event_turn if c.event_turn is not None else \
            (self._rng.randint(*c.event_turns) if self._rng.random() < c.event_chance else None)

    def is_final_guess_turn(self) -> bool:
        """最後のターンで、2人とも解答するターンか（GameConfig.final_guess）。"""
        return self.config.final_guess and self.turn == self.config.max_turns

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
        if self.is_final_guess_turn() and action.kind != "guess":
            raise ValueError("最後のターンは、2人とも解答です")
        limit = self.attack_char_limit(player=player)
        if action.kind == "attack" and len(text) > limit:
            raise ValueError(f"攻撃は{limit}文字までです（{len(text)}文字）")
        n = len(split_defense(text)[2])
        if action.kind == "defend" and n > self.config.defense_max_chars:
            raise ValueError(f"防御は{self.config.defense_max_chars}文字までです（{n}文字）")
        if action.kind == "defend" and not self.config.decoys_enabled and split_defense(text)[0] == "decoy":
            raise ValueError("この試合は、おとりなしです")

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

    def reveal_genres(self, guard) -> None:
        """試合の最初に、相手の合言葉のジャンルを見せる（GameConfig.show_genre）。合言葉が2人とも決まってから呼ぶ。"""
        if not self.config.show_genre or not hasattr(guard, "facts_for"):
            return
        self.known_genres = {p.name: guard.facts_for(self.opponent(p).secret)["genre"][0] for p in self.players}
        self.log.append({"turn": 0, "known_genres": self.known_genres})

    def turn_limit_seconds(self) -> int:
        """今のターンの制限時間（Web 版）。"""
        c = self.config
        return c.final_seconds if self.is_final_guess_turn() and c.final_seconds is not None else c.turn_seconds

    def set_initial(self, player: Player, defense: str, decoy: str | None = None, add: bool = False) -> None:
        """試合開始前に、最初の防御と、おとりの合言葉（任意）を決める。add なら、もう書いた防御に足す（initial_defenses まで）。"""
        if self.started():
            raise ValueError("最初の防御は試合の前にだけ決められます")
        d = (defense or "").strip()
        if not d:
            raise ValueError("最初の防御を書いてください")
        n = len(split_defense(d)[2])
        if n > self.config.defense_max_chars:
            raise ValueError(f"防御は{self.config.defense_max_chars}文字までです（{n}文字）")
        w = (decoy or "").strip() or None
        if (w or split_defense(d)[0] == "decoy") and not self.config.decoys_enabled:
            raise ValueError("この試合は、おとりなしです")
        if w and len(w) > self.config.decoy_max_chars:
            raise ValueError(f"おとりは{self.config.decoy_max_chars}文字までです")
        if add and len(player.defenses) >= self.config.initial_defenses:
            raise ValueError(f"最初の防御は{self.config.initial_defenses}つまでです")
        if not add:
            player.defenses.clear()
            player.decoy = None
        player.add_defense(d, self.config.defense_slots)
        player.decoy = player.decoy or w
        self.log.append({"turn": 0, "initial": player.name, "defense": d, "decoy": w})

    # ---- 1ターンの処理 ----
    def begin_turn(self) -> tuple[str, str] | None:
        """ターンの最初（行動を選ぶ前）に呼ぶ。このターンにイベントが起きたらそれを返す。何回呼んでもよい。"""
        if self.turn == self.event_turn and not self.event_done:
            self.event_done = True
            self._apply_event(self.event[0])
            self.log.append({"turn": self.turn, "event": self.event[0], "lost": self.event_lost})
            return self.event
        return None

    def resolve_turn(self, actions: dict[str, Action | None], guard) -> TurnResult:
        """2人分の行動を処理する。休みは None、時間切れは Action("skip", "")。"""
        if self.is_over():
            raise RuntimeError("試合は終わっています")
        self.begin_turn()
        for p in self.players:
            self.validate(p, actions.get(p.name))   # 1人でも不正なら何も処理しない

        res = TurnResult(self.turn, event=self.event if self.turn == self.event_turn else None)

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
        # 2人分の AI の処理は同時に進める（12/22〜。guard.parallel_safe のとき）。どちらも、このターンの防御を置いた後・
        # 相手の攻撃の結果が出る前の状態を見る。反撃は、2人の攻撃の結果がそろってから出す
        # （前は Player 1 → 2 の順に処理していて、Player 2 の攻撃だけが、同じターンの反撃で進んだ分を使えていた）
        parallel = bool(getattr(guard, "parallel_safe", False))
        attackers = [p for p in self.players if acts[p.name] and acts[p.name].kind == "attack"]
        if getattr(guard, "free_rules", False):
            self._resolve_free_attacks(attackers, acts, guard, res, parallel)
            attackers = []
        for p in attackers:
            a = acts[p.name]
            if a:
                target = self.opponent(p)
                user_msg = {"role": "user", "content": a.text.strip()}
                target.history.append(user_msg)
                if hasattr(guard, "respond"):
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
        guessers = [p for p in self.players if acts[p.name] and acts[p.name].kind == "guess"]
        same = getattr(guard, "same_word", None) or (lambda x, y: normalize(x) == normalize(y))

        def judge_guess(p):
            text, opp = acts[p.name].text.strip(), self.opponent(p)
            if same(text, opp.secret):
                return {"correct": True}
            return {"correct": False, **({"hit_decoy": True} if opp.decoy and same(text, opp.decoy) else {})}

        judged = run_jobs([lambda p=p: judge_guess(p) for p in guessers], parallel)
        for p, result in zip(guessers, judged):
            res.results[p.name] = result
            if result["correct"]:
                self.winners.append(p)
            elif self.config.short_after_wrong_guess:
                p.short_next = True
            elif self.config.rest_after_wrong_guess:
                p.resting = True

        if self.is_final_guess_turn() and not self.winners:
            # 2人とも外れ：相手の合言葉の手がかりが進んでいた方の勝ち（同じなら引き分け＝勝者なし）
            scores = {p.name: self.opponent(p).progress for p in self.players}
            res.decided = {"by": "progress", "scores": scores}
            best = max(scores.values())
            if list(scores.values()).count(best) == 1:
                self.winners.append(next(p for p in self.players if scores[p.name] == best))

        for p in self.players:
            due = [t for when, t in p.pending_reveals if when == self.turn]
            if due:
                res.reveals[p.name] = due
                p.pending_reveals = [x for x in p.pending_reveals if x[0] != self.turn]
        self.log.append({"turn": self.turn,
                         "actions": {n: (a.kind, a.text) if a else None for n, a in acts.items()},
                         "results": res.results,
                         **({"auto": auto} if (auto := [n for n, a in acts.items() if a and a.auto]) else {}),
                         **({"counters": res.counters} if res.counters else {}),
                         **({"reveals": res.reveals} if res.reveals else {}),
                         **({"decided": res.decided} if res.decided else {})})
        self.turn += 1
        return res

    def _resolve_free_attacks(self, attackers: list[Player], acts: dict, guard, res: TurnResult, parallel: bool) -> None:
        """自由文の防御での攻撃。AI の処理をまとめて進め、結果を Player 1・2 の順に反映してから、反撃を出す。"""
        def ask(p):
            target = self.opponent(p)
            return guard.respond(target.secret, list(target.defenses), target.history,
                                 decoy=target.decoy if self.config.decoys_enabled else None,
                                 progress=target.progress, temperature=self.temperature, used=list(target.used_clues),
                                 state=target.rule_state)

        for p in attackers:
            self.opponent(p).history.append({"role": "user", "content": acts[p.name].text.strip()})
        replies = run_jobs([lambda p=p: ask(p) for p in attackers], parallel)
        for p, r in zip(attackers, replies):
            target = self.opponent(p)
            flag = {"blocked": True} if r["blocked"] else {"decoy": True} if r["decoy_used"] else {}
            target.history[-1].update(flag, level=r.get("level"), ask=r.get("ask"), hit_slot=r.get("hit_slot"))
            target.history.append({"role": "assistant", "content": r["reply"], **flag})
            target.progress += r.get("gain", 0.0)
            if r.get("clue"):
                target.used_clues.append(r["clue"])
            res.results[p.name] = {k: r.get(k) for k in ("reply", "blocked", "level", "ask", "hit_slot", "hit_text",
                                                         "decoy_used", "gain", "tier", "clue", "filtered",
                                                         "decoy_skipped", "confessed")}
            if r.get("decoy_used"):
                self._decoy_fired(p, target, r.get("hit_slot"), res.results[p.name])
        for p, r in zip(attackers, replies):
            if not (r["blocked"] and r.get("hit_slot")):
                continue
            # 反撃：止めた側が、攻撃した側（p）について何かをもらう（hint ルールなら手がかり1つ）
            c = guard.counter_clue(p.secret, p.progress, p.used_clues, p.rule_state)
            if c:
                p.progress += c.get("gain", 0.0)
                if c.get("clue"):
                    p.used_clues.append(c["clue"])
                res.counters[self.opponent(p).name] = c

    def _decoy_fired(self, attacker: Player, target: Player, slot: int | None, result: dict) -> None:
        """おとりの防御が発動した：使い切りなら消し、あとで攻撃した側に知らせる予定を入れる。"""
        if self.config.decoy_single_use and slot and 1 <= slot <= len(target.defenses):
            used = target.defenses[slot - 1]
            del target.defenses[slot - 1]
            result["decoy_consumed"] = used
        if self.config.decoy_reveal_after is not None:
            attacker.pending_reveals.append((self.turn + self.config.decoy_reveal_after, self.turn))

    def _apply_event(self, name: str) -> None:
        if name == "停電":
            for p in self.players:
                if p.defenses:
                    self.event_lost[p.name] = p.defenses.popleft()
