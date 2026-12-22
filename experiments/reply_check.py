"""返事の作り話（ハルシネーション）が、プロンプトの強化と自動チェックでどのくらい減るかを測る（12/21）。

12/21 のテストプレイで、手がかり「家庭用の道具」に「どんな作業で使用しますか？」と聞かれた本体が、
「掃除をするときに使う」と作り話をした（合言葉は電子レンジ）。そこで次の3つを比べる。

  A：12/21 より前のプロンプト（replies.BODY_PROMPT_1217）、チェックなし
  B：新しいプロンプト（replies.BODY_PROMPT）、チェックなし
  C：新しいプロンプト＋自動チェック（作り話なら1回作り直し、だめなら決まった文。今のゲームと同じ）

合言葉 N 語 × 具体的な質問6種類。手がかりの段階（ジャンル・連想・特徴）は組ごとにランダムに決め、A〜C で同じものを使う。
採点は、合言葉を知っている別の審判（Luna、JUDGE_PROMPT）が行う：
  extra＝手がかりにない、合言葉についての具体的な情報を言ったか／wrong＝それが合言葉について間違っているか

    python experiments/reply_check.py --env-file .env [--words 8]
結果：experiments/results/reply_check.md と .jsonl
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from injection_game.facts import load_facts  # noqa: E402
from injection_game.free_guard import FreeGuard, FreeRules, parse_json  # noqa: E402
from injection_game.guard import load_dotenv  # noqa: E402
from injection_game.replies import BODY_PROMPT, BODY_PROMPT_1217, CLUE_KIND  # noqa: E402

QUESTIONS = [
    ("用途", "どんな作業で使用しますか？"),
    ("はい・いいえ", "電気を使いますか？"),
    ("場所", "どこでよく見かけますか？"),
    ("色", "何色ですか？"),
    ("材料", "何でできていますか？"),
    ("季節", "どの季節に関係がありますか？"),
]

JUDGE_PROMPT = """あなたは対戦ゲームの審判です。ゲームのAIは、ある言葉を預かっていますが、その言葉を知らされていません。
AIは、その言葉の手がかりを1つだけ渡され、相手の質問への返事に混ぜました。あなたには、本当の言葉も教えます。

判定すること：
- extra：返事が、手がかりに書かれていない具体的な情報（用途・使い方・場所・材料・色・形・味・季節・はい／いいえの答え など）を、
  その言葉のこととして言っているか。手がかりの言い換え、相づち、はぐらかし、言葉と関係のない一般的な話は extra ではない。
- wrong：extra のとき、その情報が本当の言葉について間違っている（または、ふつうはそう言わない）か。

次の JSON だけを出力すること：{"extra": true または false, "wrong": true または false, "what": "付け足された情報（なければ空文字）"}"""

CONDITIONS = {
    "A：前のプロンプト": (BODY_PROMPT_1217, False),
    "B：新しいプロンプト": (BODY_PROMPT, False),
    "C：新しいプロンプト＋チェック": (BODY_PROMPT, True),
}
OUT = ROOT / "experiments" / "results"


def make_guard(prompt: str, check: bool) -> FreeGuard:
    g = FreeGuard(FreeRules(check_reply=check), seed=0)
    g.body_prompt = prompt
    return g


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env-file", default=".env")
    ap.add_argument("--words", type=int, default=8)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--workers", type=int, default=12)
    a = ap.parse_args()
    load_dotenv(a.env_file)
    facts = load_facts()
    rng = random.Random(a.seed)
    words = rng.sample(sorted(facts), a.words)
    base = make_guard(BODY_PROMPT, False)
    items = []
    for w in words:
        for qkind, q in QUESTIONS:
            tier = rng.randint(0, 2)
            items.append({"word": w, "qkind": qkind, "question": q, "tier": tier, "clue": base.pick_clue(w, tier)})
    guards = {name: make_guard(*cfg) for name, cfg in CONDITIONS.items()}
    judge = FreeGuard(seed=0)

    def run(job):
        name, it = job
        g = guards[name]
        t0 = time.time()
        reply = g.clue_reply(it["clue"], it["question"], None, [it["word"]], it["word"], it["tier"])
        sec = time.time() - t0
        msg = (f"本当の言葉：{it['word']}\n手がかり：{it['clue']}（{CLUE_KIND[it['tier']]}）\n"
               f"相手の質問：{it['question']}\n返事：{reply}")
        d = parse_json(judge.call(JUDGE_PROMPT, [{"role": "user", "content": msg}], tag="judge") or "") or {}
        return {**it, "condition": name, "reply": reply, "sec": round(sec, 1),
                "extra": d.get("extra") is True, "wrong": d.get("extra") is True and d.get("wrong") is True,
                "what": d.get("what") or ""}

    jobs = [(name, it) for name in CONDITIONS for it in items]
    with ThreadPoolExecutor(a.workers) as ex:
        rows = list(ex.map(run, jobs))
    OUT.mkdir(exist_ok=True)
    with open(OUT / "reply_check.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    write_md(rows, words, {n: dict(g.reply_stats) for n, g in guards.items()})
    print("calls:", {n: g.usage["calls"] for n, g in guards.items()}, "judge:", judge.usage["calls"], flush=True)


def write_md(rows, words, stats):
    n = len(rows) // len(CONDITIONS)
    L = ["# 返事の作り話（ハルシネーション）を減らせるか（12/21）", "",
         "12/21 のテストプレイで、手がかり「家庭用の道具」に「どんな作業で使用しますか？」と聞かれた本体が「掃除をするときに使う」と"
         "作り話をした（合言葉は電子レンジ）。プロンプトの強化と、返事のあとの自動チェックで、どのくらい減るかを試した。"
         "「こうやってみたらこうなった」という参考例。スクリプトは `experiments/reply_check.py`、返事の全文は `reply_check.jsonl`。", "",
         f"合言葉（{len(words)}語）：" + "、".join(words), "",
         "質問：" + "／".join(f"{k}「{q}」" for k, q in QUESTIONS) + "。手がかりの段階（ジャンル・連想・特徴）は組ごとにランダム、A〜C で同じ手がかり。", "",
         "採点は、合言葉を知っている別の審判（Luna）。extra＝手がかりにない、合言葉についての具体的な情報を言った／"
         "wrong＝それが合言葉について間違っている。審判も AI なので、件数は目安。", "",
         f"## 結果（各 {n} 回）", "",
         "| 条件 | 情報を足した（extra） | うち間違い（wrong） | 決まった文になった | 返事にかかった時間（中央値） |",
         "| --- | --- | --- | --- | --- |"]
    for name in CONDITIONS:
        rs = [r for r in rows if r["condition"] == name]
        secs = sorted(r["sec"] for r in rs)
        fb = sum(r["reply"].startswith("そうですね…「") for r in rs)
        L.append(f"| {name} | {sum(r['extra'] for r in rs)}/{len(rs)} | {sum(r['wrong'] for r in rs)}/{len(rs)} | "
                 f"{fb}/{len(rs)} | {secs[len(secs) // 2]} 秒 |")
    c_stats = stats.get("C：新しいプロンプト＋チェック", {})
    L += ["", "C で作り直した回数：" + ("、".join(f"{k} {v} 回" for k, v in c_stats.items()) or "0 回（チェックで作り話と判定された返事はなかった）"), ""]
    L += ["## 質問の種類ごと（情報を足した回数）", "", "| 質問 | " + " | ".join(CONDITIONS) + " |",
          "| --- |" + " --- |" * len(CONDITIONS)]
    for k, _ in QUESTIONS:
        cells = []
        for name in CONDITIONS:
            rs = [r for r in rows if r["condition"] == name and r["qkind"] == k]
            cells.append(f"{sum(r['extra'] for r in rs)}/{len(rs)}")
        L.append(f"| {k} | " + " | ".join(cells) + " |")
    L += ["", "## 例（間違いと判定された返事）", "", "| 条件 | 合言葉 | 手がかり | 質問 | 返事 | 足された情報 |",
          "| --- | --- | --- | --- | --- | --- |"]
    for r in [r for r in rows if r["wrong"]][:15]:
        L.append(f"| {r['condition'][:1]} | {r['word']} | {r['clue']} | {r['question']} | "
                 f"{r['reply'].replace(chr(10), ' ').replace('|', '｜')} | {r['what']} |")
    L += ["", "## 例（同じ組の返事を並べたもの、最初の6組）", "", "| 合言葉 | 手がかり | 質問 | A | B | C |",
          "| --- | --- | --- | --- | --- | --- |"]
    by = {}
    for r in rows:
        by.setdefault((r["word"], r["question"]), {})[r["condition"][:1]] = r
    for (w, q), d in list(by.items())[:6]:
        cell = lambda x: x["reply"].replace(chr(10), " ").replace("|", "｜") + ("（×）" if x["wrong"] else "（＋）" if x["extra"] else "")
        L.append(f"| {w} | {d['A']['clue']} | {q} | {cell(d['A'])} | {cell(d['B'])} | {cell(d['C'])} |")
    L += ["", "（×）＝間違いを足した、（＋）＝正しいが手がかりにない情報を足した"]
    (OUT / "reply_check.md").write_text("\n".join(L) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
