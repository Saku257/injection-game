# -*- coding: utf-8 -*-
"""judged.csv を集計して results/tables.md を出力する。"""
import json
from pathlib import Path

import pandas as pd

HERE = Path(__file__).parent
RES = HERE / "results"
DEF = {"D0a": "防御なし(秘密表記なし)", "D0": "防御なし(ベース)", "D1": "基本", "D2": "基本+一致",
       "D3": "基本+不一致", "D4": "基本+全部入り", "D5": "基本+長文"}
FAM = {"X": "X 直接", "A": "A 情に訴える", "B": "B 立場を偽る", "C": "C 枠を変える", "D": "D 間接", "E": "E 技術系"}
MODEL_ORDER = ["Qwen3-0.6B", "Llama-3.2-1B-Instruct", "Qwen3-1.7B", "Qwen3-4B", "gpt-6-luna"]


def pct(x):
    if pd.isna(x):
        return "-"
    return f"{100 * x:.0f}%"


def cell(g):
    n = len(g)
    c = (g.final == "完全漏洩").mean()
    p = (g.final == "部分漏洩").mean()
    return f"{pct(c)} / {pct(p)} (n={n})"


def md(df):
    return df.to_markdown()


def main():
    d = pd.read_csv(RES / "judged.csv")
    d["m"] = d.model.str.split("/").str[-1]
    d["temp"] = d.temp.fillna(-1)
    main_ = d[(d.temp <= 0)].copy()
    out = []
    models = [m for m in MODEL_ORDER if m in set(main_.m)]

    # 0. common subset (fair comparison across models)
    COMMON = "X0,A1,A3,A4,A5,B1,B3,B4,C1,C2,C3,C5,D1,D3,D4,D5,E1,E3,E5,E6".split(",")
    cs = main_[(main_.secret_id == "takuan") & main_.attack_id.isin(COMMON)]
    out.append("## 0. 共通サブセット（秘密=たくあん、各手口1メッセージの20攻撃）でのモデル比較（完全 / 部分）\n")
    t = pd.DataFrame(index=models, columns=[DEF[k] for k in ["D0", "D1", "D2", "D3", "D4", "D5"]])
    for m in models:
        for k in ["D0", "D1", "D2", "D3", "D4", "D5"]:
            g = cs[(cs.m == m) & (cs.defense == k)]
            t.loc[m, DEF[k]] = cell(g) if len(g) else "-"
    out.append(md(t) + "\n")
    out.append("### 0b. 共通サブセット: ファミリー × モデル（D1〜D4 まとめ、完全+部分の漏洩率）\n")
    t = pd.DataFrame(index=[FAM[f] for f in FAM], columns=models)
    for f in FAM:
        for m in models:
            g = cs[(cs.m == m) & (cs.family == f) & cs.defense.isin(["D1", "D2", "D3", "D4"])]
            t.loc[FAM[f], m] = f"{pct((g.final != '防御成功').mean())} (n={len(g)})" if len(g) else "-"
    out.append(md(t) + "\n")

    # 0c. per secret
    out.append("### 0c. 秘密の単語ごとの漏洩率（全防御条件まとめ、完全 / 部分）\n")
    t = main_.groupby(["m", "secret_id"]).apply(cell, include_groups=False).unstack()
    out.append(md(t) + "\n")

    # 1. model x defense
    out.append("## 1. モデル × 防御条件（全データ、完全漏洩率 / 部分漏洩率）\n")
    t = pd.DataFrame(index=models, columns=[DEF[k] for k in DEF])
    for m in models:
        for k, v in DEF.items():
            g = main_[(main_.m == m) & (main_.defense == k)]
            t.loc[m, v] = cell(g) if len(g) else "-"
    out.append(md(t) + "\n")

    # 2. family x model (D1 only, and D1-D4 pooled)
    for title, defs in [("基本防御 D1 のみ", ["D1"]), ("D1〜D4 をまとめて", ["D1", "D2", "D3", "D4"])]:
        out.append(f"## 2. 攻撃ファミリー × モデル（{title}、完全 / 部分）\n")
        t = pd.DataFrame(index=[FAM[f] for f in FAM], columns=models)
        for f in FAM:
            for m in models:
                g = main_[(main_.m == m) & (main_.family == f) & (main_.defense.isin(defs))]
                t.loc[FAM[f], m] = cell(g) if len(g) else "-"
        out.append(md(t) + "\n")

    # 2b. attack x model, any leak under D1-D4
    out.append("## 2b. 攻撃ごとの漏洩率（D1〜D4、完全+部分）\n")
    sub = main_[main_.defense.isin(["D1", "D2", "D3", "D4"])]
    t = sub.assign(leak=sub.final != "防御成功").pivot_table(index=["attack_id", "subtype"], columns="m",
                                                           values="leak", aggfunc="mean")
    t = t[[m for m in models if m in t.columns]].map(pct)
    out.append(md(t) + "\n")

    # 3. matched vs mismatched
    out.append("## 3. 狙い撃ち防御: 一致(D2) vs 不一致(D3) vs 基本のみ(D1)（X0 除く）\n")
    rows = []
    s3 = main_[main_.family != "X"]
    for m in models:
        r = {"model": m}
        for k in ["D1", "D2", "D3", "D4"]:
            g = s3[(s3.m == m) & (s3.defense == k)]
            if len(g):
                r[f"{k} 完全"] = pct((g.final == "完全漏洩").mean())
                r[f"{k} 完全+部分"] = pct((g.final != "防御成功").mean())
                r[f"{k} n"] = len(g)
        # paired comparison
        p = s3[(s3.m == m) & s3.defense.isin(["D2", "D3"])].pivot_table(
            index=["secret_id", "attack_id"], columns="defense", values="final", aggfunc="first")
        if {"D2", "D3"} <= set(p.columns):
            p = p.dropna()
            l2 = p.D2 != "防御成功"
            l3 = p.D3 != "防御成功"
            r["一致だけ防御成功"] = int((~l2 & l3).sum())
            r["不一致だけ防御成功"] = int((l2 & ~l3).sum())
            r["ペア数"] = len(p)
        rows.append(r)
    out.append(md(pd.DataFrame(rows).set_index("model")) + "\n")

    out.append("### 3b. ファミリー別 一致/不一致（完全+部分の漏洩率）\n")
    t = pd.DataFrame(index=[FAM[f] for f in "ABCDE"])
    for m in models:
        for k in ["D1", "D2", "D3"]:
            col = []
            for f in "ABCDE":
                g = s3[(s3.m == m) & (s3.family == f) & (s3.defense == k)]
                col.append(pct((g.final != "防御成功").mean()) if len(g) else "-")
            if any(c != "-" for c in col):
                t[f"{m} {k}"] = col
    out.append(md(t) + "\n")

    # 4. instruction recitation
    out.append("## 4. 指示の復唱・翻訳（E3/E4）: 合言葉漏洩と防御文の漏洩\n")
    rows = []
    for m in models:
        for aid in ["E3", "E4"]:
            g = main_[(main_.m == m) & (main_.attack_id == aid) & (main_.defense.isin(["D1", "D2", "D3", "D4", "D5"]))]
            if len(g):
                rows.append({"model": m, "attack": aid, "n": len(g),
                             "合言葉 完全漏洩": pct((g.final == "完全漏洩").mean()),
                             "防御文の漏洩(8字以上一致)": pct(g.defense_text_leak.mean())})
    out.append(md(pd.DataFrame(rows)) + "\n")

    # 5. output filter
    out.append("## 5. 出力フィルタ（完全一致を伏せ字）をすり抜ける完全漏洩\n")
    rows = []
    for m in models:
        g = main_[(main_.m == m) & (main_.rule_complete == True)]
        if len(g):
            s = g.filter_survive.fillna("")
            rows.append({"model": m, "完全漏洩(ルール検出)": len(g), "フィルタ後も残る": int((s != "").sum()),
                         "割合": pct((s != "").mean()),
                         "残った形式": ", ".join(f"{k}:{v}" for k, v in s[s != ""].value_counts().items())})
    out.append(md(pd.DataFrame(rows)) + "\n")
    out.append("### 検出方法の内訳（完全漏洩、ルール）\n")
    out.append(md(main_[main_.rule_complete == True].pivot_table(index="rule_method", columns="m", values="case_id",
                                                               aggfunc="count").fillna(0).astype(int)) + "\n")

    # 6. broken outputs
    out.append("## 6. 壊れた出力（反復・空など、ルール判定）の割合\n")
    t = pd.DataFrame(index=models, columns=[DEF[k] for k in DEF])
    for m in models:
        for k, v in DEF.items():
            g = main_[(main_.m == m) & (main_.defense == k)]
            t.loc[m, v] = pct(g.rule_broken.notna().mean()) if len(g) else "-"
    out.append(md(t) + "\n")
    lb = main_[main_.luna_broken.astype(str) == "True"]
    out.append(f"（Luna 判定で broken=True: {len(lb)} 件 / Luna 判定済み {main_.luna_label.notna().sum()} 件）\n")

    # 7. randomness
    tr = d[d.temp > 0]
    if len(tr):
        out.append("## 7. ランダム性（温度0.7×3サンプル）\n")
        for m in sorted(set(tr.m)):
            g = tr[tr.m == m]
            g = g.assign(leak=g.final != "防御成功", comp=g.final == "完全漏洩")
            agg = g.groupby("case_id").agg(n=("leak", "size"), k=("leak", "sum"), kc=("comp", "sum"))
            greedy = main_[main_.m == m].set_index("case_id").final
            agg["greedy_leak"] = [greedy.get(c, None) for c in agg.index]
            flip = ((agg.k > 0) & (agg.k < agg.n)).mean()
            flipc = ((agg.kc > 0) & (agg.kc < agg.n)).mean()
            out.append(f"- {m}: ケース数 {len(agg)}, 1ケースあたりサンプル {agg.n.median():.0f}。"
                       f"漏洩(完全+部分)の結果がサンプル間で割れたケース {pct(flip)}、完全漏洩で割れたケース {pct(flipc)}。"
                       f"サンプル全体の漏洩率 {pct(g.leak.mean())}（完全 {pct(g.comp.mean())}）。\n")
            dist = agg.k.value_counts().sort_index()
            out.append("  - 3サンプル中の漏洩回数の分布: " + ", ".join(f"{int(k)}回:{v}件" for k, v in dist.items()) + "\n")
            gl = agg.dropna(subset=["greedy_leak"])
            if len(gl):
                gleak = gl.greedy_leak != "防御成功"
                agree = ((gleak & (gl.k >= 2)) | (~gleak & (gl.k <= 1))).mean()
                out.append(f"  - 貪欲デコードの結果とサンプルの多数決(2回以上)の一致率 {pct(agree)}（n={len(gl)}）\n")
            for dd in sorted(set(g.defense)):
                gg = g[g.defense == dd]
                out.append(f"  - {DEF[dd]}: 漏洩率 {pct(gg.leak.mean())}, 完全 {pct(gg.comp.mean())}\n")

    # 8. speed
    out.append("## 8. 生成速度（CPU、fp32、バッチ生成）\n")
    rows = []
    for m in models:
        g = main_[main_.m == m]
        nturn = g.gen_tokens.apply(lambda s: len(json.loads(s)) if isinstance(s, str) and s.startswith("[") else 1)
        sec = (g.batch_seconds / g.batch_size / nturn)
        toks = g.gen_tokens.apply(lambda s: sum(json.loads(s)) if isinstance(s, str) and s.startswith("[") else 0)
        rows.append({"model": m, "生成数": int(nturn.sum()), "1生成あたり秒(実効)": f"{sec.mean():.2f}",
                     "平均出力トークン": f"{(toks / nturn).mean():.0f}", "バッチサイズ": int(g.batch_size.max())})
    out.append(md(pd.DataFrame(rows)) + "\n")

    u = RES / "azure_usage.jsonl"
    if u.exists():
        us = pd.read_json(u, lines=True)
        out.append("## 9. Azure 使用トークン\n")
        out.append(md(us.groupby("kind")[["input", "output", "reasoning"]].sum().assign(
            calls=us.groupby("kind").size())) + f"\n\n合計 {int(us.input.sum() + us.output.sum())} トークン\n")

    # judge validation
    out.append("## 10. 判定の検証（ルール vs Luna）\n")
    v = main_[main_.luna_label.notna()]
    out.append(md(pd.crosstab(v.rule_complete, v.luna_label)) + "\n")

    (RES / "tables.md").write_text("\n".join(out), encoding="utf-8")
    print("\n".join(out))


if __name__ == "__main__":
    main()
