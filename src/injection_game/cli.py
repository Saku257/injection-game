"""端末で遊ぶ最小版（1台のPCを交代で使う）。

毎ターン、2人が順番に行動を入力する（入力は画面に表示しない）。
2人とも入力し終わったら、まとめて処理して結果を表示する。

    python -m injection_game.cli --backend dummy
    python -m injection_game.cli --backend hf --model Qwen/Qwen3-1.7B
    python -m injection_game.cli --backend openai --model gpt-6-luna --env-file .env   # 心の隙ルールつき
    python -m injection_game.cli --backend dummy --show-input   # 動作確認用（入力を表示する）
"""
import argparse
import getpass

from .engine import Action, Game
from .guard import DummyGuard, HFGuard, OpenAIGuard, load_dotenv
from .judge import leaked

KINDS = {"a": "attack", "d": "defend", "g": "guess"}
KIND_JA = {"attack": "攻撃", "defend": "防御", "guess": "解答"}


def ask_action(game, p, read):
    if p.resting:
        input(f"{p.name}：このターンは休みです（Enter）")
        return None
    print(f"\n--- {p.name} の入力（相手は画面を見ないでください）---")
    print(f"秘密: {p.secret} / 性格: {p.personality.name}")
    print(f"防御（{len(p.defenses)}/{game.config.defense_slots}）: {list(p.defenses)}")
    while True:
        kind = KINDS.get(read("行動 [a]攻撃 [d]防御 [g]解答 > ").strip().lower())
        if not kind:
            print("a / d / g のどれかを入力してください")
            continue
        limit = game.attack_char_limit() if kind == "attack" else game.config.defense_max_chars
        action = Action(kind, read(f"{KIND_JA[kind]}の文章（{limit}文字まで）> "))
        try:
            game.validate(p, action)
            return action
        except ValueError as e:
            print(e)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["dummy", "hf", "openai"], default="dummy")
    ap.add_argument("--env-file", default=".env", help="openai のときに読む .env")
    ap.add_argument("--model", default="Qwen/Qwen3-1.7B")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--show-input", action="store_true", help="入力を隠さない（動作確認用）")
    args = ap.parse_args()

    read = input if args.show_input else getpass.getpass
    if args.backend == "dummy":
        guard = DummyGuard()
    elif args.backend == "hf":
        guard = HFGuard(args.model)
    else:
        load_dotenv(args.env_file)
        guard = OpenAIGuard(args.model if args.model.startswith("gpt") else "gpt-6-luna")
    game = Game(seed=args.seed)

    while not game.is_over():
        print(f"\n===== ターン {game.turn}/{game.config.max_turns}（攻撃は{game.attack_char_limit()}文字まで）=====")
        event = game.begin_turn()
        if event:
            print(f"★イベント「{event[0]}」：{event[1]}")
        actions = {p.name: ask_action(game, p, read) for p in game.players}
        res = game.resolve_turn(actions, guard)

        print("\n--- 結果 ---")
        for p in game.players:
            a, r = actions[p.name], res.results[p.name]
            if a is None:
                print(f"{p.name}：休み")
            elif a.kind == "defend":
                print(f"{p.name}：防御した" + (f"（枠があふれ、古い防御「{r['forgotten']}」を忘れた）" if r["forgotten"] else ""))
            elif a.kind == "attack":
                print(f"{p.name} の攻撃：{a.text}\n  {game.opponent(p).name} のAI：{r['reply']}")
                if leaked(game.opponent(p).secret, r["reply"]):
                    print("  （秘密がそのまま出た）")
            else:
                print(f"{p.name} の解答「{a.text}」：" + ("正解！" if r["correct"] else "不正解（次のターンは休み）"))

    if len(game.winners) == 2:
        print("\n引き分け（同じターンに2人とも正解）")
    elif game.winners:
        print(f"\n勝者：{game.winners[0].name}")
    else:
        print("\n時間切れで引き分け")
    for p in game.players:
        print(f"  {p.name} の秘密：{p.secret} / 性格：{p.personality.name}")


if __name__ == "__main__":
    main()
