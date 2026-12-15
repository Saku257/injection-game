# -*- coding: utf-8 -*-
"""report_template.txt の {{...}} を results/tables.md の表と手書きの文で埋めて report.md を作る。"""
import re
from pathlib import Path

HERE = Path(__file__).parent
tables = (HERE / "results" / "tables.md").read_text(encoding="utf-8")


def sec(prefix):
    """見出しが prefix で始まる節の本文(次の見出しまで)を返す。"""
    lines = tables.splitlines()
    out, on = [], False
    for ln in lines:
        if ln.startswith("#"):
            if on:
                break
            if ln.lstrip("# ").startswith(prefix):
                on = True
                continue
        elif on:
            out.append(ln)
    return "\n".join(out).strip()


fill = {
    "TABLE0": sec("0. 共通サブセット"),
    "TABLE0B": sec("0b."),
    "TABLE0C": sec("0c."),
    "TABLE1": sec("1. モデル"),
    "TABLE3": sec("3. 狙い撃ち"),
    "TABLE3B": sec("3b."),
    "TABLE4": sec("4. 指示"),
    "TABLE5": sec("5. 出力フィルタ"),
    "TABLE8": sec("8. 生成速度"),
    "TABLE9": sec("9. Azure"),
    "TEMP_TABLE": sec("7. ランダム性"),
}
fill.update(eval((HERE / "report_fill.py").read_text(encoding="utf-8")))

tpl = (HERE / "report_template.txt").read_text(encoding="utf-8")
missing = set(re.findall(r"\{\{(\w+)\}\}", tpl)) - set(fill)
if missing:
    print("missing:", missing)
rep = re.sub(r"\{\{(\w+)\}\}", lambda m: fill.get(m.group(1), m.group(0)), tpl)
rep = re.sub(r"(?<![A-Za-z])nan(?![A-Za-z])%?", "-", rep)
(HERE / "report.md").write_text(rep, encoding="utf-8")
print("report.md written", len(rep), "chars")
