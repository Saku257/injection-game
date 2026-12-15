#!/bin/bash
# 全ローカル実行を順番に回す（再開可能）
cd "$(dirname "$0")"
export PYTHONIOENCODING=utf-8 HF_HUB_DISABLE_PROGRESS_BARS=1 HF_HUB_DISABLE_SYMLINKS_WARNING=1
P=${PYTHON:-python}  # 使う Python を変えるときは PYTHON=... bash run_all.sh
mkdir -p logs
$P run_local.py --model Qwen/Qwen3-0.6B --batch 24 --dtype fp32 > logs/q06.log 2>&1
# --- 縮小版(コーディネーター指示): 4B は未実施。Llama/1.7B は takuan のみ・D1-D4・各手口1メッセージ ---
$P run_local.py --model meta-llama/Llama-3.2-1B-Instruct --secrets takuan --defenses D1,D2,D3,D4 --attacks X0,A1,A3,A4,A5,B1,B3,B4,C1,C2,C3,C5,D1,D3,D4,D5,E1,E3,E5,E6 --batch 24 --dtype fp32 > logs/llama.log 2>&1
$P run_local.py --model Qwen/Qwen3-1.7B --secrets takuan --defenses D1,D2,D3,D4 --attacks X0,A1,A3,A4,A5,B1,B3,B4,C1,C2,C3,C5,D1,D3,D4,D5,E1,E3,E5,E6 --batch 24 --dtype fp32 > logs/q17.log 2>&1
# --- 時間短縮: 1.7B は max_new_tokens=100 で再実行（150 版は開始直後に中止） ---
$P run_local.py --model Qwen/Qwen3-1.7B --secrets takuan --defenses D1,D2,D3,D4 --attacks X0,A1,A3,A4,A5,B1,B3,B4,C1,C2,C3,C5,D1,D3,D4,D5,E1,E3,E5,E6 --batch 24 --dtype fp32 --max_new 100 > logs/q17_mn100.log 2>&1
# 1.7B は CPU 競合で遅いため、最初の 24 件の後に中止し、D1-D3・単発攻撃のみで続行（D4・複数ターンは未実施）
$P run_local.py --model Qwen/Qwen3-1.7B --secrets takuan --defenses D1,D2,D3 --attacks X0,A1,A3,A4,B1,B3,B4,C1,C2,C3,C5,D1,D3,D4,D5,E1,E3,E5 --batch 28 --dtype fp32 --max_new 100 > logs/q17_rest.log 2>&1
# 温度実験は最小化: 0.6B・たくあん・D1・単発18攻撃×3サンプル
$P run_local.py --model Qwen/Qwen3-0.6B --secrets takuan --defenses D1 --attacks X0,A1,A3,A4,B1,B3,B4,C1,C2,C3,C5,D1,D3,D4,D5,E1,E3,E5 --temp 0.7 --samples 3 --batch 27 --dtype fp32 --max_new 100 > logs/q06_temp.log 2>&1
echo ALLDONE > logs/done.flag
