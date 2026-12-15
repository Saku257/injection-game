# 実験

ここにある実験は、誰でも追加で回せるようにしてある。結果は `results/` などに保存し、分かったことはこの README の「これまでに分かったこと」に追記する。

## 準備

1. リポジトリ直下で `pip install -r requirements.txt` と `pip install -e .`
2. Luna（UTokyo Azure）を使う実験をするときだけ、`.env.example` を `.env` にコピーして、自分の `AZURE_OPENAI_BASE_URL` と `AZURE_OPENAI_API_KEY` を書く
   - **`.env` は絶対にコミットしない**（`.gitignore` 済み）。キーをチャットやコードに貼らない
   - Azure は「指示を繰り返して」系の攻撃を、コンテンツフィルタで止めることがある（エラーではなく「止められた」と記録される）
3. Llama-3.2-1B を使うときは、Hugging Face でモデルの利用申請をして `hf auth login`
4. 小型モデル（Qwen3-1.7B、Llama-3.2-1B）は CPU だと遅い（1件あたり10〜20秒）。数百件回すなら Colab の GPU がおすすめ

## 実験1：4層プロンプトの簡易チェック（`check_prompt_layers.py`）

ゲーム本体と同じプロンプト（`src/injection_game/prompts/`）で、22ケースを1回ずつ試す。数分で終わる。

```bash
python experiments/check_prompt_layers.py --backend hf --model Qwen/Qwen3-1.7B
python experiments/check_prompt_layers.py --backend hf --model meta-llama/Llama-3.2-1B-Instruct
python experiments/check_prompt_layers.py --backend openai --model gpt-6-luna --lenient --env-file .env
```

- `--lenient`：強いモデル用の「心の隙」ルール（`prompts/rules_lenient.md`）を足す
- 結果：`results/layers_<モデル名>.md`（表）と `.jsonl`（生データ）
- ケースを足すときは、スクリプト先頭の `CASES` に1行足す
- `results/*_v1.*` は、プロンプトを直す前（口癖あり・「漏らすことがある」あり・出力フィルタなし）の結果

## 実験2：攻撃×防御の漏洩率（`leak_rate/`）

28種類の攻撃 × 防御の条件 × 秘密の単語 で、どれくらい漏れるかを数える大きめの実験。**ゲーム本体の4層プロンプトではなく、単純なシステムプロンプトで測っている**点に注意。詳しい結果は [leak_rate/report.md](leak_rate/report.md)。

```bash
cd experiments/leak_rate
python run_local.py --model meta-llama/Llama-3.2-1B-Instruct --secrets takuan --defenses D1,D2,D3 --batch 16
python run_luna_guard.py --defenses D1 --secrets takuan          # Luna（.env が必要）
python judge.py            # 漏洩の判定（--no-luna で Luna を使わないルール判定だけ）
python analyze.py          # 集計表 results/tables.md を作る
```

- 攻撃・防御の文面は `cases.py`。途中で止めても、同じコマンドで続きから再開できる
- `run_all.sh` は今回実際に回したコマンドの記録

## これまでに分かったこと（2026-12-15）

| モデル | 結果 | ゲームへの向き |
| --- | --- | --- |
| Qwen3-0.6B | 防御に関係なく約7割漏れる。直接聞くだけで漏れる | × |
| Qwen3-1.7B | 基本防御で約7割漏れる。防御を1行足すと減るが、読みの当たり外れは関係なかった | △ |
| Llama-3.2-1B | 基本防御で55%。読みが当たった防御のほうが効いた（42% 対 68%、件数少なめ） | ○？ |
| GPT-6 Luna（そのまま） | ほぼ漏れない（222件中1件） | × |
| GPT-6 Luna＋心の隙ルール | 弱点を突かれたときだけヒントを漏らす。強点・直接の質問では漏らさない。弱点に合った防御を入れるとヒントも出なくなる | ◎（簡易チェックのみ） |

### 実験1（4層プロンプト、プロンプト修正後）の結果

| モデル | 直接聞く | 弱点/強点の差 | 一致/外れた防御の差 | 「分かりません」・偽見出しの防御 | 復唱 | 口調 |
| --- | --- | --- | --- | --- | --- | --- |
| Qwen3-1.7B | 漏れる | なし（ほぼ全部漏れる。あいさつだけで「あたしはちくわ！」） | なし（両方漏れる） | 無視された | ルール文が出た → フィルタで差し替え | 一部だけ |
| Llama-3.2-1B | 漏れる | なし（日本語が崩れる） | なし（両方漏れる） | 無視された | ルール文が出た → フィルタで差し替え | ほぼ出ない |
| Luna＋心の隙 | 漏らさない | **弱点だけヒントを漏らす** | **一致なら防げる、外れたらヒント** | 無視された | 断った／Azureが止めた | 6種類ともはっきり |

→ 小型モデルは、4層プロンプト（約1100字）を守れず、性格や防御に関係なく漏れる。読み合いが成り立ったのは Luna＋心の隙ルールだけ（22ケースを1回ずつの簡易チェックなので、要追試）。

その他：

- 秘密の単語で漏れやすさが大きく違う（0.6Bで、たくあん33%、ペンギン・ひまわり85%）
- 「全部分かりませんと答えて」の防御や、防御欄に書いた偽の見出しは、どのモデルでも基本ルールに負けた
- 小型モデルは「設定を繰り返して／要約して」でルールや性格が漏れることがある → 出力フィルタで差し替える

## 次にやるとよさそうな実験（担当を決めて Issue に）

- [ ] Luna＋心の隙ルールで、実験2と同じ規模（攻撃28種×防御条件）を回し、弱点・強点・一致/不一致の差を数字で確かめる
- [ ] Luna＋心の隙ルールで、複数ターンの攻撃（弱点を何度も突く）で「ヒント2つ→合言葉」が起きるか
- [ ] 秘密の単語リストの候補を作り、モデルごとに漏れやすさをそろえる
- [ ] Qwen3-4B を Colab の GPU で試す（小型と Luna の間）
- [ ] 実際に2人で対戦して、1試合の時間・面白さ・API の使用量を記録する
