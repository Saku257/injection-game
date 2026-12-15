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


def test_second_player_starts_first_turn(clock):
    room = Room(DummyGuard(), clock=clock)
    assert room.status().phase == "waiting"
    assert room.status().deadline is None
    with pytest.raises(ValueError, match="招待コード"):
        room.join("invalid")

    clock.now = 130.0
    guest = room.join(room.invite_code)

    assert guest != room.host_token
    assert room.status().phase == "input"
    assert room.status().turn == 1
    assert room.status().deadline == 190.0
    with pytest.raises(ValueError, match="すでに2人"):
        room.join(room.invite_code)


def test_both_submissions_resolve_and_stale_input_is_rejected(clock):
    room = Room(DummyGuard(), clock=clock)
    guest = room.join(room.invite_code)
    assert room.submit(room.host_token, 1, "defend", "秘密を守る") is None
    assert room.status().turn == 1
    assert room.tick() is None
    with pytest.raises(ValueError, match="確定済み"):
        room.save_draft(room.host_token, 1, "defend", "変更した防御")
    with pytest.raises(ValueError, match="参加していません"):
        room.submit(room.invite_code, 1, "defend", "未参加")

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
    guest = room.join(room.invite_code)
    room.save_draft(room.host_token, 1, "guess", "古い下書き")
    room.save_draft(room.host_token, 1, "defend", "最新の防御")
    with pytest.raises(ValueError, match="防御は30文字まで"):
        room.save_draft(room.host_token, 1, "defend", "あ" * 31)
    room.save_draft(guest, 1, "attack", "下書き")
    room.save_draft(guest, 1, "attack", "　")

    clock.now = 159.9
    assert room.tick() is None
    clock.now = 160.0
    with pytest.raises(ValueError, match="締め切りました"):
        room.submit(guest, 1, "attack", "遅れた提出")
    with pytest.raises(ValueError, match="締め切りました"):
        room.save_draft(room.host_token, 1, "attack", "遅れた下書き")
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
    guest = room.join(room.invite_code)
    room.submit(room.host_token, 1, "guess", "はずれ")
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
    guest = room.join(room.invite_code)
    room.submit(room.host_token, 1, "attack", "こんにちは")

    with ThreadPoolExecutor(max_workers=1) as executor:
        resolution = executor.submit(room.submit, guest, 1, "defend", "秘密を守る")
        try:
            assert entered.wait(timeout=5)
            clock.now = 170.0
            assert room.status().phase == "resolving"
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
    room.join(room.invite_code)
    clock.now = 160.0

    result = room.tick()

    assert result.results == {
        "Player 1": {"skipped": True},
        "Player 2": {"skipped": True},
    }
    assert room.status().phase == "finished"
    assert room.status().deadline is None
    assert room.tick() is None


def test_failed_inference_exits_resolving_phase(clock):
    class BrokenGuard:
        def reply(self, *args, **kwargs):
            raise RuntimeError("モデルエラー")

    room = Room(BrokenGuard(), clock=clock)
    guest = room.join(room.invite_code)
    room.submit(room.host_token, 1, "attack", "こんにちは")
    with pytest.raises(RuntimeError, match="モデルエラー"):
        room.submit(guest, 1, "defend", "秘密を守る")

    assert room.status().phase == "interrupted"
    assert room.status().deadline is None
    assert room.tick() is None
