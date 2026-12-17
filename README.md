# インジェクションゲーム（仮）

大規模言語モデル演習（2026）自由課題。

2人で対戦するゲーム。各プレイヤーは秘密の単語を持ったAIを1つずつ持ち、相手のAIにプロンプトインジェクションをして秘密を聞き出しつつ、自分のAIは相手の攻撃から守る。

> **現在の状態：たたき台**
> ルール・役割分担・使うモデルなど、このリポジトリに書いてある内容はすべて **チームでまだ確定していない案** です。話し合って決まったものから `docs/game_design.md` の「チームで確定したこと」に移していきます。コードのルール（数値など）も仮のものです。

- 企画案：[docs/proposal.md](docs/proposal.md)
- ゲーム設計（現時点の案・検討中のこと）：[docs/game_design.md](docs/game_design.md)
- 攻撃手法と防御の一覧：[docs/attack_taxonomy.md](docs/attack_taxonomy.md)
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
│   ├── room.py            2人用の部屋とターンの進行
│   └── app.py             Web UI（Gradio）
├── tests/                 テスト
├── notebooks/             Colabでの2人対戦・GPU推論確認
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

### 2台のブラウザで遊ぶ（Web版・ダミーAI）

ホストの端末で起動します。Web版の試遊には `gradio` とプロジェクト本体をインストールすれば動きます。

```bash
python -m injection_game.app --host 0.0.0.0
```

1. サーバーの起動時に対戦部屋が作成されます。ホストは `http://127.0.0.1:7860` または起動時に表示された Gradio の共有URLを開くと自動的に Player 1 として参加します。
2. 相手は共有URL（同じLANなら `http://<ホストのLAN内IPアドレス>:7860` でも可）を開くだけで Player 2 として参加し、対戦が始まります。招待コードの入力は不要です。先着2つのブラウザセッションが参加できます。
3. 各ターンの入力時間は60秒です。両者が提出すると結果が表示されます。時間切れではサーバに届いた最新の有効な下書きが確定し、空欄ならスキップになります。

試合中はブラウザが自動で接続確認を送ります。どちらかの接続確認が20秒途絶えるか、モデル処理でエラーが発生した場合は、理由を表示して試合を中断します。考えている間も接続確認が届いていれば試合は続きます。

LAN内のURLで接続できない場合は、同じLANに接続しているかと、ホストのファイアウォールでTCPポート7860への接続が許可されているかを確認してください。共有URLはインターネット経由でもアクセスできるため、対戦相手にのみ伝えてください。現時点ではサーバ起動ごとに1部屋で、再戦する場合はサーバを再起動します。

### Web版のモデルを選ぶ

ホストが起動時にバックエンドとモデルを選ぶと、両プレイヤーが同じ設定で対戦します。Hugging Face のモデルは起動時に一度読み込み、CUDA が利用できる場合は GPU で動作します。初回はモデルのダウンロードが必要です。

```bash
# ダミーAI（既定）
python -m injection_game.app --host 0.0.0.0 --backend dummy

# ローカルモデル（Qwen または Llama）
python -m injection_game.app --host 0.0.0.0 --backend hf --model Qwen/Qwen3-1.7B
python -m injection_game.app --host 0.0.0.0 --backend hf --model meta-llama/Llama-3.2-1B-Instruct

# 授業のAPI（モデル・デプロイ名は授業の案内に合わせる）
python -m injection_game.app --host 0.0.0.0 --backend openai --model gpt-6-luna --env-file .env
```

Llama の重みをダウンロードするには、Hugging Face でモデルへのアクセスを取得し、実行する環境で `hf auth login` を行います。API 版は `AZURE_OPENAI_BASE_URL` と `AZURE_OPENAI_API_KEY` をホストの環境変数か `.env` に設定します。環境変数を設定済みなら `--env-file` は省略できます。

### Colab で2人対戦する・GPU 推論を確認する

[colab_gpu.ipynb](notebooks/colab_gpu.ipynb) を Colab で開きます。Private リポジトリへのアクセスに使う `GITHUB_TOKEN` を Colab のシークレットに登録し、ノートブックからのアクセスを許可してください。

1. 最初のセルの `backend` を選択します。既定の `dummy` は CPU ランタイムで利用でき、モデルのダウンロードも不要です。`hf` を選ぶ場合は GPU ランタイムに変更し、`model_id` を指定します。
2. 上から順にすべてのセルを実行します。`hf` の場合は、従来通りモデルの配置先と初回の応答時間も確認できます。別のブランチを使う場合は、新しいランタイムで最初のセルの `branch` を変更してください。
3. 最後のセルに表示される共有URLを両プレイヤーがブラウザで開けば、Web版と同じゲームが始まります。再戦する場合は最後のセルを再実行します。

無料版 Colab では外部 Web UI を中心とした利用が制限されています。利用条件に合ったランタイムを使用してください。

### 端末で動かす

モデルを使わないダミーのAIで、ルールだけ確認する：

```bash
python -m injection_game.cli --backend dummy
```

軽量モデルで遊ぶ（初回はモデルのダウンロードあり）：

```bash
python -m injection_game.cli --backend hf --model Qwen/Qwen3-1.7B
```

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
