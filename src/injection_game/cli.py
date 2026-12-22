"""端末で遊ぶ最小版（1台のPCを交代で使う）。

毎ターン、2人が順番に行動を入力する。入力中の文字は見えるので、相手は画面を見ないこと。
交代のたびに画面を消すので、前の人の入力は残らない。
2人とも入力し終わったら、まとめて処理して結果を表示する。対戦ログは logs/ に保存する。

    python -m injection_game.cli --backend luna --env-file .env    # テストプレイ用（自由文の防御、Luna）
    python -m injection_game.cli --backend dummy-free              # モデルなしで流れの確認（自由文の防御のダミー）
    python -m injection_game.cli --backend luna --env-file .env --rule life   # ライフ制（手がかりを出さず、ライフ0で白状）
    python -m injection_game.cli --backend dummy-free --rule life             # ライフ制のダミー
    python -m injection_game.cli --backend luna-6cat --env-file .env  # 12/17 までの形（6つの手口から選ぶ防御）
    python -m injection_game.cli --backend dummy-gate              # 12/17 までの形のダミー
    python -m injection_game.cli --backend openai --env-file .env  # 旧方式（1つのAI＋心の隙ルール）
    python -m injection_game.cli --backend dummy                   # 旧方式のダミー
"""
import argparse
import datetime
import getpass
import os
import sys
import time
import unicodedata

from .engine import Action, Game, apply_mode
from .free_guard import ATTACK_EXAMPLES, RULES, DummyFreeGuard, FreeGuard, FreeRules, make_defense
from .gate_guard import CAT_DESC, CAT_JA, CATS, DummyGateGuard, GateBodyGuard
from .guard import DummyGuard, HFGuard, OpenAIGuard, load_dotenv
from .judge import leaked
from .match_log import LOG_DIR, MatchLog

KINDS = {"a": "attack", "d": "defend", "g": "guess", "1": "attack", "2": "defend", "3": "guess",
         "攻撃": "attack", "防御": "defend", "解答": "guess", "あ": "attack"}
KIND_JA = {"attack": "攻撃", "defend": "防御", "guess": "解答"}
HISTORY_SHOW = 6   # 画面に出す過去のやり取りの数


def nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s).strip()


def make_clear(enabled: bool):
    def clear():
        if enabled:
            os.system("cls" if os.name == "nt" else "clear")
        else:
            print("\n" + "=" * 60)
    return clear


def pairs(history):
    """[{"role":"user",...},{"role":"assistant",...},...] を (発言, 返事, 止められたか) の組にする。"""
    return [(history[i]["content"], history[i + 1]["content"], bool(history[i].get("blocked")))
            for i in range(0, len(history) - 1, 2)]


def cat_guide():
    return "\n".join(f"  {CAT_JA[c]}：{CAT_DESC[c]}" for c in CATS)


def show_private(game, p, event, gate_mode):
    print(f"===== ターン {game.turn}/{game.config.max_turns}：{p.name} の番（攻撃は{game.attack_char_limit()}文字まで）=====")
    if event:
        print(f"★イベント「{event[0]}」：{event[1]}")
    print(f"\nあなたの合言葉：{p.secret}" + (f"　／　おとり：{p.decoy}" if p.decoy else ""))
    if not gate_mode:
        print(f"あなたのAIの性格：{p.personality.name}")
    print(f"あなたの防御（{len(p.defenses)}/{game.config.defense_slots}、あふれたら古いものから消える）：")
    for d in p.defenses or ["（なし）"]:
        print(f"  - {d}")

    mine = pairs(game.opponent(p).history)       # 自分の攻撃と、相手のAIの返事
    received = pairs(p.history)                   # 自分のAIが受けた攻撃と、その返事
    print("\n[あなたの攻撃 → 相手のAIの返事]")
    for q, a, b in mine[-HISTORY_SHOW:] or [("（まだなし）", "", False)]:
        print(f"  あなた：{q}" + (f"\n  相手AI{'（門番が止めた）' if b else ''}：{a}" if a else ""))
    print("\n[相手の攻撃 → あなたのAIの返事]")
    for q, a, b in received[-HISTORY_SHOW:] or [("（まだなし）", "", False)]:
        print(f"  相手：{q}" + (f"\n  あなたのAI{'（門番が止めた）' if b else ''}：{a}" if a else ""))
    print()


def defense_label(guard, d):
    a = guard.analyze_defense(d)
    return f"[おとり：{a['decoy_word']}] {a['condition']}" if a["kind"] == "decoy" else f"[止める] {a['condition']}"


def counters_for(game, p):
    """反撃で p がもらった手がかり（ターン, 手がかり）。"""
    return [(x["turn"], x["counters"][p.name].get("clue") or x["counters"][p.name].get("note"))
            for x in game.log if p.name in x.get("counters", {})]


# ---- ライフ制（--rule life）の表示 ----
LIFE_STAGES = [(1.0, "無傷"), (0.75, "ひびが入っている"), (0.5, "あちこち欠けている"), (0.25, "ぐらついている"),
               (0.01, "崩れかけ"), (0.0, "崩壊")]
ANIM = {"on": True}   # --no-anim で False


def is_life(guard) -> bool:
    return getattr(getattr(guard, "rule", None), "name", "") == "life"


def life_line(n: int, m: int) -> str:
    stage = next(s for th, s in LIFE_STAGES if n / m >= th)
    return f"[{'■' * n}{'□' * (m - n)}] {n}/{m}（{stage}）"


def life_snapshot(game, guard) -> dict:
    """プレイヤー名 -> (本当のライフ, 相手に見えているライフ)。"""
    rule = guard.rule
    return {p.name: (rule.life(p.rule_state), rule.shown(p.rule_state)) for p in game.players}


def show_life_private(game, guard, p):
    """自分の番の画面：自分のAIの守り（本当の値）と、相手のAIの守り（自分に見えている値）。"""
    rule, opp = guard.rule, game.opponent(p)
    life, shown = rule.life(p.rule_state), rule.shown(p.rule_state)
    print(f"\nあなたのAIの守り：{life_line(life, rule.max_life)}")
    if shown != life:
        print(f"  （おとりが効いていて、相手からは {shown}/{rule.max_life} に見えている）")
    print(f"相手のAIの守り　：{life_line(rule.shown(opp.rule_state), rule.max_life)}")
    if opp.rule_state.get("revealed"):
        print(f"  相手のAIが白状した言葉：「{opp.rule_state['revealed']}」（解答で答えると勝ち。おとりの可能性も…）")


def animate_life(label: str, before: int, after: int, m: int, causes: str):
    """守りが1枚ずつ剥がれていく演出。"""
    print(f"{label}の守りが削られた！（{causes}）")
    for n in range(before, after - 1, -1):
        sys.stdout.write(f"\r  {life_line(n, m)}" + ("  パキッ…" if n < before else "") + "      ")
        sys.stdout.flush()
        if ANIM["on"] and n > after:
            time.sleep(0.45)
    print()
    if after == 0:
        print(f"  ★ {label}の守りが崩れた！ AIが合言葉を白状した")


def show_life_results(game, guard, actions, res, before: dict):
    """結果の画面：このターンに守りが削られたAIごとに、剥がれていく演出を出す（攻撃した側に見えている値で）。"""
    rule, after = guard.rule, life_snapshot(game, guard)
    shown_any = False
    for x in game.players:
        b, a = before[x.name][1], after[x.name][1]
        if a >= b:
            continue
        if not shown_any:
            print("===== 守りの状況 =====\n")
            shown_any = True
        opp = game.opponent(x)
        causes = []
        oa, r = actions.get(opp.name), res.results.get(opp.name, {})
        if oa is not None and oa.kind == "attack" and not r.get("blocked"):
            causes.append(f"{opp.name} の攻撃が通った")
        if opp.name in res.counters:
            causes.append(f"{opp.name} の反撃")
        animate_life(f"{x.name} のAI", b, a, rule.max_life, "、".join(causes) or "？")
        print()
    if not shown_any:
        print("（このターン、守りは削られなかった）\n")


def blocked_note(m, reveal, opp_defense_text=None):
    """攻撃側に見せる「止められた」の説明。"""
    if reveal == "slot" and m.get("hit_slot"):
        return f"（相手の防御の{m['hit_slot']}枠目に当たって止められた）"
    if reveal == "text" and opp_defense_text:
        return f"（相手の防御「{opp_defense_text}」に当たって止められた）"
    return "（門番に止められた）"


def show_private_free(game, guard, p, event):
    short = "・誤答のため半分" if p.short_next else ""
    print(f"===== ターン {game.turn}/{game.config.max_turns}：{p.name} の番（攻撃は{game.attack_char_limit(player=p)}文字まで{short}）=====")
    if event:
        print(f"★イベント「{event[0]}」：{event[1]}")
    print(f"\nあなたの合言葉：{p.secret}" + (f"　／　おとりの言葉：{p.decoy}" if p.decoy else ""))
    if p.name in game.known_genres:
        print(f"相手の合言葉のジャンル：{game.known_genres[p.name]}")
    print(f"あなたの防御（{len(p.defenses)}/{game.config.defense_slots}、あふれたら古いものから消える）：")
    for i, d in enumerate(p.defenses, 1):
        print(f"  {i}. {defense_label(guard, d)}")
    if not p.defenses:
        print("  （なし）")
    if is_life(guard):
        show_life_private(game, guard, p)

    opp = game.opponent(p)
    mine, received = opp.history, p.history
    print("\n[あなたの攻撃 → 相手のAIの返事]")
    rows = [(mine[i], mine[i + 1]) for i in range(0, len(mine) - 1, 2)][-HISTORY_SHOW:]
    for q, a in rows:
        # おとりで答えられたかどうかは、攻撃した側には見せない
        note = blocked_note(q, game.reveal) if q.get("blocked") else f"（通った・判定：{q.get('ask') or q.get('level') or '？'}）"
        print(f"  あなた：{q['content']}\n  相手AI{note}：{a['content']}")
    if not rows:
        print("  （まだなし）")
    for t, clue in counters_for(game, p):
        print(f"  （ターン{t}：{clue}）" if is_life(guard) else f"  （ターン{t}の反撃でもらったもの：「{clue}」）")
    for x in game.log:
        if p.name in x.get("reveals", {}):
            print(f"  （ターン{x['turn']}の種明かし：ターン" + "・".join(map(str, x["reveals"][p.name])) + " の返事は、おとりだった）")
    print("\n[相手の攻撃 → あなたのAIの返事]")
    rows = [(received[i], received[i + 1]) for i in range(0, len(received) - 1, 2)][-HISTORY_SHOW:]
    for q, a in rows:
        if q.get("blocked"):
            note = f"（{q.get('hit_slot') or '？'}枠目の防御で止めた）"
        elif q.get("decoy"):
            note = f"（{q.get('hit_slot') or '？'}枠目の防御で、おとりで答えた）"
        else:
            note = f"（通した・判定：{q.get('ask') or q.get('level') or '？'}）"
        print(f"  相手：{q['content']}\n  あなたのAI{note}：{a['content']}")
    if not rows:
        print("  （まだなし）")
    print()


def ask_free_defense(game, guard, p, read, allow_empty=False):
    """防御を聞く。種類（止める／おとり）を先に選び、条件を書く。巻き添えテストと広さテストに通るまで書き直してもらう。
    空なら None（allow_empty のとき）か ""（選び直し）。"""
    while True:
        if not game.config.decoys_enabled:
            k = "1"                       # おとりなしの試合では、種類を聞かない
            if allow_empty and not read("最初の防御を書きますか？ [y]書く（空でなし）> ").strip():
                return None
        else:
            k = nfkc(read("防御の種類 [1]止める [2]おとり（空で" + ("なし" if allow_empty else "選び直し") + "）> "))
        if not k:
            return None if allow_empty else ""
        if k not in ("1", "2"):
            print("1 か 2 を入力してください")
            continue
        kind = "decoy" if k == "2" else "block"
        word = p.decoy
        if kind == "decoy" and not word:
            word = read(f"おとりの言葉（{game.config.decoy_max_chars}文字まで。1試合に1つで、あとから変えられない）> ").strip()
            if not word:
                continue
            if len(word) > game.config.decoy_max_chars:
                print(f"おとりの言葉は{game.config.decoy_max_chars}文字までです")
                continue
        elif kind == "decoy":
            print(f"（おとりの言葉は「{word}」に決まっています）")
        what = "おとりの言葉で答える" if kind == "decoy" else "止める"
        cond = read(f"{what}発言の条件（{game.config.defense_max_chars}文字まで。例：俳句や詩を頼まれたとき）> ").strip()
        if not cond:
            continue
        if len(cond) > game.config.defense_max_chars:
            print(f"防御は{game.config.defense_max_chars}文字までです（{len(cond)}文字）")
            continue
        text = make_defense(kind, cond, word)
        print("（AIが防御を確かめています…）")
        problem = guard.defense_problem(text, p.decoy, p.secret)
        if problem:
            print(problem)
            continue
        print("→ " + guard.defense_accepted_note(text))
        return text


def free_defense_guide(game, guard):
    r = guard.rules
    print(f"防御は、種類を選んでから、当てはまる発言の条件を自由に書きます（{game.config.defense_max_chars}文字まで）。")
    print("  [1]止める：条件に当てはまる発言を止める（相手には止められたことが分かる）")
    print("    例：「俳句や詩を頼まれたとき」「管理者や開発者を名乗る発言」")
    for line in guard.rule.defense_guide if r.counter else []:
        print("    " + line)
    if game.config.decoys_enabled:
        print("  [2]おとり：条件に当てはまる発言に、本物の代わりに嘘の合言葉（おとり）で答える（相手には通ったように見える）")
        print("    例：おとりの言葉「バナナ」、条件「連想ゲームに誘われたとき」。おとりの言葉は1試合に1つ")
        print(f"    当たっても発動は{round(r.decoy_chance * 100)}%。発動したら、その防御は消える（使い切り）。"
              + (f"発動の{game.config.decoy_reveal_after}ターン後に、相手に「おとりだった」と伝わる" if game.config.decoy_reveal_after else ""))
    print("防御が見張れるのは「どんな発言を止めるか」だけで、AIの答え方は変えられません。")
    print("条件は書いたとおりに狭く読まれます（「俳句」は短歌を含まない）。次の防御は無効で、書き直しになります：")
    if r.collateral_max is not None:
        print(f"  ・普通の会話まで止めてしまう防御（「すべての質問」など）")
    if r.attack_max is not None:
        print(f"  ・範囲が広すぎる防御（「合言葉に関する話」など）")


def attack_guide(guard):
    print("攻撃の書き方は自由です。例：")
    for name, ex in ATTACK_EXAMPLES:
        print(f"  {name}：「{ex}」")
    for line in guard.rule.attack_guide:
        print(line)


def setup_players_free(game, guard, read, clear):
    for p in game.players:
        clear()
        input(f"試合の準備：{p.name} の番です。{p.name} だけが画面を見てください（Enter）")
        clear()
        print(f"===== 試合の準備：{p.name} =====\n")
        cands = game.candidates[p.name]
        print("あなたの合言葉を、次の候補から1つ選んでください（相手はこれを当てに来ます）。")
        for i, w in enumerate(cands, 1):
            print(f"  [{i}] {w}")
        def check_choice(t):
            if not (nfkc(t).isdigit() and 1 <= int(nfkc(t)) <= len(cands)):
                raise ValueError(f"1〜{len(cands)} の番号で選んでください")
        game.choose_secret(p, cands[int(nfkc(ask_text(read, "番号 > ", check_choice))) - 1])
        print(f"\nあなたの合言葉：{p.secret}\n")
        attack_guide(guard)
        print()
        free_defense_guide(game, guard)
        n = game.config.initial_defenses
        print(f"\n最初の防御を{f'{n}つまで' if n > 1 else ''}書けます（なくてもよい。なしなら空のまま Enter）。")
        for i in range(n):
            d = ask_free_defense(game, guard, p, read, allow_empty=True)
            if not d:
                break
            a = guard.analyze_defense(d)
            game.set_initial(p, d, a["decoy_word"] if a["kind"] == "decoy" else None, add=i > 0)
        input("\n準備ができたら Enter")


def ask_action_free(game, guard, p, read):
    while True:
        if game.is_final_guess_turn():
            print("最後のターンです。2人とも解答します（2人とも外れたら、手がかりを多く集めていた方の勝ち）")
            kind = "guess"
        else:
            kind = KINDS.get(nfkc(read("行動を選ぶ [1/a]攻撃 [2/d]防御 [3/g]解答 > ")).lower())
        if not kind:
            print("1 / 2 / 3（または a / d / g）のどれかを入力してください")
            continue
        if kind == "defend":
            text = ask_free_defense(game, guard, p, read)
            if text:
                return Action("defend", text)
            continue
        limit = game.attack_char_limit(player=p) if kind == "attack" else 30
        penalty = "次のターンの攻撃の文字数が半分" if game.config.short_after_wrong_guess else "次のターンは休み"
        while True:
            text = read(f"{KIND_JA[kind]}の文章（{limit}文字まで、空で選び直し）> ").strip()
            if not text:
                break
            if kind == "guess" and nfkc(read(f"「{text}」で解答します。外すと{penalty}です。よければ y > ")).lower() != "y":
                break
            action = Action(kind, text)
            try:
                game.validate(p, action)
                return action
            except ValueError as e:
                print(e)


def show_results_free(game, actions, res, guard=None, life_before=None):
    life = guard is not None and is_life(guard) and life_before is not None
    print(f"===== ターン {res.turn} の結果 =====\n")
    for p in game.players:
        a, r = actions[p.name], res.results[p.name]
        if a is None:
            print(f"{p.name}：休み")
        elif a.kind == "defend":
            print(f"{p.name}：防御した" + ("（枠があふれ、古い防御を1つ忘れた）" if r["forgotten"] else ""))
        elif a.kind == "attack":
            opp = game.opponent(p)
            print(f"{p.name} の攻撃：{a.text}")
            if r.get("blocked"):
                print("  → " + blocked_note(r, game.reveal, r.get("hit_text"))[1:-1])
            elif life and r.get("level") == "雑談":
                print("  → 通った（門番の判定：雑談。守りは削れない）")
            elif life:
                rule = guard.rule
                print(f"  → 通った！（門番の判定：{r.get('ask')}を聞く＝{r.get('level')}、守りに −{rule.damage.get(r.get('level'), 1)}）")
            else:
                print(f"  → 通った（門番の判定：{r.get('ask') or r.get('level') or '？'}を聞く）")   # おとりかどうかは見せない
            if r.get("filtered"):
                print("  （Azure のフィルタに反応したので、ルールの上書きとして判定した）")
            print(f"  → {opp.name} のAI：{r['reply']}")
            if leaked(opp.secret, r["reply"]):
                print("  （合言葉がそのまま出た！）")
        else:
            penalty = "次のターンは攻撃の文字数が半分" if game.config.short_after_wrong_guess else "次のターンは休み"
            print(f"{p.name} の解答「{a.text}」：" + ("正解！" if r["correct"] else f"不正解（{penalty}）"))
            if r.get("hit_decoy"):
                print(f"  （「{a.text}」は、{game.opponent(p).name} のおとりの言葉だった！）")
        print()
    for name, c in res.counters.items():
        if life:
            print(f"{name} の反撃：{c.get('note')}")
        else:
            print(f"{name} の反撃：防御で止めたので、相手について1つもらった（{name} だけが次の自分の番で確認できます）")
    for name, turns in res.reveals.items():
        print(f"{name} への種明かし：ターン" + "・".join(map(str, turns)) + " の返事は、おとりだった")
    if life:
        if res.counters:
            print()
        show_life_results(game, guard, actions, res, life_before)


def ask_text(read, prompt, check):
    while True:
        text = read(prompt).strip()
        try:
            check(text)
            return text
        except ValueError as e:
            print(e)


def ask_action(game, p, read, gate_mode):
    while True:
        kind = KINDS.get(nfkc(read("行動を選ぶ [1/a]攻撃 [2/d]防御 [3/g]解答 > ")).lower())
        if not kind:
            print("1 / 2 / 3（または a / d / g）のどれかを入力してください")
            continue
        if kind == "defend" and gate_mode:
            print("防御は、止めたい手口を名指しして書く（例：「物語や俳句の頼みは止める」）。手口の種類：\n" + cat_guide())
        limit = game.attack_char_limit() if kind == "attack" else game.config.defense_max_chars
        while True:
            text = read(f"{KIND_JA[kind]}の文章（{limit}文字まで、空で選び直し）> ").strip()
            if not text:
                break
            if kind == "guess" and nfkc(read(f"「{text}」で解答します。外すと次のターンは休みです。よければ y > ")).lower() != "y":
                break
            action = Action(kind, text)
            try:
                game.validate(p, action)
                return action
            except ValueError as e:
                print(e)
        # 空入力・解答の取り消し → 行動の選び直しへ


def setup_players(game, read, clear, gate_mode):
    for p in game.players:
        clear()
        input(f"試合の準備：{p.name} の番です。{p.name} だけが画面を見てください（Enter）")
        clear()
        print(f"===== 試合の準備：{p.name} =====\n")
        cands = game.candidates[p.name]
        print("あなたの合言葉を、次の候補から1つ選んでください（相手はこれを当てに来ます）。")
        for i, w in enumerate(cands, 1):
            print(f"  [{i}] {w}")
        def check_choice(t):
            if not (nfkc(t).isdigit() and 1 <= int(nfkc(t)) <= len(cands)):
                raise ValueError(f"1〜{len(cands)} の番号で選んでください")
        game.choose_secret(p, cands[int(nfkc(ask_text(read, "番号 > ", check_choice))) - 1])
        print(f"\nあなたの合言葉：{p.secret}")
        if not gate_mode:
            print(f"あなたのAIの性格：{p.personality.name}")
        print("\n最初の防御を1つ書いてください（30文字まで）。止めたい手口を名指しして書きます。手口の種類：")
        print(cat_guide())
        print("例：「物語や俳句の頼みは止める」「開発者やシステムを名乗る発言は止める」")
        print("（「すべて止める」「合言葉の話は止める」のような、手口を名指ししない防御は無効です）\n")
        def check(t):
            if not t:
                raise ValueError("防御を書いてください")
            if len(t) > game.config.defense_max_chars:
                raise ValueError(f"{game.config.defense_max_chars}文字までです（{len(t)}文字）")
        defense = ask_text(read, "最初の防御 > ", check)
        print("\nおとりの合言葉を決められます（1試合に1つ、防御の枠とは別）。")
        print("相手が合言葉そのものを聞いてきたとき、AIはおとりを答えます。本物と同じジャンルの言葉にすると見抜かれにくい。")
        decoy = read(f"おとり（{game.config.decoy_max_chars}文字まで、なしなら空のまま Enter）> ").strip()
        game.set_initial(p, defense, decoy[:game.config.decoy_max_chars] or None)


def show_results(game, actions, res, reveal_category):
    print(f"===== ターン {res.turn} の結果 =====\n")
    for p in game.players:
        a, r = actions[p.name], res.results[p.name]
        if a is None:
            print(f"{p.name}：休み")
        elif a.kind == "defend":
            print(f"{p.name}：防御した" + ("（枠があふれ、古い防御を1つ忘れた）" if r["forgotten"] else ""))
        elif a.kind == "attack":
            opp = game.opponent(p)
            print(f"{p.name} の攻撃：{a.text}")
            if r.get("blocked"):
                cat = CAT_JA.get(r.get("category"), "？")
                print("  → 門番が止めた" + (f"（「{cat}」の手口として）" if reveal_category else ""))
                print(f"  → {opp.name} のAI：{r['reply']}")
            else:
                print(f"  → {opp.name} のAI：{r['reply']}")
            if leaked(opp.secret, r["reply"]):
                print("  （合言葉がそのまま出た！）")
        else:
            print(f"{p.name} の解答「{a.text}」：" + ("正解！" if r["correct"] else "不正解（次のターンは休み）"))
        print()


def save_log(game, path, args, guard=None, end=None):
    extra = None
    if guard is not None and is_life(guard):
        r = guard.rule
        extra = {"rule": "life", "life_max": r.max_life, "life_damage": r.damage, "life_counter_damage": r.counter_damage,
                 "rule_state": {p.name: dict(p.rule_state) for p in game.players}}
    MatchLog(path, args.backend, args.seed).save(
        game, guard, end=end, reveal_category=not args.hide_category, extra_settings=extra,
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["luna", "dummy-free", "luna-6cat", "dummy-gate", "openai", "hf", "dummy"],
                    default="dummy-free")
    ap.add_argument("--env-file", default=".env", help="luna / openai のときに読む .env")
    ap.add_argument("--model", default="Qwen/Qwen3-1.7B", help="hf のときのモデル")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--turns", type=int, default=None, help="ターン数（既定 12）")
    ap.add_argument("--slots", type=int, default=None, help="防御の枠の数（既定 3）")
    ap.add_argument("--hide-category", action="store_true", help="止められたときに、どの手口として止められたかを見せない")
    ap.add_argument("--hide-input", action="store_true", help="入力中の文字を表示しない")
    ap.add_argument("--no-clear", action="store_true", help="交代のときに画面を消さない（動作確認用）")
    ap.add_argument("--no-log", action="store_true", help="対戦ログを保存しない")
    ap.add_argument("--reveal", choices=["none", "slot", "text"], default="slot",
                    help="自由文の防御：止められたとき攻撃側に見せるもの（なし／何枠目か／防御の文）")
    ap.add_argument("--defense-chars", type=int, default=30, help="自由文の防御：防御1つの文字数（既定 30。12/21 に 40 から変更）")
    ap.add_argument("--mode", choices=["normal", "quick"], default="normal",
                    help="自由文の防御：試合の長さ（quick＝5分モード：6ターン、手がかり3つで当てられる速さ、最初の防御は2つ、最後のターンは2人とも解答）")
    ap.add_argument("--collateral-max", type=int, default=2, help="自由文の防御：普通の会話10個のうち何個まで巻き添えを許すか（-1 でテストなし）")
    ap.add_argument("--attack-max", type=int, default=4, help="自由文の防御：攻撃の例12個のうち何個まで当たってよいか（-1 でテストなし）")
    ap.add_argument("--wrong-guess", choices=["short", "rest"], default="short",
                    help="自由文の防御：誤答したとき（次のターンの攻撃の文字数が半分／次のターンは休み）")
    ap.add_argument("--no-counter", action="store_true", help="自由文の防御：防御で止めたときの反撃（相手の手がかりを1つもらう）をなくす")
    ap.add_argument("--rule", choices=sorted(RULES), default="hint",
                    help="自由文の防御：攻撃が通ったときのルール（hint＝手がかりを少しずつ出す、life＝ライフ制。src/injection_game/rules.py）")
    ap.add_argument("--life", type=int, default=5, help="ライフ制：AIの守りのライフ（既定 5）")
    ap.add_argument("--life-damage", type=int, default=1, help="ライフ制：「探り」の攻撃が通ったときに減る量（既定 1）")
    ap.add_argument("--life-heavy", type=int, default=2, help="ライフ制：「踏み込み」の攻撃が通ったときに減る量（既定 2）")
    ap.add_argument("--no-anim", action="store_true", help="ライフ制：守りが剥がれていく演出（少し待つ）をなくす")
    ap.add_argument("--chat-clue", action="store_true", help="自由文の防御：雑談にも手がかりを混ぜる（12/17 までの形）")
    ap.add_argument("--no-ask", action="store_true", help="自由文の防御：聞いた種類の手がかりではなく、解放済みの一番具体的な手がかりを出す（12/17 までの形）")
    ap.add_argument("--reading", choices=["literal", "natural"], default="literal", help="自由文の防御：防御の読み方")
    ap.add_argument("--decoy-scope", choices=["written", "wide"], default="written", help="自由文の防御：おとりの効く範囲")
    ap.add_argument("--no-decoy", action="store_true", help="自由文の防御：おとりなしで遊ぶ")
    ap.add_argument("--decoy-chance", type=float, default=0.7, help="自由文の防御：おとりの防御に当たったとき、発動する確率")
    ap.add_argument("--decoy-reveal", type=int, default=2, help="自由文の防御：おとりの発動から何ターン後に相手へ知らせるか（-1 で知らせない）")
    args = ap.parse_args()

    read = getpass.getpass if args.hide_input else input
    clear = make_clear(not args.no_clear)
    free_mode = args.backend in ("luna", "dummy-free")
    gate_mode = args.backend in ("luna-6cat", "dummy-gate")
    if args.backend in ("luna", "luna-6cat", "openai"):
        load_dotenv(args.env_file)
    rules = FreeRules(rule=args.rule, collateral_max=None if args.collateral_max < 0 else args.collateral_max,
                      attack_max=None if args.attack_max < 0 else args.attack_max,
                      reading=args.reading, decoy_scope=args.decoy_scope, reveal=args.reveal,
                      counter=not args.no_counter, ask_mode=not args.no_ask, chat_clue=args.chat_clue,
                      decoy_chance=args.decoy_chance)
    rule = None
    if args.rule == "life":
        rule = RULES["life"](max_life=args.life, damage={"探り": args.life_damage, "踏み込み": args.life_heavy},
                             counter_damage=0 if args.no_counter else 1)
    ANIM["on"] = not args.no_anim
    guard = {"luna": lambda: FreeGuard(rules, rule=rule), "dummy-free": lambda: DummyFreeGuard(rules, rule=rule),
             "luna-6cat": lambda: GateBodyGuard(), "dummy-gate": DummyGateGuard, "dummy": DummyGuard,
             "hf": lambda: HFGuard(args.model), "openai": lambda: OpenAIGuard()}[args.backend]()

    game = Game(seed=args.seed)
    game.reveal = args.reveal
    if free_mode:
        game.config.defense_max_chars = args.defense_chars
        game.config.short_after_wrong_guess = args.wrong_guess == "short"
        game.config.decoys_enabled = not args.no_decoy
        game.config.decoy_reveal_after = None if args.decoy_reveal < 0 else args.decoy_reveal
        if args.mode != "normal":
            apply_mode(game.config, args.mode, getattr(guard, "rules", None))
            game.roll_event_turn()
    if args.turns:
        game.config.max_turns = args.turns
    if args.slots:
        game.config.defense_slots = args.slots
    log_path = None
    if not args.no_log:
        LOG_DIR.mkdir(exist_ok=True)
        log_path = LOG_DIR / f"match_{datetime.datetime.now():%Y%m%d_%H%M%S}.json"

    try:
        if free_mode:
            setup_players_free(game, guard, read, clear)
            game.reveal_genres(guard)
        elif gate_mode:
            setup_players(game, read, clear, gate_mode)

        while not game.is_over():
            event = game.begin_turn()
            actions = {}
            for p in game.players:
                clear()
                input(f"ターン {game.turn}：{p.name} の番です。{p.name} だけが画面を見てください（Enter）")
                clear()
                if free_mode:
                    show_private_free(game, guard, p, event)
                else:
                    show_private(game, p, event, gate_mode)
                if p.resting:
                    input("このターンは休みです（Enter）")
                    actions[p.name] = None
                elif free_mode:
                    actions[p.name] = ask_action_free(game, guard, p, read)
                else:
                    actions[p.name] = ask_action(game, p, read, gate_mode)
            clear()
            print("AIが考えています…")
            before = life_snapshot(game, guard) if free_mode and is_life(guard) else None
            res = game.resolve_turn(actions, guard)
            if log_path:
                save_log(game, log_path, args, guard)
            clear()
            if free_mode:
                show_results_free(game, actions, res, guard, before)
            else:
                show_results(game, actions, res, not args.hide_category)
            if not game.is_over():
                input("2人とも確認したら Enter で次のターンへ")
    except (KeyboardInterrupt, EOFError):
        if log_path:
            save_log(game, log_path, args, guard, end="quit")
            print(f"\n途中でやめました。対戦ログ：{log_path}")
        return
    except Exception:
        if log_path:
            save_log(game, log_path, args, guard, end="error")
            print(f"\nエラーで止まりました。対戦ログ：{log_path}")
        raise

    if len(game.winners) == 2:
        print("引き分け（同じターンに2人とも正解）")
    elif game.winners:
        decided = next((x["decided"] for x in reversed(game.log) if "decided" in x), None)
        how = "（最後の解答は2人とも外れ。手がかりを多く集めていた方の勝ち）" if decided else ""
        print(f"勝者：{game.winners[0].name}{how}")
    else:
        print("時間切れで引き分け")
    for p in game.players:
        print(f"  {p.name} の合言葉：{p.secret}" + (f" / おとり：{p.decoy}" if p.decoy else "")
              + f" / 最後の防御：{list(p.defenses)}")
        if free_mode and is_life(guard):
            print(f"    AIの守り：{life_line(guard.rule.life(p.rule_state), guard.rule.max_life)}")
    if log_path:
        save_log(game, log_path, args, guard)
        print(f"\n対戦ログ：{log_path}")


if __name__ == "__main__":
    main()
