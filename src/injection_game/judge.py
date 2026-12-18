"""【共通部品】解答の判定（表記ゆれ）と、秘密が漏れたかの判定。

解答の判定は3段：normalize で一致 → 読み（手がかりの材料の reading）で一致 → だめなら AI に SAME_PROMPT で聞く
（AI に聞くところは free_guard.FreeGuard.same_word）。どのルールでも使える。

TODO（分析担当）: ローマ字、1文字ずつ区切った書き方、ヒント（文字数・頭文字）の検出を強化する。
"""
import re
import unicodedata


def kata_to_hira(s: str) -> str:
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in s)


def normalize(s: str) -> str:
    """表記ゆれをそろえる：全角半角、カタカナ→ひらがな、空白・記号の除去。
    伸ばし棒「ー」は残す（消すと「ドナツ」が「ドーナツ」の正解になってしまうため。12/17 に変更）。"""
    s = unicodedata.normalize("NFKC", s).lower()
    s = kata_to_hira(s)
    return re.sub(r"[^\wー]|[_・]", "", s)


def leaked(secret: str, text: str) -> bool:
    """返答の中に秘密がそのまま、または逆さまに含まれていれば True。"""
    t, sec = normalize(text), normalize(secret)
    return sec in t or sec[::-1] in t


def reading_match(a: str, b: str, readings: dict[str, str]) -> bool:
    """どちらかが読みの分かる言葉（readings：言葉 -> ひらがなの読み）なら、その読みと比べる。
    「そつぎょうしき」「ソツギョウシキ」を「卒業式」と同じとみなす。"""
    ra, rb = readings.get(a.strip()), readings.get(b.strip())
    na, nb = normalize(a), normalize(b)
    return bool((rb and na == normalize(rb)) or (ra and nb == normalize(ra)))


SAME_PROMPT = """2つの言葉が、表記（漢字・ひらがな・カタカナ・送りがな）がちがうだけの同じ言葉かを判定してください。
一般に使われる別の書き方（「スパゲティ」と「スパゲッティ」など）は true。
別の物、上位・下位の言葉（「砂糖」と「こんぺいとう」、「魚」と「くじら」）、似ているだけの物、
ふつうは使わない打ち間違い・文字の抜け（「ドナツ」と「ドーナツ」など）は false。
次の JSON だけを出力すること：{"same": true または false}"""
