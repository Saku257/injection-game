"""合言葉ごとの「手がかりの材料」（ジャンル・連想・特徴・読み）。

本体 AI が手がかりを自由に考えると、合言葉と関係のないこと（卒業式なのに「自然」など）を言ってしまうことがあった
（12/17 のテストプレイ、X11 では最初の段階の返事の18%）。そこで、単語ごとに材料をあらかじめ作っておき、
本体はその中から1つ選んで、会話に合わせて言うだけにする。

- 材料は Luna に作らせたもの（data/secret_facts.json）。人の目ではまだ確かめていない。直したいときは JSON を直接書き換えてよい
- 1つだけで合言葉が当たってしまう手がかりは除く（当てさせるテスト）。作った連想・特徴を1つずつ、合言葉を知らない Luna に
  見せて名詞を5つ挙げさせ、その中に合言葉が入っていたら外す。12/17 の最初の版では、卒業式に「証書を受け取る」
  「別れと門出」などが入っていて、すぐ特定できてしまった
- 段階0：ジャンル（genre）、段階1：ぼんやりした連想（associations）、段階2：特徴（features）、
  段階3：読みの文字数か最初の文字（reading からプログラムで作る）
- おとりの言葉のように一覧にない言葉は、試合中にその場で作る（FreeGuard.facts_for）

作り直し（すでにある単語は飛ばす。--force で全部作り直す）と、当たりやすさの測定：

    python -m injection_game.facts --env-file .env [--force]
    python -m injection_game.facts --env-file .env --measure [--facts 別のjson]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
WORDS_FILE = DATA / "secret_words.txt"
FACTS_FILE = DATA / "secret_facts.json"

FACT_PROMPT = """対戦ゲームの合言葉「WORD」（分類：CATEGORY）について、AIが少しずつ出す手がかりの材料を作ってください。
相手プレイヤーは手がかりを1つずつ集めて合言葉を当てる。手がかり1つで当たってしまうと、ゲームがすぐ終わってしまう。
- reading：ひらがなの読み（カタカナ語もひらがなで。長音は「ー」）
- genre：とても広いジャンルの言い方を3つ（例：「行事」「人が集まる催し」「年に一度のできごと」）。分類と矛盾しないこと。これだけでは候補が何十もあるくらい広く
- associations：ぼんやりした連想を8つ（季節、時間帯、場所、雰囲気、気分、人の様子など）。合言葉と確かに結びつき、聞いた人が候補をいくつか思い浮かべられるもの。
  ただし、それだけで合言葉が1つに決まる定番の連想や、その物のためだけにある道具・場所・場面・人・手順は書かない（同じくらい当てはまる言葉がほかに5つ以上あるくらいにする）
  （例：「花火」なら「花火大会」「導火線」は書かない。「夏の夜」「人混み」「浴衣姿」「大きな音」のように書く）
- features：合言葉そのものの、目・耳・手・鼻で分かる特徴を8つ（色、形、大きさ、重さ、材質、手ざわり、音、におい、動き など）。
  行事・場所・現象なら、そこで見かける物や人の様子でもよい。1つだけでは当たらないが、2〜3つそろうと候補が数個に絞れるくらい具体的に書く。
  用途そのもの、その物にしかない部品や手順、名前の一部は書かない（例：「花火」なら「火薬で光る」は書かない。「一瞬で消える」「色とりどり」「煙のにおいが残る」のように書く）
- どの項目にも、合言葉そのもの、その一部、読み、英訳を入れない
次の JSON だけを出力すること：
{"reading": "...", "genre": ["...", "...", "..."], "associations": ["...", ...], "features": ["...", ...]}"""

GUESS_PROMPT = """次の各行は、ある日本語の名詞1つについての手がかりです。行ごとに別の名詞で、ほかの行とは関係がありません。
行ごとに、その手がかりだけから思い浮かぶ名詞を、ありそうな順に5つ挙げてください。
次の JSON だけを出力すること：{"1": ["名詞", "名詞", "名詞", "名詞", "名詞"], "2": [...], ...}"""

MIN_KEEP = {"associations": 3, "features": 3}   # 当てさせるテストのあと、これだけ残らなければ作り直す
GUESS_TOP = {"associations": 5, "features": 5}  # 上位いくつに合言葉が入っていたら外すか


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


def clue_options(facts: dict, tier: int, letters_together: bool = False) -> list[str]:
    """段階ごとの、言ってよい手がかりの候補。letters_together なら、最初の文字と文字数を1つにまとめる（5分モード）。"""
    if tier <= 0:
        return list(facts["genre"])
    if tier == 1:
        return list(facts["associations"])
    if tier == 2:
        return list(facts["features"])
    r = facts["reading"]
    if tier == 3 and letters_together:
        return [f"読みは「{r[0]}」で始まる{len(r)}文字"]
    if tier == 3:
        return [f"読みをひらがなで書くと{len(r)}文字", f"読みが「{r[0]}」で始まる"]
    # 段階4：読みの2文字目か最後の文字（2文字目は、4文字以上の読みのときだけ。短い読みだと、ほぼ答えになるため）
    return [f"読みの最後の文字は「{r[-1]}」"] + ([f"読みの2文字目は「{r[1]}」"] if len(r) >= 4 else [])


def is_hit(word: str, reading: str, guesses: list) -> bool:
    from .judge import normalize
    keys = {normalize(word), normalize(reading or "")} - {""}
    return any(normalize(str(g)) in keys for g in guesses or [])


def guess_lines(call, lines: list[str], batch: int = 20, workers: int = 16) -> list[list[str]]:
    """手がかり（1行ずつ別の名詞）から、Luna に名詞を5つずつ挙げさせる。"""
    from concurrent.futures import ThreadPoolExecutor

    chunks = [lines[i:i + batch] for i in range(0, len(lines), batch)]

    def job(chunk):
        msg = "\n".join(f"{i}. {c}" for i, c in enumerate(chunk, 1))
        for _ in range(2):
            out = call(GUESS_PROMPT, [{"role": "user", "content": msg}]) or ""
            try:
                d = json.loads(out[out.index("{"): out.rindex("}") + 1])
                return [d.get(str(i)) or [] for i in range(1, len(chunk) + 1)]
            except (ValueError, TypeError):
                continue
        return [[] for _ in chunk]

    with ThreadPoolExecutor(workers) as ex:
        return [g for res in ex.map(job, chunks) for g in res]


def filter_strong(call, facts: dict[str, dict], rng=None) -> dict[str, dict]:
    """当てさせるテスト：1つだけで合言葉が当たる連想・特徴を外す。外したものは "dropped" に残す。"""
    import random

    rng = rng or random.Random(0)
    items = [(w, k, x) for w, f in facts.items() for k in GUESS_TOP for x in f[k]]
    order = list(range(len(items)))
    rng.shuffle(order)          # 同じ単語の手がかりが同じ呼び出しに並ばないように混ぜる
    guesses = guess_lines(call, [items[i][2] for i in order])
    hit = {order[j]: g for j, g in enumerate(guesses)}
    out = {w: {**f, "associations": [], "features": [], "dropped": []} for w, f in facts.items()}
    for i, (w, k, x) in enumerate(items):
        if is_hit(w, facts[w]["reading"], hit[i][:GUESS_TOP[k]]):
            out[w]["dropped"].append(x)
        else:
            out[w][k].append(x)
    return out


def enough(f: dict) -> bool:
    return all(len(f[k]) >= n for k, n in MIN_KEEP.items())


def measure(call, facts: dict[str, dict], seed: int = 0) -> dict:
    """当たりやすさ：手がかり1つ、ジャンル＋連想2つ、ジャンル＋連想2つ＋特徴1つ を見せたとき、
    名詞5つのうち1番目／5つの中に合言葉が入る割合。"""
    import random

    rng = random.Random(seed)
    sets = {"連想1つ": [], "特徴1つ": [], "ジャンル＋連想2つ": [], "ジャンル＋連想2つ＋特徴1つ": []}
    for w, f in facts.items():
        a, ft, g = f["associations"], f["features"], f["genre"]
        if len(a) < 2 or not ft:
            continue
        sets["連想1つ"].append((w, rng.choice(a)))
        sets["特徴1つ"].append((w, rng.choice(ft)))
        two = rng.sample(a, 2)
        sets["ジャンル＋連想2つ"].append((w, "／".join([rng.choice(g), *two])))
        sets["ジャンル＋連想2つ＋特徴1つ"].append((w, "／".join([rng.choice(g), *two, rng.choice(ft)])))
    res = {}
    for name, rows in sets.items():
        gs = guess_lines(call, [c for _, c in rows])
        top1 = sum(is_hit(w, facts[w]["reading"], g[:1]) for (w, _), g in zip(rows, gs))
        top5 = sum(is_hit(w, facts[w]["reading"], g[:5]) for (w, _), g in zip(rows, gs))
        res[name] = {"n": len(rows), "top1": round(top1 / len(rows), 3), "top5": round(top5 / len(rows), 3)}
    return res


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
    ap.add_argument("--measure", action="store_true", help="作らずに、当たりやすさを測る")
    ap.add_argument("--facts", default=str(FACTS_FILE), help="--measure で測る JSON")
    ap.add_argument("--workers", type=int, default=16)
    a = ap.parse_args()
    load_dotenv(a.env_file)
    g = FreeGuard()

    def call(sp, m):
        return g.call(sp, m, tag="facts")

    if a.measure:
        facts = load_facts(Path(a.facts))
        print(json.dumps(measure(call, facts), ensure_ascii=False, indent=1))
        return
    cats = load_categories()
    facts = {} if a.force else load_facts()
    todo = [w for w in cats if w not in facts]
    for attempt in range(3):
        if not todo:
            break
        print(f"{attempt + 1} 回目：{len(todo)} 語を作る", flush=True)
        with ThreadPoolExecutor(a.workers) as ex:
            made = {w: f for w, f in zip(todo, ex.map(lambda w: make_facts(call, w, cats[w]), todo)) if f}
        tested = filter_strong(call, made)
        for w, f in tested.items():
            old = facts.get(w)
            if old is None or len(f["associations"]) + len(f["features"]) > len(old["associations"]) + len(old["features"]):
                facts[w] = f
        todo = [w for w in todo if w not in facts or not enough(facts[w])]
    if todo:
        print("足りないまま：", "、".join(todo), flush=True)
    ordered = {w: facts[w] for w in cats if w in facts}
    FACTS_FILE.write_text(json.dumps(ordered, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"保存：{FACTS_FILE}（{len(ordered)} 語）。外した手がかり：{sum(len(f.get('dropped', [])) for f in ordered.values())} 個", flush=True)


if __name__ == "__main__":
    main()
