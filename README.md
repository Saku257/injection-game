# PROMPT DUEL ～プロンプトインジェクション対戦ゲーム～

大規模言語モデル演習（2026）自由課題。

2人で対戦するゲーム。各プレイヤーは秘密の単語を持ったAIを1つずつ持ち、相手のAIにプロンプトインジェクションをして秘密を聞き出しつつ、自分のAIは相手の攻撃から守る。

> **現在の状態：たたき台**
> ルール・役割分担・使うモデルなど、このリポジトリに書いてある内容はすべて **チームでまだ確定していない案** です。話し合って決まったものから `docs/game_design.md` の「チームで確定したこと」に移していきます。コードのルール（数値など）も仮のものです。

- **いまの状況（まずここから）**：[docs/status.md](docs/status.md)
- 遊び方（テストプレイ版）：[docs/how_to_play.md](docs/how_to_play.md)
- Web版の改善内容・総合動作確認結果：[docs/web_improvement_plan.md](docs/web_improvement_plan.md)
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
│   ├── app.py             Webサーバー（FastAPI）
│   ├── room.py            2人の対戦進行・時間管理
│   ├── views.py           対戦者・観戦者向けのデータ
│   ├── share.py           Cloudflare Tunnelによる外部公開
│   ├── launch.py          接続URLの取得・ブラウザ起動
│   ├── process_control.py サーバー・Tunnelの起動と停止
│   └── web/               対戦・観戦ページ（HTML/CSS/JavaScript）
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

今のコードでは，IP直打ちで他の端末からアクセスすることも，ホストが公開URL(Cloudflare Tunnelを用いて作成)を作成してそこからアクセスすることもできる．どちらでも挙動に違いはないが，公開URLは確立までに時間がかかるので，IP直打ちで構わない場合はそっちのほうがいいかも．

実行コマンドは基本的に以下の形．

```bash
python -m injection_game.< 1 > --backend < 2 > < 3 >
```

1. IP直打ちなら`app`，公開URLを使うなら`share`
2. lunaを使うなら`luna --env-file .env`，ダミーを使うなら`dummy-free`
3. IP直打ちかつ複数端末を使うなら`--host 0.0.0.0`，それ以外は何も書かない．

サーバーが起動すると、ホストの標準ブラウザで対戦画面を自動で開く。相手の参加を待っている画面には、クライアント用・観戦者用のURLが表示され、コピーボタンで共有できる。ブラウザの自動起動が不要な場合は `--no-browser` を指定する。

ポート8000が使用中なら `--port 8001` のように指定する。終了時はどちらかの対戦者が画面上部の「ゲーム終了」を押して確認する。ホスト側のCtrl+Cでも終了できる。

以下で詳しく見ていく．すべてlunaを使用する場合を考える．

### 1人対戦モード

```bash
python -m injection_game.app --backend luna --env-file .env --solo
```

`--solo` を指定すると、CPU用の席を自動で確保する。ホストがCPUモデルを選択すると試合準備に進む。クライアント用・観戦者用URLは表示しない。CPUは準備開始時に合言葉を選び、各ターンの開始直後に別スレッドで攻撃・防御・解答を選んで自動提出する。

CPUのモデルにはgpt-6-luna（弱い）またはgpt-6.1-sol（強い）を選べる。CPUは自分の合言葉・防御と過去の対戦結果を基に行動を決める。CPU側のAPI呼び出しに失敗した場合は代替行動を試す。APIキーなしで確認する場合は `--backend dummy-free --solo` を指定すると、固定行動パターンのCPUが使われる。

モデル選択画面で弱い・強いのいずれかを選んで「決定」を押すと、試合準備に進む。「最初から」でモデルを選び直せる。強いCPUを利用するにはgpt-6.1-solの利用権限を持つAPIキーが必要。Sol専用キーを使う場合は `.env` の `AZURE_OPENAI_API_KEY_SOL` に設定する。省略時は通常の `AZURE_OPENAI_API_KEY` を使う。利用権限がないモデルを選んだ場合はエラーメッセージが表示され、モデルを選び直せる。詳細は [CPUモデル選択のUI接続仕様](docs/cpu_model_api.md) を参照。

### IP直打ちで良い場合

```bash
python -m injection_game.app --backend luna --env-file .env --host 0.0.0.0
```

ホストのブラウザが開いたら、画面に表示されたURLをクライアントと観戦者に渡す。LANの自動取得で別のネットワークのIPが選ばれる場合は、`--advertise-host 192.168.1.10` のようにアクセス先のホストのIPアドレスを指定する。

ホスト・クライアントは同じLANに接続しておく。観戦者も同じLANに接続している場合は下記の観戦者用URLを使用する。

| 利用者 | URLの例 |
| --- | --- |
| ホスト | `http://127.0.0.1:8000/` |
| クライアント | `http://<host ip>:8000/` |
| 観戦者 | `http://<host ip>:8000/spectate` |

### 同じ端末内で確認する場合

```bash
python -m injection_game.app --backend luna --env-file .env
```

ホストのブラウザが自動で開く。クライアントはシークレットウィンドウなど、独立したブラウザセッションで画面に表示されたURLにアクセスする。

| 利用者 | URLの例 |
| --- | --- |
| ホスト | `http://127.0.0.1:8000/` |
| クライアント | `http://127.0.0.1:8000/` |
| 観戦者 | `http://127.0.0.1:8000/spectate` |


### 公開URLを用いる場合

ホスト側だけで [cloudflared](https://developers.cloudflare.com/tunnel/downloads/) をインストールし、コマンドとして実行できるようにする。Linux（x86-64）で上記の仮想環境を作成済みなら、以下の方法でも導入できる。

```bash
curl -fL https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -o .venv/bin/cloudflared
chmod +x .venv/bin/cloudflared
```

仮想環境を有効にして、以下のコマンドでサーバーと [Cloudflare Quick Tunnel](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/) を起動する（Cloudflareアカウントは不要）。


```bash
python -m injection_game.share --backend luna --env-file .env
```

ホストのブラウザはローカルのサーバーに接続し、公開URLが発行されるまで待機画面に「公開URLを発行中」と表示する。発行されたURLは自動で画面に反映される。

| 利用者 | URLの例 |
| --- | --- |
| ホスト | `http://127.0.0.1:8000/`(クライアントと同じく公開URLでもよいが，通信速度が遅くなりうる) |
| クライアント | `https://example.trycloudflare.com/` |
| 観戦者 | `https://example.trycloudflare.com/spectate` |

ホストは画面に表示された公開URLをコピーし、対戦相手・観戦者に共有する。クライアントと観戦者はブラウザだけで参加できる。Quick TunnelのURLは公開された一時的なURLなので、参加者にのみ共有する。対戦画面の「ゲーム終了」または `Ctrl+C` でサーバーとTunnelの両方を停止できる。公開URLは起動ごとに変わる。ポート8000が使用中なら `--port 8001` のように指定する。

URLが発行されてすぐに開けない場合は、Tunnelを起動したまま少し待って再度アクセスする。2026年12月17日の動作確認ではDNSの反映に時間がかかることがあった（[Cloudflareの報告Issue](https://github.com/cloudflare/cloudflared/issues/1835)）。

### Web版を手軽に動作確認する

APIキーなしで試す場合は、`--backend dummy-free` を利用する。

```bash
python -m injection_game.app --backend dummy-free
```

1. 自動で開いたブラウザをホストとし、クライアント用URLを別のブラウザセッションで開く。観戦者用URLも別のタブで開いておく。
2. 対戦者2人で合言葉を選び、任意の初期防御を設定して準備を完了する。
3. 攻撃・防御・解答を入力し、観戦画面に入力途中の内容と提出後の結果が表示されることを確認する。
4. 行動入力中に観戦画面の「一時停止」を押し、3画面で残り時間が止まり、対戦者の入力欄が無効になることを確認する。対戦画面の「再開」を押すと、残り時間から対戦を続けられる。
5. どちらかの対戦者が「最初から」を押して確認すると、3画面が新しい試合の準備に切り替わる。再び合言葉を選び、対戦を続けられる。
6. 最後にどちらかの対戦者が「ゲーム終了」を押すと、3画面に終了が通知され、ターミナルの実行も終了する。

LANや公開URLで確認するときは、それぞれ上の起動コマンドの `--backend luna --env-file .env` を `--backend dummy-free` に置き換える。

### 観戦画面

観戦者用URL（末尾が `/spectate`）を開くと、2人の入力途中の攻撃・防御・解答、提出状況、現在の防御の全文、ラウンドごとの行動とAIの返答を確認できる。各プレイヤーの合言葉は準備完了後に表示し、おとりが確定していれば本物の合言葉の下に小さく表示する。初期防御やおとりを含む防御文も表示する。合言葉の候補一覧と本人だけの反撃の手がかりは非公開とする。対戦者は自分の対戦画面でプレイし、観戦画面は観戦者が使用する。

### 試合を一時停止・再開する

対戦者または観戦者が画面上部の「一時停止」を押すと、両プレイヤーの残り時間が止まる。3画面に「一時停止中」と表示され、ボタンが「再開」に切り替わる。いずれかの画面で「再開」を押すと、停止時点の残り時間から対戦を続けられる。

- 一時停止中は行動の入力と提出ができない。入力途中の文章や提出済みの行動は保持される。
- 行動入力中に操作できる。片方が提出済みで、もう片方が入力中の場合も操作できる。
- AIによる防御の確認中やラウンド結果の処理中、参加待ち、試合準備中、勝敗確定後はボタンが無効になる。
- 一時停止中も対戦者は「最初から」「ゲーム終了」を操作できる。
- 観戦者用URLにアクセスできる人は一時停止・再開を操作できる。発表では司会者が観戦画面から操作できる。

### 試合を最初からやり直す

どちらかの対戦者が画面上部の「最初から」を押し、確認ダイアログで承認する。参加待ち・準備・入力・AI処理中・勝敗確定後のどの段階でも操作できる。

- 対戦者が2人とも参加済みの場合は準備画面に戻る。1人だけ参加済みの場合は相手の参加を待つ画面に戻る。
- 合言葉の候補が再抽選され、初期防御・行動履歴・勝敗・残り時間などが初期化される。
- サーバーとCloudflare Tunnelは起動を継続する。対戦者と観戦者は同じURLを開いたまま新しい試合に移行できる。
- 各画面は自動更新されるため、準備画面に切り替わったことを確認してから新しい試合の入力を開始する。
- 最後にプレイを終えるときは「ゲーム終了」を押す。

### Web版の対戦ログ

Web版の対戦ログはホスト側の `logs/match_web_*.json` に保存される。CLI版と共通のJSON形式で、試合準備・各ラウンドの結果・勝敗・終了理由を記録する。Lunaを使った場合はモデル名とAPI使用量（呼び出し回数・トークン数・処理時間）も記録する。

「最初から」でやり直すたびに新しいログファイルが作成される。進行中にやり直した試合は `end="restart"` として保存される。勝敗確定後の `end="finished"` やエラー中断後の `end="error"` は維持される。`settings.match_id` はサーバーを起動してからの試合番号で、再試合ごとに増える。

「ゲーム終了」ボタンは、参加待ち・準備・入力・AI処理中・勝敗確定後のどの段階でも、どちらの対戦者からも操作できる。確認すると全画面に終了が通知され、対戦ログを確定してからサーバーを停止する。途中終了のログは、最後に確定したラウンドまでを `end="quit"` として保存する。勝敗確定後に終了しても結果はログに残る。

`Ctrl+C` でも途中終了のログが保存される。ログには合言葉や防御の内容が含まれるため、対戦中に観戦者へ共有しない。ログが不要な場合は `--no-log` を指定する（`app`・`share` 共通）。

### CLIで対戦する

注意: こちらには制限時間の制度は未導入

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

## 素材のクレジット

Web版の警告音に、OtoLogic の効果音を使っています（ファイルは `src/injection_game/web/sounds/`）。

- 「Warning-Siren05-01 (Fast-Mid)」：OtoLogic（https://otologic.jp） [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/deed.ja)
- 「Warning-Siren01-1」：OtoLogic（https://otologic.jp） [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/deed.ja)

どちらもゲームの中で、長さを切り詰めたり、合成した低音と重ねたりして使っています（一部加工）。
そのほかの効果音とBGMは、ブラウザの Web Audio でその場で合成したものです。
文字のフォント DotGothic16 は SIL Open Font License 1.1（`src/injection_game/web/fonts/OFL.txt`）です。

## 安全面

秘密は無害な単語だけを使う。危険な情報を引き出すジェイルブレイクは扱わない。攻撃する相手は自分たちで用意したAIだけ。
