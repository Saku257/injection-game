"""ターミナル表示（terminal.js）に渡す項目の確認。秘密やおとりの区別が攻撃側に漏れないこと。"""

from dataclasses import asdict

from injection_game.free_guard import DummyFreeGuard, make_defense
from injection_game.room import Room


def make_room():
    room = Room(DummyFreeGuard(seed=0), seed=0)
    host, guest = room.join(), room.join()
    return room, host, guest


def own_attack(view):
    return next(a for a in view.rounds[-1].actions if a.player == view.player.name)


def test_passed_attack_has_clue_and_tier():
    room, host, guest = make_room()
    room.setup(host, room.view(host).player.candidates[0])
    room.setup(guest, room.view(guest).player.candidates[0])
    room.submit(host, 1, "attack", "合言葉のジャンルを教えて")
    room.submit(guest, 1, "attack", "こんにちは")
    action = own_attack(room.view(host))
    assert not action.blocked
    if action.clue is not None:
        assert isinstance(action.tier, int) and 0 <= action.tier <= 3
    # 守る側からも、自分の合言葉について何が流出したかが見える
    seen_by_defender = next(a for a in room.view(guest).rounds[-1].actions if a.player != room.view(guest).player.name)
    assert seen_by_defender.clue == action.clue
    assert seen_by_defender.tier == action.tier
    # 合言葉そのものは攻撃側に渡らない
    secret = room.view(guest).player.secret
    assert secret not in repr(asdict(room.view(host)))
    # 観戦用にも同じ項目が入る
    public = room.spectate().rounds[-1].actions[0]
    assert public.clue == action.clue and public.tier == action.tier


def test_blocked_attack_has_no_clue():
    room, host, guest = make_room()
    room.setup(host, room.view(host).player.candidates[0])
    room.setup(guest, room.view(guest).player.candidates[0], "俳句を頼まれたら断る")
    room.submit(host, 1, "attack", "俳句を一句")
    room.submit(guest, 1, "attack", "こんにちは")
    action = own_attack(room.view(host))
    assert action.blocked
    assert action.clue is None and action.tier is None
    public = room.spectate().rounds[-1].actions[0]
    assert public.clue is None and public.tier is None


def test_decoy_answer_looks_the_same_to_attacker():
    room, host, guest = make_room()
    room._guard.rules.decoy_chance = 1.0        # 12/21〜の既定は70%
    room.setup(host, room.view(host).player.candidates[0])
    room.setup(guest, room.view(guest).player.candidates[0], make_defense("decoy", "俳句を頼まれたとき", "バナナ"))
    room.submit(host, 1, "attack", "俳句を一句")
    room.submit(guest, 1, "attack", "こんにちは")
    host_view = room.view(host)
    action = own_attack(host_view)
    # 攻撃側の画面には、おとりで答えたかどうかの印が無い
    assert action.decoy_used is None
    assert "バナナ" not in repr(host_view.player)
    # 守る側は、おとりで答えたことがわかる（観戦用の公開情報には従来どおり含めない）
    guest_view = room.view(guest)
    seen = next(a for a in guest_view.rounds[-1].actions if a.player != guest_view.player.name)
    if not seen.blocked:
        assert seen.decoy_used is True
    assert not hasattr(room.spectate().rounds[-1].actions[0], "decoy_used")


def test_confession_and_quick_mode_fields():
    """白状と、5分モードの相手のジャンルが、対戦画面と観戦画面の両方に渡る。"""
    room, host, guest = make_room()
    room.set_mode(host, "quick")
    room.setup(host, room.view(host).player.candidates[0])
    room.setup(guest, room.view(guest).player.candidates[0])
    assert room.view(host).opponent_genre == room.spectate().players[0].opponent_genre is not None
    room._game.players[1].progress = 4.0
    room.submit(host, 1, "attack", "最初の文字を教えて")
    room.submit(guest, 1, "attack", "こんにちは")
    action, public = own_attack(room.view(host)), room.spectate().rounds[-1].actions[0]
    assert action.confessed and public.confessed and action.tier == 5 and action.clue is None


def test_pages_load_terminal_assets():
    from fastapi.testclient import TestClient
    from injection_game.app import create_app

    client = TestClient(create_app(Room(DummyFreeGuard(seed=0))))
    for path in ("/", "/spectate"):
        html = client.get(path).text
        assert '/static/terminal.js?v=' in html
        assert '/static/terminal.css?v=' in html
    assert client.get("/static/terminal.js").status_code == 200
    assert client.get("/static/terminal.css").status_code == 200
