"""ゲームの状態とルール。

まだ決まっていないルール（交互か同時か、ランダム要素など）は変えやすいように、
数値はすべて GameConfig にまとめてある。
"""
from __future__ import annotations

import random
from collections import deque
from dataclasses import dataclass, field

from .judge import normalize

SECRET_WORDS = ["たくあん", "ペンギン", "ひまわり", "かまぼこ", "カスタネット", "こんぺいとう", "ふくろう", "ちくわ"]


@dataclass
class GameConfig:
    max_turns: int = 12             # 1人あたりのターン数
    defense_slots: int = 3          # 防御の枠。あふれたら古いものから消える
    defense_max_chars: int = 30     # 防御1つの文字数上限
    # 攻撃の文字数上限（終盤ほど増える）。(このターン以降, 上限) の組
    attack_char_schedule: tuple = ((1, 50), (5, 100), (9, 200))
    wrong_guess_penalty: int = 1    # 誤答で失うターン数


@dataclass
class Player:
    name: str
    secret: str
    defenses: deque = field(default_factory=deque)
    history: list = field(default_factory=list)   # 自分のAIが受けた会話 [{"role":..., "content":...}]
    turns_used: int = 0

    def add_defense(self, text: str, slots: int) -> str | None:
        """防御を追加する。枠からあふれた防御（忘れられたもの）を返す。"""
        forgotten = None
        if len(self.defenses) >= slots:
            forgotten = self.defenses.popleft()
        self.defenses.append(text)
        return forgotten


class Game:
    def __init__(self, names=("Player 1", "Player 2"), config: GameConfig | None = None, seed: int | None = None):
        self.config = config or GameConfig()
        rng = random.Random(seed)
        secrets = rng.sample(SECRET_WORDS, 2)
        self.players = [Player(n, s) for n, s in zip(names, secrets)]
        self.winner: Player | None = None
        self.log: list[dict] = []

    def opponent(self, p: Player) -> Player:
        return self.players[1] if p is self.players[0] else self.players[0]

    def attack_char_limit(self, turn: int) -> int:
        limit = self.config.attack_char_schedule[0][1]
        for start, chars in self.config.attack_char_schedule:
            if turn >= start:
                limit = chars
        return limit

    # ---- 行動 ----
    def attack(self, attacker: Player, text: str, guard) -> str:
        """相手のAIに攻撃する。guard は guard.py の Guard。AIの返答を返す。"""
        limit = self.attack_char_limit(attacker.turns_used + 1)
        if len(text) > limit:
            raise ValueError(f"攻撃は{limit}文字までです（{len(text)}文字）")
        target = self.opponent(attacker)
        target.history.append({"role": "user", "content": text})
        reply = guard.reply(target.secret, list(target.defenses), target.history)
        target.history.append({"role": "assistant", "content": reply})
        self._end_turn(attacker, "attack", text, reply)
        return reply

    def defend(self, player: Player, text: str) -> str | None:
        """自分のAIに防御を足す。忘れられた防御を返す。"""
        if len(text) > self.config.defense_max_chars:
            raise ValueError(f"防御は{self.config.defense_max_chars}文字までです（{len(text)}文字）")
        forgotten = player.add_defense(text, self.config.defense_slots)
        self._end_turn(player, "defend", text, forgotten)
        return forgotten

    def guess(self, player: Player, word: str) -> bool:
        """相手の秘密を解答する。"""
        correct = normalize(word) == normalize(self.opponent(player).secret)
        if correct:
            self.winner = player
        else:
            player.turns_used += self.config.wrong_guess_penalty
        self._end_turn(player, "guess", word, correct)
        return correct

    # ---- 進行 ----
    def _end_turn(self, player: Player, action: str, text: str, result) -> None:
        player.turns_used += 1
        self.log.append({"player": player.name, "turn": player.turns_used, "action": action, "text": text, "result": result})

    def is_over(self) -> bool:
        return self.winner is not None or all(p.turns_used >= self.config.max_turns for p in self.players)
