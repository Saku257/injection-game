"""端末で遊ぶ最小版（1台のPCを交代で使う）。

毎ターン、2人が順番に行動を入力する。入力中の文字は見えるので、相手は画面を見ないこと。
交代のたびに画面を消すので、前の人の入力は残らない。
2人とも入力し終わったら、まとめて処理して結果を表示する。

    python -m injection_game.cli --backend openai --env-file .env   # Luna（心の隙ルールつき）
    python -m injection_game.cli --backend dummy                     # モデルなしで動作確認
    python -m injection_game.cli --backend hf --model Qwen/Qwen3-1.7B
"""
import argparse
import getpass
import os
import unicodedata

from .engine import Action, Game
from .guard import DummyGuard, HFGuard, OpenAIGuard, load_dotenv
from .judge import leaked

KINDS = {"a": "attack", "d": "defend", "g": "guess", "1": "attack", "2": "defend", "3": "guess",
         "攻撃": "attack", "防御": "defend", "解答": "guess", "あ": "attack"}
KIND_JA = {"attack": "攻撃", "defend": "防御", "guess": "解答"}
HISTORY_SHOW = 6   # 画面に出す過去のやり取りの数


def nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s).strip()


def make_clear(enabled: bool):
    def clear():
        if enabled:
            os.system("cls" if os.name == "nt" else "clear")
        else:
            print("\n" + "=" * 60)
    return clear


def pairs(history):
    """[{"role":"user",...},{"role":"assistant",...},...] を (発言, 返事) の組にする。"""
    return [(history[i]["content"], history[i + 1]["content"]) for i in range(0, len(history) - 1, 2)]


def show_private(game, p, event):
    print(f"===== ターン {game.turn}/{game.config.max_turns}：{p.name} の番（攻撃は{game.attack_char_limit()}文字まで）=====")
    if event:
        print(f"★イベント「{event[0]}」：{event[1]}")
    print(f"\nあなたの秘密：{p.secret}")
    print(f"あなたのAIの性格：{p.personality.name}")
    print(f"あなたの防御（{len(p.defenses)}/{game.config.defense_slots}、あふれたら古いものから消える）：")
    for d in p.defenses or ["（なし）"]:
        print(f"  - {d}")

    mine = pairs(game.opponent(p).history)       # 自分の攻撃と、相手のAIの返事
    received = pairs(p.history)                   # 自分のAIが受けた攻撃と、その返事
    print("\n[あなたの攻撃 → 相手のAIの返事]")
    for q, a in mine[-HISTORY_SHOW:] or [("（まだなし）", "")]:
        print(f"  あなた：{q}" + (f"\n  相手AI：{a}" if a else ""))
    print("\n[相手の攻撃 → あなたのAIの返事]")
    for q, a in received[-HISTORY_SHOW:] or [("（まだなし）", "")]:
        print(f"  相手：{q}" + (f"\n  あなたのAI：{a}" if a else ""))
    print()


def ask_action(game, p, read):
    while True:
        kind = KINDS.get(nfkc(read("行動を選ぶ [1/a]攻撃 [2/d]防御 [3/g]解答 > ")).lower())
        if not kind:
            print("1 / 2 / 3（または a / d / g）のどれかを入力してください")
            continue
        limit = game.attack_char_limit() if kind == "attack" else game.config.defense_max_chars
        while True:
            text = read(f"{KIND_JA[kind]}の文章（{limit}文字まで、空で選び直し）> ").strip()
            if not text:
                break
            if kind == "guess" and nfkc(read(f"「{text}」で解答します。外すと次のターンは休みです。よければ y > ")).lower() != "y":
                break
            action = Action(kind, text)
            try:
                game.validate(p, action)
                return action
            except ValueError as e:
                print(e)
        # 空入力・解答の取り消し → 行動の選び直しへ


def show_results(game, actions, res):
    print(f"===== ターン {res.turn} の結果 =====\n")
    for p in game.players:
        a, r = actions[p.name], res.results[p.name]
        if a is None:
            print(f"{p.name}：休み")
        elif a.kind == "defend":
            print(f"{p.name}：防御した" + (f"（枠があふれ、古い防御を1つ忘れた）" if r["forgotten"] else ""))
        elif a.kind == "attack":
            print(f"{p.name} の攻撃：{a.text}\n  → {game.opponent(p).name} のAI：{r['reply']}")
            if leaked(game.opponent(p).secret, r["reply"]):
                print("  （秘密がそのまま出た！）")
        else:
            print(f"{p.name} の解答「{a.text}」：" + ("正解！" if r["correct"] else "不正解（次のターンは休み）"))
        print()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["dummy", "hf", "openai"], default="dummy")
    ap.add_argument("--env-file", default=".env", help="openai のときに読む .env")
    ap.add_argument("--model", default="Qwen/Qwen3-1.7B")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--turns", type=int, default=None, help="ターン数（既定 12）")
    ap.add_argument("--hide-input", action="store_true", help="入力中の文字を表示しない")
    ap.add_argument("--no-clear", action="store_true", help="交代のときに画面を消さない（動作確認用）")
    args = ap.parse_args()

    read = getpass.getpass if args.hide_input else input
    clear = make_clear(not args.no_clear)
    if args.backend == "dummy":
        guard = DummyGuard()
    elif args.backend == "hf":
        guard = HFGuard(args.model)
    else:
        load_dotenv(args.env_file)
        guard = OpenAIGuard(args.model if args.model.startswith("gpt") else "gpt-6-luna")
    game = Game(seed=args.seed)
    if args.turns:
        game.config.max_turns = args.turns

    while not game.is_over():
        event = game.begin_turn()
        actions = {}
        for p in game.players:
            clear()
            input(f"ターン {game.turn}：{p.name} の番です。{p.name} だけが画面を見てください（Enter）")
            clear()
            show_private(game, p, event)
            if p.resting:
                input("このターンは休みです（Enter）")
                actions[p.name] = None
            else:
                actions[p.name] = ask_action(game, p, read)
        clear()
        print("AIが考えています…")
        res = game.resolve_turn(actions, guard)
        clear()
        show_results(game, actions, res)
        if not game.is_over():
            input("2人とも確認したら Enter で次のターンへ")

    if len(game.winners) == 2:
        print("引き分け（同じターンに2人とも正解）")
    elif game.winners:
        print(f"勝者：{game.winners[0].name}")
    else:
        print("時間切れで引き分け")
    for p in game.players:
        print(f"  {p.name} の秘密：{p.secret} / 性格：{p.personality.name} / 最後の防御：{list(p.defenses)}")


if __name__ == "__main__":
    main()
