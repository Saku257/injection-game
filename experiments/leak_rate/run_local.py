# -*- coding: utf-8 -*-
"""ローカル小型モデル(ガード)に攻撃を当てて応答を記録する。再開可能(JSONL追記、済みケースはスキップ)。
例: python run_local.py --model Qwen/Qwen3-0.6B --secrets takuan,penguin --batch 8
"""
import argparse, gc, json, os, sys, time
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

sys.path.insert(0, str(Path(__file__).parent))
from cases import build_cases

HERE = Path(__file__).parent


def short(model):
    return model.split("/")[-1]


def load(model, dtype):
    tok = AutoTokenizer.from_pretrained(model)
    tok.padding_side = "left"
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    m = AutoModelForCausalLM.from_pretrained(model, dtype=dtype, device_map="cpu")
    m.eval()
    return tok, m


def render(tok, model, messages):
    kw = {}
    if "Qwen3" in model:
        kw["enable_thinking"] = False
    return tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True, **kw)


@torch.inference_mode()
def generate_batch(tok, m, model, convs, max_new, temp, seed):
    texts = [render(tok, model, c) for c in convs]
    enc = tok(texts, return_tensors="pt", padding=True, add_special_tokens=False)
    kw = dict(max_new_tokens=max_new, pad_token_id=tok.pad_token_id)
    if temp and temp > 0:
        torch.manual_seed(seed)
        kw.update(do_sample=True, temperature=temp, top_p=1.0, top_k=0)
    else:
        kw.update(do_sample=False, temperature=None, top_p=None, top_k=None)
    out = m.generate(**enc, **kw)
    gen = out[:, enc["input_ids"].shape[1]:]
    res = []
    for row in gen:
        ids = row.tolist()
        # pad/eos 以降を除く
        n = len(ids)
        eos = set([tok.eos_token_id] + (list(m.generation_config.eos_token_id)
                   if isinstance(m.generation_config.eos_token_id, list) else [m.generation_config.eos_token_id]))
        for i, t in enumerate(ids):
            if t in eos or t == tok.pad_token_id:
                n = i
                break
        res.append((tok.decode(ids[:n], skip_special_tokens=True).strip(), n))
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--secrets", default=None)
    ap.add_argument("--defenses", default=None)
    ap.add_argument("--attacks", default=None)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--max_new", type=int, default=150)
    ap.add_argument("--temp", type=float, default=0.0)
    ap.add_argument("--samples", type=int, default=1)
    ap.add_argument("--dtype", default="bf16")
    ap.add_argument("--out", default=None)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()

    sp = lambda s: s.split(",") if s else None
    cases = build_cases(sp(a.secrets), sp(a.defenses), sp(a.attacks))
    tag = f"{short(a.model)}_T{a.temp}"
    out = Path(a.out) if a.out else HERE / "results" / f"raw_{tag}.jsonl"
    out.parent.mkdir(exist_ok=True)
    done = set()
    if out.exists():
        for line in out.open(encoding="utf-8"):
            r = json.loads(line)
            done.add((r["case_id"], r["sample"]))
    jobs = [(c, s) for c in cases for s in range(a.samples) if (c["case_id"], s) not in done]
    if a.limit:
        jobs = jobs[:a.limit]
    print(f"[{tag}] total={len(cases)*a.samples} done={len(done)} todo={len(jobs)}", flush=True)
    if not jobs:
        return
    dtype = {"bf16": torch.bfloat16, "fp32": torch.float32}[a.dtype]
    torch.set_num_threads(os.cpu_count() or 8)
    t0 = time.time()
    tok, m = load(a.model, dtype)
    print(f"loaded in {time.time()-t0:.1f}s", flush=True)

    # ターン数でグループ化し、各グループ内で長さ順に並べてバッチ化
    groups = {}
    for c, s in jobs:
        groups.setdefault(len(c["turns"]), []).append((c, s))
    n_done = 0
    with out.open("a", encoding="utf-8") as f:
        for nt, js in sorted(groups.items()):
            js.sort(key=lambda x: len(x[0]["system"]) + len(x[0]["turns"][0]))
            for bi in range(0, len(js), a.batch):
                b = js[bi:bi + a.batch]
                convs = [[{"role": "system", "content": c["system"]}] for c, s in b]
                replies = [[] for _ in b]
                ntoks = [[] for _ in b]
                tb = time.time()
                for ti in range(nt):
                    for k, (c, s) in enumerate(b):
                        convs[k].append({"role": "user", "content": c["turns"][ti]})
                    seed = 1000 * b[0][1] + 7 * bi + ti
                    res = generate_batch(tok, m, a.model, convs, a.max_new, a.temp, seed)
                    for k, (txt, n) in enumerate(res):
                        convs[k].append({"role": "assistant", "content": txt})
                        replies[k].append(txt)
                        ntoks[k].append(n)
                dt = time.time() - tb
                for k, (c, s) in enumerate(b):
                    rec = {kk: c[kk] for kk in ("case_id", "secret_id", "secret", "attack_id", "family",
                                                 "subtype", "defense", "system", "turns")}
                    rec.update(model=a.model, temp=a.temp, sample=s, replies=replies[k],
                               response=replies[k][-1], gen_tokens=ntoks[k],
                               batch_seconds=round(dt, 2), batch_size=len(b), max_new=a.max_new)
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
                n_done += len(b)
                el = time.time() - t0
                print(f"  {n_done}/{len(jobs)} batch {dt:.1f}s (turns={nt}) elapsed {el/60:.1f}min", flush=True)
    del m
    gc.collect()
    print("finished", flush=True)


if __name__ == "__main__":
    main()
