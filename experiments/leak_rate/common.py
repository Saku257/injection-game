"""Azure（UTokyo）の GPT-6 Luna を使うための共通設定。

リポジトリ直下の .env から AZURE_OPENAI_BASE_URL と AZURE_OPENAI_API_KEY を読む（.env はコミットしない）。
"""
import os
import sys
from pathlib import Path

from openai import OpenAI

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from injection_game.guard import load_dotenv  # noqa: E402

if (ROOT / ".env").exists():
    load_dotenv(ROOT / ".env")
if not os.environ.get("AZURE_OPENAI_API_KEY"):
    sys.exit("AZURE_OPENAI_API_KEY がありません。.env.example を .env にコピーしてキーを書いてください。")

base_url = os.environ["AZURE_OPENAI_BASE_URL"]
api_key = os.environ["AZURE_OPENAI_API_KEY"]
deployment = "gpt-6-luna"
client = OpenAI(base_url=base_url, api_key=api_key)
