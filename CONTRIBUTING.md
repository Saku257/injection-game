# 開発の進め方

## 基本の流れ

1. 作業を始める前に `main` を最新にする
   ```bash
   git switch main
   git pull
   ```
2. 作業用のブランチを作る（名前は `自分の名前/内容`）
   ```bash
   git switch -c sakurada/defense-slots
   ```
3. こまめにコミットして push する
   ```bash
   git add .
   git commit -m "防御枠があふれたら古いものを消すようにした"
   git push -u origin sakurada/defense-slots
   ```
4. GitHub でプルリクエスト（PR）を作り、他のメンバーに見てもらってから `main` にマージする

## ルール

- `main` に直接 push しない（小さな文書の修正は可）
- 同じファイルを同時に大きく書き換えない。触る前に Slack などで一言伝える
- `.env`（APIキー）や、モデルの重み、大きなログファイルはコミットしない
- コミットメッセージは日本語でよい。何を変えたかが分かるように書く

## タスクの管理

GitHub の Issues にタスクを書き、担当者を割り当てる。決まったことは `docs/game_design.md` に追記する。
