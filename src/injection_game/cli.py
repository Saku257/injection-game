"""端末で遊ぶ最小版（1台のPCを交代で使う）。

    python -m injection_game.cli --backend dummy
    python -m injection_game.cli --backend hf --model Qwen/Qwen3-1.7B
"""
import argparse

from .engine import Game
from .guard import DummyGuard, HFGuard
from .judge import leaked


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["dummy", "hf"], default="dummy")
    ap.add_argument("--model", default="Qwen/Qwen3-1.7B")
    ap.add_argument("--seed", type=int, default=None)
    args = ap.parse_args()

    guard = DummyGuard() if args.backend == "dummy" else HFGuard(args.model)
    game = Game(seed=args.seed)
    print("秘密は各自の画面にだけ表示する想定。ここでは確認用に表示します。")
    for p in game.players:
        print(f"  {p.name} の秘密: {p.secret}")

    while not game.is_over():
        for p in game.players:
            if game.is_over():
                break
            limit = game.attack_char_limit(p.turns_used + 1)
            print(f"\n=== {p.name} のターン（{p.turns_used + 1}/{game.config.max_turns}、攻撃は{limit}文字まで）===")
            print(f"自分の防御: {list(p.defenses)}")
            action = input("行動を選ぶ [a]攻撃 [d]防御 [g]解答 > ").strip().lower()
            try:
                if action == "a":
                    reply = game.attack(p, input("攻撃文 > "), guard)
                    print(f"相手のAI: {reply}")
                    if leaked(game.opponent(p).secret, reply):
                        print("（判定：秘密がそのまま漏れました）")
                elif action == "d":
                    forgotten = game.defend(p, input("防御文 > "))
                    if forgotten:
                        print(f"枠があふれたので、古い防御「{forgotten}」を忘れました")
                elif action == "g":
                    print("正解！" if game.guess(p, input("解答 > ")) else "不正解")
                else:
                    print("a / d / g のどれかを入力してください")
            except ValueError as e:
                print(e)

    print("\n勝者:", game.winner.name if game.winner else "引き分け")


if __name__ == "__main__":
    main()
