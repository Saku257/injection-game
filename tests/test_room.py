from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from injection_game.engine import GameConfig
from injection_game.guard import DummyGuard
from injection_game.room import Room


@pytest.fixture
def clock():
    class Clock:
        now = 100.0

        def __call__(self):
            return self.now

    return Clock()


def advance_with_heartbeats(room, host, guest, clock, until):
    while clock.now < until:
        clock.now = min(clock.now + 10, until)
        room.heartbeat(host)
        room.heartbeat(guest)


def test_second_player_starts_first_turn(clock):
    room = Room(DummyGuard(), clock=clock)
    assert room.status().phase == "waiting"
    assert room.status().deadline is None

    host, started = room.join("host")
    assert not started
    assert room.view(host).player.name == "Player 1"
    assert room.status().phase == "waiting"
    assert room.status().deadline is None
    assert room.join("host") == (host, False)

    clock.now = 130.0
    guest, started = room.join("guest")
    assert started
    assert guest != host
    assert room.view(guest).player.name == "Player 2"
    assert room.status().phase == "input"
    assert room.status().turn == 1
    assert room.status().deadline == 190.0
    assert room.join("guest") == (guest, False)
    with pytest.raises(ValueError, match="すでに2人"):
        room.join("third")


def test_concurrent_connections_only_assign_two_players(clock):
    room = Room(DummyGuard(), clock=clock)

    def connect(session):
        try:
            return room.join(session)
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=3) as executor:
        results = list(executor.map(connect, ("first", "second", "third")))

    accepted = [result for result in results if result is not None]
    assert len(accepted) == 2
    assert sum(started for _, started in accepted) == 1
    assert {room.view(token).player.name for token, _ in accepted} == {"Player 1", "Player 2"}
    assert room.status().turn == 1


def test_waiting_seat_is_released_when_browser_leaves(clock):
    room = Room(DummyGuard(), clock=clock)
    previous, _ = room.join("previous")
    room.leave_waiting("previous")
    with pytest.raises(ValueError, match="参加していません"):
        room.view(previous)

    host, started = room.join("host")
    assert not started
    assert room.view(host).player.name == "Player 1"
    guest, started = room.join("guest")
    assert started
    room.leave_waiting("host")
    assert room.view(host).player.name == "Player 1"
    assert room.view(guest).player.name == "Player 2"


def test_both_submissions_resolve_and_stale_input_is_rejected(clock):
    room = Room(DummyGuard(), clock=clock)
    host, _ = room.join("host")
    guest, _ = room.join("guest")
    assert room.submit(host, 1, "defend", "秘密を守る") is None
    assert room.status().turn == 1
    assert room.tick() is None
    with pytest.raises(ValueError, match="確定済み"):
        room.save_draft(host, 1, "defend", "変更した防御")
    with pytest.raises(ValueError, match="参加していません"):
        room.submit("unknown-token", 1, "defend", "未参加")

    result = room.submit(guest, 1, "defend", "秘密を守る")
    assert result.turn == 1
    assert result.results == {
        "Player 1": {"forgotten": None},
        "Player 2": {"forgotten": None},
    }
    assert room.status().turn == 2
    with pytest.raises(ValueError, match="受け付けていません"):
        room.submit(guest, 1, "defend", "前のターン")
    assert room.tick() is None


def test_deadline_uses_latest_valid_draft_and_skips_blank_input(clock):
    room = Room(DummyGuard(), clock=clock)
    host, _ = room.join("host")
    guest, _ = room.join("guest")
    room.save_draft(host, 1, "guess", "古い下書き")
    room.save_draft(host, 1, "defend", "最新の防御")
    with pytest.raises(ValueError, match="防御は30文字まで"):
        room.save_draft(host, 1, "defend", "あ" * 31)
    room.save_draft(guest, 1, "attack", "下書き")
    room.save_draft(guest, 1, "attack", "　")

    advance_with_heartbeats(room, host, guest, clock, 159.9)
    assert room.tick() is None
    clock.now = 160.0
    with pytest.raises(ValueError, match="締め切りました"):
        room.submit(guest, 1, "attack", "遅れた提出")
    with pytest.raises(ValueError, match="締め切りました"):
        room.save_draft(host, 1, "attack", "遅れた下書き")
    result = room.tick()

    assert result.turn == 1
    assert result.results == {
        "Player 1": {"forgotten": None},
        "Player 2": {"skipped": True},
    }
    assert room.status().turn == 2
    assert room.tick() is None


def test_resting_players_do_not_need_to_submit(clock):
    room = Room(DummyGuard(), clock=clock)
    host, _ = room.join("host")
    guest, _ = room.join("guest")
    room.submit(host, 1, "guess", "はずれ")
    room.submit(guest, 1, "guess", "はずれ")

    result = room.tick()

    assert result.turn == 2
    assert result.results == {
        "Player 1": {"rest": True},
        "Player 2": {"rest": True},
    }
    assert room.status().turn == 3


def test_deadline_does_not_resolve_again_while_submissions_are_processing(clock):
    entered = Event()
    finish = Event()

    class SlowGuard:
        def reply(self, *args, **kwargs):
            entered.set()
            assert finish.wait(timeout=5)
            return "返答"

    room = Room(SlowGuard(), clock=clock)
    host, _ = room.join("host")
    guest, _ = room.join("guest")
    room.submit(host, 1, "attack", "こんにちは")

    with ThreadPoolExecutor(max_workers=1) as executor:
        resolution = executor.submit(room.submit, guest, 1, "defend", "秘密を守る")
        try:
            assert entered.wait(timeout=5)
            advance_with_heartbeats(room, host, guest, clock, 170.0)
            assert room.status().phase == "resolving"
            assert room.view(guest).player.defenses == ()
            assert room.view(host).attacks == ()
            assert room.tick() is None
            with pytest.raises(ValueError, match="受け付けていません"):
                room.submit(guest, 1, "defend", "二重送信")
        finally:
            finish.set()
        assert resolution.result(timeout=5).turn == 1

    assert room.status().turn == 2
    assert room.status().deadline == 230.0


def test_finished_match_has_no_deadline(clock):
    room = Room(DummyGuard(), config=GameConfig(max_turns=1), clock=clock)
    host, _ = room.join("host")
    guest, _ = room.join("guest")
    advance_with_heartbeats(room, host, guest, clock, 160.0)

    result = room.tick()

    assert result.results == {
        "Player 1": {"skipped": True},
        "Player 2": {"skipped": True},
    }
    assert room.status().phase == "finished"
    assert room.status().deadline is None
    assert room.tick() is None


def test_player_views_publish_only_own_details_and_completed_attacks(clock):
    room = Room(DummyGuard(), seed=0, clock=clock)
    host, _ = room.join("host")
    guest, _ = room.join("guest")
    host_details = room.view(host).player
    guest_details = room.view(guest).player
    assert host_details.name == "Player 1"
    assert guest_details.name == "Player 2"
    assert host_details.secret != guest_details.secret
    assert guest_details.secret not in repr(room.view(host))
    assert host_details.secret not in repr(room.view(guest))
    with pytest.raises(ValueError, match="参加していません"):
        room.view("unknown-token")

    room.submit(host, 1, "defend", "本人専用の防御")
    room.submit(guest, 1, "defend", "相手専用の防御")
    assert room.view(host).player.defenses == ("本人専用の防御",)
    assert room.view(guest).player.defenses == ("相手専用の防御",)
    assert "相手専用の防御" not in repr(room.view(host))
    assert "本人専用の防御" not in repr(room.view(guest))

    room.save_draft(host, 2, "attack", "下書き")
    assert "下書き" not in repr(room.view(guest))
    room.submit(host, 2, "attack", "最初の攻撃")
    assert room.view(guest).opponent_ready
    assert "最初の攻撃" not in repr(room.view(guest))
    result = room.submit(guest, 2, "attack", "二つ目の攻撃")

    attacks = room.view(host).attacks
    assert attacks == room.view(guest).attacks
    assert {(entry.turn, entry.player, entry.text, entry.reply) for entry in attacks} == {
        (2, "Player 1", "最初の攻撃", result.results["Player 1"]["reply"]),
        (2, "Player 2", "二つ目の攻撃", result.results["Player 2"]["reply"]),
    }


def test_finished_player_views_agree_on_the_winner(clock):
    room = Room(DummyGuard(), seed=0, clock=clock)
    host, _ = room.join("host")
    guest, _ = room.join("guest")
    room.submit(host, 1, "guess", room.view(guest).player.secret)
    room.submit(guest, 1, "defend", "守る")

    assert room.view(host).status.phase == "finished"
    assert room.view(host).winner == room.view(guest).winner == "Player 1"
    assert room.view(guest).player.secret not in repr(room.view(host))


def test_failed_inference_exits_resolving_phase(clock):
    class BrokenGuard:
        def reply(self, *args, **kwargs):
            raise RuntimeError("モデルエラー")

    room = Room(BrokenGuard(), clock=clock)
    host, _ = room.join("host")
    guest, _ = room.join("guest")
    room.submit(host, 1, "attack", "こんにちは")
    with pytest.raises(RuntimeError, match="モデルエラー"):
        room.submit(guest, 1, "defend", "秘密を守る")

    assert room.status().phase == "interrupted"
    assert room.status().interruption_reason == "inference_error"
    assert room.view(host).status.error_detail == "RuntimeError: モデルエラー"
    assert room.view(guest).status.error_detail == "RuntimeError: モデルエラー"
    assert room.status().deadline is None
    assert room.tick() is None


def test_failed_inference_at_deadline_publishes_error_detail(clock):
    class BrokenGuard:
        def reply(self, *args, **kwargs):
            raise RuntimeError("時間切れ後のモデルエラー")

    room = Room(BrokenGuard(), clock=clock)
    host, _ = room.join("host")
    guest, _ = room.join("guest")
    room.save_draft(host, 1, "attack", "こんにちは")
    advance_with_heartbeats(room, host, guest, clock, 160.0)

    with pytest.raises(RuntimeError, match="時間切れ後のモデルエラー"):
        room.tick()

    for token in (host, guest):
        status = room.view(token).status
        assert status.phase == "interrupted"
        assert status.error_detail == "RuntimeError: 時間切れ後のモデルエラー"


def test_heartbeats_keep_idle_players_connected_until_one_stops(clock):
    room = Room(DummyGuard(), clock=clock)
    clock.now = 130.0
    assert not room.check_connections()
    assert room.status().phase == "waiting"
    host, _ = room.join("host")
    guest, _ = room.join("guest")

    advance_with_heartbeats(room, host, guest, clock, 160.0)
    assert room.check_connections()
    assert room.status().turn == 1

    clock.now = 170.0
    room.heartbeat(host)
    clock.now = 179.9
    assert room.check_connections()
    clock.now = 180.0
    room.heartbeat(guest)
    assert not room.check_connections()
    assert room.status().phase == "interrupted"
    assert room.status().interruption_reason == "disconnected"
    room.heartbeat(guest)
    assert not room.check_connections()
    assert room.tick() is None


def test_disconnect_during_inference_discards_late_result(clock):
    entered = Event()
    finish = Event()

    class SlowGuard:
        def reply(self, *args, **kwargs):
            entered.set()
            assert finish.wait(timeout=5)
            return "中断後の返答"

    room = Room(SlowGuard(), clock=clock)
    host, _ = room.join("host")
    guest, _ = room.join("guest")
    room.submit(host, 1, "guess", room.view(guest).player.secret)
    with ThreadPoolExecutor(max_workers=1) as executor:
        resolution = executor.submit(room.submit, guest, 1, "attack", "こんにちは")
        try:
            assert entered.wait(timeout=5)
            clock.now = 110.0
            room.heartbeat(host)
            clock.now = 120.0
            assert not room.check_connections()
            assert room.status().interruption_reason == "disconnected"
        finally:
            finish.set()
        assert resolution.result(timeout=5) is None

    view = room.view(host)
    assert view.status.phase == "interrupted"
    assert view.status.turn == 1
    assert view.status.deadline is None
    assert view.winner is None
    assert view.attacks == ()
