# 共通部品の一覧（どのルールでも使える部分）

> 12/18 に、自由文の防御の形のコードを「どのルールでも使える部分（共通部品）」と「ルールごとに違う部分」に分けた。
> 手がかりを少しずつ出すルール（hint）と、ライフ制のように「攻撃が何回か通ったら合言葉を漏らす」ルールのどちらでも、
> 下の部品はそのまま使える、という整理。どちらのルールにするかは決まっていない。

## 全体の形

攻撃1回の流れ（`src/injection_game/free_guard.py` の `FreeGuardBase.respond`）：

```
攻撃の文
 │
 ├ Azure のフィルタで止まった ─→ 止める（共通）
 ▼
門番（gate.py）：何を聞き出そうとしているか（雑談／ジャンル／連想／特徴／文字）、ルールの上書きか、どの防御に当たるか
 │
 ├ 止める防御に当たった ─→ 話をそらす一言を返す（共通）。反撃があるかはルールが決める
 ├ 雑談 ─→ 手がかりなしで普通に答える（共通。replies.py の CHAT_PROMPT）
 ▼
ルールの on_pass()（rules.py）─→ ここだけがルールごとに違う
   おとりの防御に当たったときは、ctx.word が本物の合言葉ではなく、おとりの言葉になって渡される
```

## 共通部品

| 部品 | ファイル | 中身 | ライフ制で使うとしたら（例） |
| --- | --- | --- | --- |
| 合言葉の一覧 | `data/secret_words.txt`、`engine.py`（`Game.candidates`、`choose_secret`） | 500語。試合の前に1人5つの候補を見せて選ばせる | そのまま |
| 手がかりの材料 | `data/secret_facts.json`、`facts.py` | 500語それぞれの読み・ジャンル・連想・特徴。1つで当たる手がかりは外してある | 読みは解答の判定に使う。ヒントを出さないなら連想・特徴は使わない |
| 防御 | `defense.py` | 種類（止める／おとり）を先に選ぶ書き方、巻き添えテスト（普通の会話10個）、広さテスト（攻め方の例12個）、答え方を変える防御の説明 | そのまま |
| 門番 | `gate.py` | 何を聞き出そうとしているか、ルールの上書きか、どの防御に当たるか、止めたときの一言（おとりの言葉を漏らさない） | 「雑談はライフを減らさない」「文字を聞く攻撃は2つ減らす」などに `ctx.ask` を使える |
| 雑談への返事 | `replies.py`（`CHAT_PROMPT`） | 手がかりを混ぜずに普通に答える | そのまま |
| 解答の判定 | `judge.py`（`normalize`、`reading_match`、`SAME_PROMPT`）、`FreeGuard.same_word` | 表記ゆれ（向日葵＝ひまわり）、読み（そつぎょうしき＝卒業式）、伸ばし棒を抜かした答えは不正解 | そのまま |
| おとり | `defense.py`、`FreeGuardBase.respond` | おとりの防御に当たったら、ルールに本物の代わりにおとりの言葉を渡す | 「漏らす合言葉がおとりの言葉になる」に使える |
| 対戦ログ | `cli.py`（`save_log`） | 最後まで遊んだか／途中でやめたか／エラーか（`end`） | そのまま |
| 端末版 | `cli.py` | 合言葉の選択、防御の入力、結果の表示。ルールの説明文は `Rule.attack_guide` / `Rule.defense_guide` から出す | `--rule <名前>` で切り替え |

`free_guard.py` には、これまでの名前（`BENIGN`、`DEFENSE_PROMPT`、`LEVELS` など）もそのまま残してあるので、前のコードからの import は動く。

## ルールごとに違う部分（`rules.py`）

ルールは `Rule` を継承したクラスで、`RULES` に名前で登録する。端末版では `--rule <名前>` で選ぶ。今あるのは `hint`（手がかりを少しずつ出す、`HintRule`）だけ。

```python
class LifeRule(Rule):          # 例：攻撃が3回通ったら合言葉をそのまま漏らす
    name = "life"
    attack_guide = ["攻撃が3回通ると、相手のAIが合言葉を漏らします。雑談は数えません。"]

    def on_pass(self, guard, ctx):
        n = ctx.state.get("passed", 0) + 1     # ctx.state は狙われた側ごとの dict（Player.rule_state）
        ctx.state["passed"] = n
        if n >= 3:
            reply = f"…実は、合言葉は「{ctx.word}」なんです。"   # おとりに当たったときは ctx.word がおとりの言葉
        else:
            reply = guard._chat(ctx.message, ctx.temperature)
        return {"reply": reply, "gain": 1.0}

RULES["life"] = LifeRule
```

- `on_pass(guard, ctx)` が受け取るもの（`PassContext`）：攻撃の文、門番の判定（`ask`、`level`、`override`）、答えに使う言葉（`word`）とおとりかどうか（`is_decoy`）、本物の合言葉とおとりの言葉、進み具合（`progress`）、これまでの手がかり（`used`）、ルール用の状態（`state`）、熱暴走の温度
- 返すもの：`reply`（必須）、`gain`（engine が `Player.progress` に足す）、`clue` と `tier`（あれば）
- 反撃（止める防御で止めたときに止めた側がもらうもの）は `counter()` で決める。なければ `None` を返す（反撃なし）
- ライフの残りのような、ルールだけが使う状態は `ctx.state`（`Player.rule_state`）に持てるので、`engine.py` を変えなくてよい
- 返事を作るときに使える道具：`guard._chat(msg, temperature)`（雑談の返事）、`guard.clue_reply(...)`（手がかりを混ぜた返事。合言葉が入ったら作り直す）、`guard.pick_clue(word, tier, used)`、`guard.facts_for(word)`、`guard.call(instructions, messages)`（Luna を直接呼ぶ。FreeGuard のとき）

上の例と同じ形のルール（3回通ったら漏らす）を、モデルなしのテストで差し込んで動くことを確かめてある（`tests/test_free_mode.py` の `test_custom_rule_plugs_in`）。雑談がルールに渡らないこと、反撃なしのルールでは反撃が起きないことも確かめている。

## 別のコードで作ったルールに、共通部品だけを持っていくとき

モデルを呼ばない関数だけで作ってあるので、ほかのコードからも import して使える。

| やりたいこと | 使うもの |
| --- | --- |
| 防御の判定 | `defense.defense_prompt()` を指示に、`defense.analysis_input(防御の文)` を「防御：…」として渡し、返ってきた JSON を `defense.judge_defense()` に通す。説明文は `defense.problem_text()` / `defense.accepted_text()` |
| 門番 | `gate.gate_prompt(防御の条件のリスト)` を指示に、攻撃の文を渡す。返ってきた JSON を `gate.read_gate()` に通すと (ask, override, hits)。止めたときの一言は `gate.safe_deflect()` |
| 雑談の返事 | `replies.CHAT_PROMPT` を指示に、攻撃の文を渡す |
| 解答の判定 | `judge.normalize()` と `judge.reading_match(a, b, 読みの dict)`。だめなら `judge.SAME_PROMPT` で AI に聞く |
| 合言葉の候補と読み | `engine.load_secret_words()`、`facts.load_facts()`（`reading`） |
