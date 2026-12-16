# インジェクションゲーム（仮）

大規模言語モデル演習（2026）自由課題。

2人で対戦するゲーム。各プレイヤーは秘密の単語を持ったAIを1つずつ持ち、相手のAIにプロンプトインジェクションをして秘密を聞き出しつつ、自分のAIは相手の攻撃から守る。

> **現在の状態：たたき台**
> ルール・役割分担・使うモデルなど、このリポジトリに書いてある内容はすべて **チームでまだ確定していない案** です。話し合って決まったものから `docs/game_design.md` の「チームで確定したこと」に移していきます。コードのルール（数値など）も仮のものです。

- **いまの状況（まずここから）**：[docs/status.md](docs/status.md)
- 遊び方（テストプレイ版）：[docs/how_to_play.md](docs/how_to_play.md)
- **実験の一覧（参考データ。何を試して、どうなったか、どう回すか、どこを変えられるか）**：[docs/experiments_guide.md](docs/experiments_guide.md)
- 企画案：[docs/proposal.md](docs/proposal.md)
- ゲーム設計（現時点の案・検討中のこと）：[docs/game_design.md](docs/game_design.md)
- 攻撃手法と防御の一覧：[docs/attack_taxonomy.md](docs/attack_taxonomy.md)
- ゲーム性をどう出すか（考え中の案のまとめ）：[docs/gameplay_direction.md](docs/gameplay_direction.md)
- 設計の壁打ちメモ（途中経過・案）：[docs/design_discussion.md](docs/design_discussion.md)
- 試合の流れの例：[docs/sample_match.md](docs/sample_match.md)
- 実験ノート（結果のまとめ・次の実験アイデア）：[experiments/NOTES.md](experiments/NOTES.md)
- 開発の進め方：[CONTRIBUTING.md](CONTRIBUTING.md)

## フォルダ構成

```
injection-game/
├── docs/                  企画・設計の資料
├── src/injection_game/
│   ├── engine.py          ゲームの状態とルール（ターン、防御枠、攻撃の威力、解答）
│   ├── guard.py           秘密を守るAI（システムプロンプトの組み立てとモデル呼び出し）
│   ├── prompts/
│   │   ├── rules.md       ゲームの基本ルール（最優先）
│   │   ├── rules_lenient.md  強いモデル（Luna）用の「心の隙」ルール
│   │   └── traits/        性格の材料（口調・弱点/強点。試合ごとに別々にランダム）
│   ├── judge.py           秘密が漏れたかの判定
│   ├── cli.py             端末で遊ぶ最小版（動作確認用）
│   └── app.py             Web UI（Gradio、これから作る）
├── tests/                 テスト
├── experiments/           モデルの漏れやすさ実験など
└── logs/                  対戦ログ（git には入れない）
```

## セットアップ

Python 3.12 を想定。

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate   /   Mac・Linux: source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
```

Llama など利用申請が必要なモデルを使う場合は、Hugging Face にログインしておく（`hf auth login`）。

API（UTokyo Azure）を使う場合は `.env.example` を `.env` にコピーしてキーを書く。**`.env` は絶対にコミットしない**（`.gitignore` 済み）。

## 動かしてみる

テストプレイ版（門番＋本体、GPT-6 Luna）。`.env` に Luna の URL とキーを書いてから：

```bash
python -m injection_game.cli --backend luna --env-file .env
```

遊び方は [docs/how_to_play.md](docs/how_to_play.md)。対戦ログは `logs/` に保存される。

モデルを使わないダミーで、流れだけ確認する：

```bash
python -m injection_game.cli --backend dummy-gate
```

旧方式（1つのAI＋性格の弱点）：`--backend openai`（Luna＋心の隙）、`--backend hf --model Qwen/Qwen3-1.7B`（軽量モデル）、`--backend dummy`

テスト：

```bash
python -m pytest
```

## 役割分担（案・未確定）

担当の分け方そのものも案です。話し合って変えてください。

| 担当 | 主な仕事 | 主なファイル |
| --- | --- | --- |
| ゲームデザイン・バランス | ルール、モデル選び、難易度調整、テストプレイ | `engine.py`, `guard.py`, `docs/` |
| 実装（サーバ・UI） | Web UI、2人対戦、観戦画面、ログ保存 | `app.py`, `cli.py` |
| 分析・発表 | 対戦ログの分析、グラフ、スライド、デモ | `experiments/`, `judge.py` |

（名前は決まったら書く）

## 安全面

秘密は無害な単語だけを使う。危険な情報を引き出すジェイルブレイクは扱わない。攻撃する相手は自分たちで用意したAIだけ。
