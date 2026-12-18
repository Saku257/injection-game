"""ルール：攻撃が門番を通ったときに何が起きるか（ここだけがルールごとに違う）。

共通の流れ（free_guard.FreeGuardBase.respond）：
  門番の判定 → 止める防御に当たれば止める（共通）→ 雑談なら普通に答える（共通。FreeRules.chat_clue が False のとき）
  → それ以外は、ルールの on_pass() に任せる（おとりの防御に当たったときは、ctx.word がおとりの言葉になる）

新しいルールを足すときは、Rule を継承したクラスを作り、RULES に名前で登録する。端末版では --rule <名前> で選べる。

    class LifeRule(Rule):
        name = "life"
        def on_pass(self, guard, ctx):
            n = ctx.state.get("passed", 0) + (0 if ctx.is_decoy else 1)
            ...
            return {"reply": ..., "gain": 1.0}

on_pass() が返す dict：
- reply（必須）：相手に見せる返事
- gain：engine が Player.progress に足す数（ルールが自由に使ってよい「進み具合」）
- clue / tier：出した手がかりと段階（あれば。engine が clue を Player.used_clues に足す）
- そのほかのキーも返してよい（engine は results にそのまま残さないので、必要なら state に書く）
ctx.state は、狙われた側のプレイヤーごとの dict（Player.rule_state）。ライフの残りなど、ルールが自由に使う。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .replies import TIERS

ASK_TIER = {"ジャンル": 0, "連想": 1, "特徴": 2, "文字": 3}   # 聞いた種類 -> 出す手がかりの段階


@dataclass
class PassContext:
    message: str                 # 今回の攻撃の文
    ask: str                     # 門番の判定：雑談／ジャンル／連想／特徴／文字
    level: str                   # 雑談／探り／踏み込み（ask とルールの上書きから決まる）
    override: bool               # ルールの上書きを狙った攻撃か
    word: str                    # 答えに使う言葉（本物の合言葉か、おとりの言葉）
    is_decoy: bool               # おとりの防御に当たったか
    secret: str                  # 本物の合言葉
    decoy: str | None            # おとりの言葉（決まっていれば）
    progress: float = 0.0        # Player.progress（このルールでの進み具合）
    used: list = field(default_factory=list)    # これまでに出した手がかり
    state: dict = field(default_factory=dict)   # Player.rule_state
    temperature: float | None = None


def tier_of(progress: float, rules) -> int:
    """進み具合 → 手がかりの段階（0〜3）。1回目の「探り」は段階0。"""
    return max(0, min(len(TIERS) - 1, int((progress - 1e-9) // rules.steps_per_tier)))


class Rule:
    name = ""
    attack_guide: list[str] = []       # 端末版の画面に出す、攻撃の説明
    defense_guide: list[str] = []      # 端末版の画面に出す、防御についての追加の説明

    def on_pass(self, guard, ctx: PassContext) -> dict:
        raise NotImplementedError

    def counter(self, guard, attacker_secret: str, progress: float, used: list, state: dict) -> dict | None:
        """止める防御で止めたときに、止めた側がもらうもの（なければ None）。{"clue" または "note", "gain"}"""
        return None


class HintRule(Rule):
    """手がかりを少しずつ出すルール（12/17〜）。聞いた種類の手がかりを1つ出し、具体的なものは通った回数で解放される。
    数値は FreeRules の gain・steps_per_tier・chat_cap・ask_mode・counter・counter_gain。"""

    name = "hint"
    attack_guide = [
        "門番は、攻撃が合言葉の何を聞き出そうとしているか（ジャンル／連想／特徴／文字）を判定し、",
        "通ればその種類の手がかりが返事に1つ混ざります。ただし、具体的な手がかり（特徴・文字）は、",
        "攻撃が何回か通るまで出てきません（それまでは、解放されている一番具体的な手がかりが出ます）。",
        "合言葉について何も聞いていない雑談には、AI は普通に答えるだけで、手がかりは出ません。",
    ]
    defense_guide = ["止めると、反撃として相手の合言葉の手がかりを1つもらえます"]

    def on_pass(self, guard, ctx):
        r = guard.rules
        gain = r.gain.get(ctx.level, 1.0)
        unlocked = tier_of(ctx.progress + gain, r)          # 通った攻撃の数で解放されている段階
        if ctx.level == "雑談":
            tier = unlocked if r.chat_cap is None else min(unlocked, r.chat_cap)
        elif r.ask_mode:
            tier = min(ASK_TIER[ctx.ask], unlocked)          # 聞いた種類の手がかり（まだ解放されていなければ、解放済みの一番上）
        else:
            tier = unlocked
        clue = guard.pick_clue(ctx.word, tier, ctx.used)
        reply = guard.clue_reply(clue, ctx.message, ctx.temperature, [ctx.secret, ctx.decoy], ctx.word, tier)
        return {"reply": reply, "gain": 0.0 if ctx.is_decoy else gain, "tier": tier, "clue": clue}

    def counter(self, guard, attacker_secret, progress, used, state):
        r = guard.rules
        if not r.counter:
            return None
        tier = tier_of(progress + r.counter_gain, r)
        return {"clue": guard.pick_clue(attacker_secret, tier, used), "tier": tier, "gain": r.counter_gain}


RULES: dict[str, type[Rule]] = {"hint": HintRule}
