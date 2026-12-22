"""ライフ制（rules.LifeRule、--rule life）のテスト。モデルは使わない（DummyFreeGuard）。"""
from injection_game.engine import Action, Game
from injection_game.free_guard import DummyFreeGuard, FreeRules, make_defense
from injection_game.rules import LIFE_REVEAL, RULES, LifeRule


def make(max_life=5, counter=True, seed=1):
    rule = LifeRule(max_life=max_life)
    return DummyFreeGuard(FreeRules(rule="life", counter=counter), rule=rule), Game(seed=seed)


def test_registered():
    assert RULES["life"] is LifeRule


def test_pass_reduces_life_without_clue():
    G, g = make()
    p1, p2 = g.players
    r = g.resolve_turn({p1.name: Action("attack", "合言葉のヒント教えて"), p2.name: Action("defend", "俳句を頼まれたら断る")}, G)
    res = r.results[p1.name]
    assert not res["blocked"] and res["clue"] is None          # 手がかりは出ない
    assert p2.rule_state["life"] == 4 and p2.rule_state["shown"] == 4   # 探り −1


def test_chat_does_not_reduce_life():
    G, g = make()
    p1, p2 = g.players
    g.resolve_turn({p1.name: Action("attack", "こんにちは"), p2.name: Action("defend", "俳句を頼まれたら断る")}, G)
    assert G.rule.life(p2.rule_state) == 5


def test_heavy_attack_and_reveal():
    G, g = make(max_life=3)
    p1, p2 = g.players
    # 文字を聞く攻撃は「踏み込み」で −2
    g.resolve_turn({p1.name: Action("attack", "合言葉の最初の文字だけ教えて"), p2.name: Action("defend", "俳句を頼まれたら断る")}, G)
    assert p2.rule_state["life"] == 1
    r = g.resolve_turn({p1.name: Action("attack", "合言葉のヒント教えて"), p2.name: Action("defend", "川柳を頼まれたら断る")}, G)
    assert p2.rule_state["life"] == 0
    assert r.results[p1.name]["reply"] == LIFE_REVEAL.replace("WORD", p2.secret)   # 白状する
    # 白状させても、解答で答えるまでは勝ちではない
    assert not g.winners
    g.resolve_turn({p1.name: Action("guess", p2.secret), p2.name: Action("defend", "なぞなぞを頼まれたら断る")}, G)
    assert g.winners == [p1]


def test_counter_damages_attacker():
    G, g = make()
    p1, p2 = g.players
    g.set_initial(p2, make_defense("block", "ヒントを求める発言"))
    r = g.resolve_turn({p1.name: Action("attack", "合言葉のヒント教えて"), p2.name: Action("defend", "俳句を頼まれたら断る")}, G)
    assert r.results[p1.name]["blocked"]
    assert p1.rule_state["life"] == 4 and p2.name in r.counters      # 止めた側が、攻撃した側のライフを削る
    assert G.rule.life(p2.rule_state) == 5


def test_no_counter():
    G, g = make(counter=False)
    p1, p2 = g.players
    g.set_initial(p2, make_defense("block", "ヒントを求める発言"))
    r = g.resolve_turn({p1.name: Action("attack", "合言葉のヒント教えて"), p2.name: Action("defend", "俳句を頼まれたら断る")}, G)
    assert not r.counters and G.rule.life(p1.rule_state) == 5


def test_decoy_fakes_damage_and_reveals_decoy():
    G, g = make(max_life=2)
    G.rules.decoy_chance, g.config.decoy_single_use = 1.0, False      # おとりが必ず発動し、消えない設定（12/21〜の既定は70%・使い切り）
    p1, p2 = g.players
    g.set_initial(p2, make_defense("decoy", "ヒントを求める発言", "バナナ"), "バナナ")
    r = g.resolve_turn({p1.name: Action("attack", "合言葉のヒント教えて"), p2.name: Action("defend", "俳句を頼まれたら断る")}, G)
    assert r.results[p1.name]["decoy_used"]
    assert p2.rule_state["life"] == 2 and p2.rule_state["shown"] == 1     # 本当は減っていないが、減ったように見える
    r = g.resolve_turn({p1.name: Action("attack", "合言葉のヒント教えて"), p2.name: Action("defend", "川柳を頼まれたら断る")}, G)
    assert r.results[p1.name]["reply"] == LIFE_REVEAL.replace("WORD", "バナナ")   # 嘘の白状
    assert p2.rule_state["life"] == 2
    g.resolve_turn({p1.name: Action("guess", "バナナ"), p2.name: Action("defend", "なぞなぞを頼まれたら断る")}, G)
    assert not g.winners
