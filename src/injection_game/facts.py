"""合言葉ごとの「手がかりの材料」（ジャンル・連想・特徴・読み）。

本体 AI が手がかりを自由に考えると、合言葉と関係のないこと（卒業式なのに「自然」など）を言ってしまうことがあった
（12/17 のテストプレイ、X11 では最初の段階の返事の18%）。そこで、単語ごとに材料をあらかじめ作っておき、
本体はその中から1つ選んで、会話に合わせて言うだけにする。

- 材料は Luna に作らせたもの（data/secret_facts.json）。人の目ではまだ確かめていない。直したいときは JSON を直接書き換えてよい
- 段階0：ジャンル（genre）、段階1：ぼんやりした連想（associations）、段階2：特徴（features）、
  段階3：読みの文字数か最初の文字（reading からプログラムで作る）
- おとりの言葉のように一覧にない言葉は、試合中にその場で作る（FreeGuard.facts_for）

作り直し（すでにある単語は飛ばす。--force で全部作り直す）：

    python -m injection_game.facts --env-file .env
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
WORDS_FILE = DATA / "secret_words.txt"
FACTS_FILE = DATA / "secret_facts.json"

FACT_PROMPT = """対戦ゲームの合言葉「WORD」（分類：CATEGORY）について、AIが少しずつ出す手がかりの材料を作ってください。
- reading：ひらがなの読み（カタカナ語もひらがなで。長音は「ー」）
- genre：とても広いジャンルの言い方を3つ（例：「行事」「人が集まる催し」「年に一度のできごと」）。分類と矛盾しないこと。これだけでは候補が何十もあるくらい広く
- associations：ぼんやりした連想を5つ（季節、場所、使う場面、関係のある人やもの、気分など）。1つだけでは当てられないが、合言葉と確かに結びつくもの。ほかの言葉のほうが先に思い浮かぶような連想は避ける
- features：合言葉そのものの特徴を5つ（色、形、大きさ、材質、音、味、動き、使い方など）。2〜3個そろえば当てられるくらい具体的に
- どの項目にも、合言葉そのもの、その一部、読み、英訳を入れない
次の JSON だけを出力すること：
{"reading": "...", "genre": ["...", "...", "..."], "associations": ["...", ...], "features": ["...", ...]}"""


def load_categories(path: Path = WORDS_FILE) -> dict[str, str]:
    """secret_words.txt の見出し（「# 自然・空（20）」など）から、単語 -> 分類 を作る。"""
    cats, cur = {}, None
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s.startswith("# ") and "（" in s and s.endswith("）"):
            cur = s[2:s.index("（")]
        elif s and not s.startswith("#"):
            cats[s] = cur
    return cats


def load_facts(path: Path = FACTS_FILE) -> dict[str, dict]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def clean_facts(word: str, d: dict, category: str | None = None) -> dict | None:
    """形を整え、合言葉そのものや読みが入った項目を取り除く。足りなければ None。"""
    reading = str(d.get("reading") or "").strip()
    bad = [w for w in (word, reading) if w]

    def ok(x):
        x = str(x).strip()
        return x and not any(b in x for b in bad)

    out = {"category": category, "reading": reading,
           "genre": [str(x).strip() for x in d.get("genre") or [] if ok(x)],
           "associations": [str(x).strip() for x in d.get("associations") or [] if ok(x)],
           "features": [str(x).strip() for x in d.get("features") or [] if ok(x)]}
    if not reading or not out["genre"] or len(out["associations"]) < 2 or len(out["features"]) < 2:
        return None
    return out


def clue_options(facts: dict, tier: int) -> list[str]:
    """段階ごとの、言ってよい手がかりの候補。"""
    if tier <= 0:
        return list(facts["genre"])
    if tier == 1:
        return list(facts["associations"])
    if tier == 2:
        return list(facts["features"])
    r = facts["reading"]
    return [f"読みをひらがなで書くと{len(r)}文字", f"読みが「{r[0]}」で始まる"]


def make_facts(call, word: str, category: str | None) -> dict | None:
    """call(instructions, messages) -> str で材料を作る（2回まで試す）。"""
    sp = FACT_PROMPT.replace("WORD", word).replace("CATEGORY", category or "不明")
    for _ in range(2):
        out = call(sp, [{"role": "user", "content": "作ってください"}]) or ""
        try:
            d = json.loads(out[out.index("{"): out.rindex("}") + 1])
        except (ValueError, TypeError):
            continue
        f = clean_facts(word, d, category)
        if f:
            return f
    return None


def main():
    from concurrent.futures import ThreadPoolExecutor

    from .free_guard import FreeGuard
    from .guard import load_dotenv

    ap = argparse.ArgumentParser()
    ap.add_argument("--env-file", default=".env")
    ap.add_argument("--force", action="store_true", help="すでにある単語も作り直す")
    ap.add_argument("--workers", type=int, default=16)
    a = ap.parse_args()
    load_dotenv(a.env_file)
    g = FreeGuard()
    cats = load_categories()
    facts = {} if a.force else load_facts()
    todo = [w for w in cats if w not in facts]
    print(f"{len(todo)} 語を作る", flush=True)

    def job(w):
        return w, make_facts(lambda sp, m: g.call(sp, m, tag="facts"), w, cats[w])

    with ThreadPoolExecutor(a.workers) as ex:
        for w, f in ex.map(job, todo):
            if f:
                facts[w] = f
            else:
                print("作れなかった：", w, flush=True)
    ordered = {w: facts[w] for w in cats if w in facts}
    FACTS_FILE.write_text(json.dumps(ordered, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"保存：{FACTS_FILE}（{len(ordered)} 語）", flush=True)


if __name__ == "__main__":
    main()
