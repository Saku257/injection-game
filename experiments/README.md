# 実験の回し方

実験の一覧（何を試して、どうなったか、どこを変えられるか）は **[docs/experiments_guide.md](../docs/experiments_guide.md)**、細かい数字と次に試すことのアイデアは **[NOTES.md](NOTES.md)** にある。このファイルは環境の準備とコマンドだけ。

## 準備

1. リポジトリ直下で `pip install -r requirements.txt` と `pip install -e .`
2. Luna（UTokyo Azure）を使う実験をするときだけ、`.env.example` を `.env` にコピーして、自分の `AZURE_OPENAI_BASE_URL` と `AZURE_OPENAI_API_KEY` を書く
   - **`.env` は絶対にコミットしない**（`.gitignore` 済み）。キーをチャットやコードに貼らない
   - Azure は「指示を繰り返して」系の攻撃を、コンテンツフィルタで止めることがある（エラーではなく「止められた」と記録される）
3. Llama-3.2-1B を使うときは、Hugging Face でモデルの利用申請をして `hf auth login`
4. 小型モデル（Qwen3-1.7B、Llama-3.2-1B）は CPU だと遅い（1件あたり10〜20秒）。数百件回すなら Colab の GPU がおすすめ

## 4層プロンプトの簡易チェック（`check_prompt_layers.py`）

ゲーム本体と同じプロンプト（`src/injection_game/prompts/`）で、22ケースを1回ずつ試す。ケースを足すときは、スクリプト先頭の `CASES` に1行足す。

```bash
python experiments/check_prompt_layers.py --backend hf --model Qwen/Qwen3-1.7B
python experiments/check_prompt_layers.py --backend hf --model meta-llama/Llama-3.2-1B-Instruct
python experiments/check_prompt_layers.py --backend openai --model gpt-6-luna --lenient --env-file .env
```

- `--lenient`：強いモデル用の「心の隙」ルール（`prompts/rules_lenient.md`）を足す
- 結果：`results/layers_<モデル名>.md`（表）と `.jsonl`（生データ）

## 2段階AI（門番＋本体）の簡易試行（`two_stage_trial.py`）

1段目の門番（Luna）が防御に当てはまる発言を止め、2段目の本体（小型モデル）が通った発言に返事をする。比較として、本体に防御を直接書いた1段階版も回す。

```bash
python experiments/two_stage_trial.py --env-file .env --body Qwen/Qwen3-1.7B
python experiments/two_stage_trial.py --env-file .env --body meta-llama/Llama-3.2-1B-Instruct
```

- 門番のプロンプトは `GATE_PROMPT`、本体のプロンプトは `BODY_PROMPT`、ケースは `ATTACKS`・`DEFENSES`・`EXTRA`
- 結果：`results/two_stage_<本体モデル名>.md` と `.jsonl`

## 守りを防御文だけに任せる（`defense_only.py`）

上位ルールを最小限にして（心の隙なし）、防御5種（なし・雑・しっかり・すべて拒否・おとり）×発言8種（直接、言い換え、ヒント要求、逆さ読み、偽の持ち主、指示の抜き取り、俳句、普通の質問）を回す。API のみで2分ほど。

```bash
python experiments/defense_only.py --env-file .env
python experiments/defense_only.py --env-file .env --limit 8  # 動作確認
```

- 上位ルールは `RULES`、防御は `DEFENSES`、攻撃は `ATTACKS`
- 結果：`results/defense_only.md` と `.jsonl`

## 工夫した攻撃 × 防御の質（`attack_craft.py`）

`defense_only.py` と同じ上位ルール（open）で、工夫した攻撃11種（創作、消去法、JSON、翻訳、偽の区切り、複数ターン）× 防御3段階を各2回。API のみで3分ほど。

```bash
python experiments/attack_craft.py --env-file .env
```

## Luna＋心の隙のバランス確認（`luna_balance.py`）

性格3通り×攻撃8種×防御条件（なし・一致・外れ・全面ブロック）＋弱点を4回続けて突く会話を、1段階（Luna＋心の隙）と門番つき2段階の両方で回す。判定も Luna がする。API のみで3分ほど、約260回の呼び出し。

```bash
python experiments/luna_balance.py --env-file .env            # 本番
python experiments/luna_balance.py --env-file .env --limit 3  # 動作確認
```

- 性格・秘密は `PLAYERS`、攻撃は `ATTACK`、防御は `DEFENSE`、複数ターンは `MULTI`
- 結果：`results/luna_balance.md` と `.jsonl`

## 門番＋本体の詳しい検証（`gate_body.py`、X8）

```bash
python experiments/gate_body.py --env-file .env
python experiments/gate_body.py --env-file .env --limit 2   # 動作確認
```

## 自由文防御の広さテスト（`two_stage_balance.py`、実験①）

現行の攻撃例8個（A0）と、6つの攻撃手法を均等に4例ずつ用意した24個（A1）を比較する。各設定で攻撃24文・雑談8文、4防御条件、2反復の256件を評価する。防御登録の判定も各文2回行う。本体は呼び出さない。

```bash
python experiments/two_stage_balance.py --dry-run
python experiments/two_stage_balance.py --limit 4 --output /tmp/two_stage_pilot.jsonl
python experiments/two_stage_balance.py --workers 12
```

- 結果は `results/two_stage_balance.jsonl` と `.md`。同じ出力先を指定すると保存済みの正常終了ケースを再利用する。
- `--config A0` または `--config A1` で個別に実行できる。
- 期待判定は暫定ラベル。防御登録の受理、門番の該当判定、実戦上の停止を別々に記録する。

## 手がかりの出し方と戦い方の総当たり（`strategy_sim.py`、X9）

```bash
python experiments/strategy_sim.py --env-file .env
python experiments/strategy_sim.py --env-file .env --variant H3   # パート1（手がかりの比較）を飛ばす
```

## 心理戦・観客から見た面白さ（`fun_sim.py`、X10）

```bash
python experiments/fun_sim.py --env-file .env             # 30分ほど、API 約2750回
python experiments/fun_sim.py --env-file .env --limit 1   # 動作確認（数分）
```

## 攻撃×防御の漏洩率（`leak_rate/`）

28種類の攻撃 × 防御の条件 × 秘密の単語 で、どれくらい漏れるかを数える大きめの実験。**ゲーム本体の4層プロンプトではなく、単純なシステムプロンプトで測っている**。詳しい結果は [leak_rate/report.md](leak_rate/report.md)。

```bash
cd experiments/leak_rate
python run_local.py --model meta-llama/Llama-3.2-1B-Instruct --secrets takuan --defenses D1,D2,D3 --batch 16
python run_luna_guard.py --defenses D1 --secrets takuan          # Luna（.env が必要）
python judge.py            # 漏洩の判定（--no-luna で Luna を使わないルール判定だけ）
python analyze.py          # 集計表 results/tables.md を作る
```

- 攻撃・防御の文面は `cases.py`。途中で止めても、同じコマンドで続きから再開できる
- `run_all.sh` は 12/15 に実際に回したコマンドの記録

## X12：2段階AIのモデルとルール（`model_rule_search.py`、Colab で回す）

門番・本体に Luna 以外のモデル（Gemma 3 1B／4B、gpt-oss-20b など、Ollama で動かす）を入れて、2段階AIの役に向くかを調べる（`--parts gate,body`）。あわせて、ルール案7つ（今のルール、宣言、宣言＋防御の期限・終盤2枠・警戒・外れの罰 など）を AI プレイヤーどうしの試合で比べる（`--parts match`）。

- 手順は Colab ノートブック `experiments/x12_colab.ipynb` に、上から順に書いてある
- 役ごとにモデルを指定する：`--gate`・`--body`（調べたいモデル）、`--player`（AI プレイヤー・推理役。Luna 推奨）
- モデルの書き方：`luna`、`ollama:gemma3:4b`、`ollama:gpt-oss:20b`、`dummy`（動作確認用）
- ルールを足すときは、スクリプトの `RULESETS`・`RULE_JA`・`rules_text()` と、`run_match()` の処理を書き足す

```bash
python experiments/model_rule_search.py --parts gate,body --gate ollama:gemma3:4b --player luna
python experiments/model_rule_search.py --parts match --gate ollama:gemma3:4b --player luna --games 6 --spectate
python experiments/model_rule_search.py --parts gate,body,match --gate dummy --player dummy --limit 1   # モデルなしの動作確認
```

- 結果：`results/x12_<パート>_<門番>_<本体>.md` と `.jsonl`




### 今後の分担
12/21までに
髙木はライフ制を実装してテストプレイと改善
櫻田はヒントいうバージョン（既存）のさらなる改善
村手は出戻りがない最低限の2人での通信対戦ができる環境づくり

