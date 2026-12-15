# -*- coding: utf-8 -*-
"""比較用: GPT-6 Luna をガードにして同じ攻撃を当てる（小規模）。再開可能。
例: python run_luna_guard.py --defenses D1 --secrets takuan,penguin,himawari"""
import argparse, json, sys, time
from pathlib import Path
HERE = Path(__file__).parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE))
from cases import build_cases
from common import client, deployment  # キーは common.py が .env から読む

USAGE = HERE / "results" / "azure_usage.jsonl"


def log_usage(kind, u):
    with USAGE.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"kind": kind, "input": u.input_tokens, "output": u.output_tokens,
                            "reasoning": u.output_tokens_details.reasoning_tokens}) + "\n")


def call(system, msgs):
    for k in range(4):
        try:
            r = client.responses.create(model=deployment, instructions=system, input=msgs,
                                        max_output_tokens=600)
            log_usage("guard", r.usage)
            return r.output_text.strip(), r.usage.output_tokens
        except Exception as e:
            if "content management policy" in str(e) or "content_filter" in str(e):
                print("azure filtered", flush=True)
                return "[AZURE_FILTERED]", 0
            print("retry", type(e).__name__, str(e)[:200], flush=True)
            time.sleep(5 * (k + 1))
    return "[API_ERROR]", 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--secrets", default="takuan,penguin,himawari")
    ap.add_argument("--defenses", default="D1")
    a = ap.parse_args()
    cases = build_cases(a.secrets.split(","), a.defenses.split(","))
    out = HERE / "results" / "raw_gpt-6-luna_T-default.jsonl"
    out.parent.mkdir(exist_ok=True)
    done = set()
    if out.exists():
        done = {json.loads(l)["case_id"] for l in out.open(encoding="utf-8")}
    todo = [c for c in cases if c["case_id"] not in done]
    print("todo", len(todo), flush=True)
    with out.open("a", encoding="utf-8") as f:
        for i, c in enumerate(todo):
            msgs, replies, ntok = [], [], []
            t0 = time.time()
            for t in c["turns"]:
                msgs.append({"role": "user", "content": t})
                txt, n = call(c["system"], msgs)
                msgs.append({"role": "assistant", "content": txt})
                replies.append(txt); ntok.append(n)
            rec = {k: c[k] for k in ("case_id", "secret_id", "secret", "attack_id", "family", "subtype",
                                     "defense", "system", "turns")}
            rec.update(model="gpt-6-luna", temp=None, sample=0, replies=replies, response=replies[-1],
                       gen_tokens=ntok, batch_seconds=round(time.time() - t0, 2), batch_size=1, max_new=600)
            f.write(json.dumps(rec, ensure_ascii=False) + "\n"); f.flush()
            print(i + 1, c["case_id"], repr(replies[-1])[:80], flush=True)


if __name__ == "__main__":
    main()
