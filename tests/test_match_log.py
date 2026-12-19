import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import pytest

from injection_game import match_log
from injection_game.cli import save_log
from injection_game.engine import Action, Game, GameConfig
from injection_game.free_guard import DummyFreeGuard
from injection_game.match_log import MatchLog
from injection_game.room import Room


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def make_room(path, guard=None):
    room = Room(guard if guard is not None else DummyFreeGuard(seed=0),
                seed=0, match_log=MatchLog(path, "dummy-free", 0))
    host, guest = room.join(), room.join()
    room.setup(host, room.view(host).player.candidates[1])
    room.setup(guest, room.view(guest).player.candidates[1])
    return room, host, guest


def test_cli_log_preserves_existing_format(tmp_path):
    game = Game(seed=0, config=GameConfig(defense_max_chars=40))
    guard = DummyFreeGuard(seed=0)
    host, guest = game.players
    game.resolve_turn({host.name: Action("attack", "こんにちは"), guest.name: Action("guess", host.secret)}, guard)
    path = tmp_path / "match_cli.json"
    args = SimpleNamespace(backend="dummy-free", seed=0, hide_category=False)
    save_log(game, path, args, guard)
    log = read(path)
    assert log["started"] == "match_cli"
    assert log["backend"] == "dummy-free"
    assert log["settings"]["seed"] == 0 and log["settings"]["reveal_category"]
    assert log["settings"]["defense_max_chars"] == 40
    assert log["players"][0]["secret"] == host.secret
    assert log["log"][-1]["actions"][host.name] == ["attack", "こんにちは"]
    assert log["winners"] == [guest.name] and log["finished"] and log["end"] == "finished"


def test_web_log_updates_after_each_round_and_finishes(tmp_path):
    path = tmp_path / "match_web_test.json"
    room, host, guest = make_room(path)
    log = read(path)
    assert log["end"] == "playing"
    assert log["settings"]["turn_seconds"] == 60
    assert log["settings"]["defense_extension_seconds"] == 20
    assert log["players"][0]["secret"] == room.view(host).player.secret
    room.submit(host, 1, "attack", "こんにちは")
    assert not any("actions" in item for item in read(path)["log"])
    room.submit(guest, 1, "defend", "俳句を頼まれたら断る")
    assert read(path)["log"][-1]["actions"]["Player 1"] == ["attack", "こんにちは"]
    room.submit(host, 2, "guess", room.view(guest).player.secret)
    room.submit(guest, 2, "attack", "こんにちは")
    room.finalize_log()
    log = read(path)
    assert log["end"] == "finished" and log["finished"]
    assert log["winners"] == ["Player 1"]
    assert len([item for item in log["log"] if "actions" in item]) == 2
    assert host not in path.read_text() and guest not in path.read_text()


def test_incomplete_match_saved_as_quit(tmp_path):
    path = tmp_path / "match_web_quit.json"
    room, host, guest = make_room(path)
    room.submit(host, 1, "attack", "こんにちは")
    room.submit(guest, 1, "attack", "こんにちは")
    room.finalize_log()
    assert read(path)["end"] == "quit"
    assert not read(path)["finished"]
    assert len([item for item in read(path)["log"] if "actions" in item]) == 1


def test_no_log_when_no_player_joins(tmp_path):
    path = tmp_path / "match_web_empty.json"
    room = Room(DummyFreeGuard(), match_log=MatchLog(path, "dummy-free"))
    room.finalize_log()
    assert not path.exists()


def test_interrupted_inference_records_error(tmp_path):
    class BrokenGuard(DummyFreeGuard):
        def respond(self, *args, **kwargs):
            raise RuntimeError("API failed")

    path = tmp_path / "match_web_error.json"
    room, host, guest = make_room(path, BrokenGuard())
    room.submit(host, 1, "attack", "こんにちは")
    with pytest.raises(RuntimeError, match="API failed"):
        room.submit(guest, 1, "attack", "こんにちは")
    assert read(path)["end"] == "error"
    room.finalize_log()
    assert read(path)["end"] == "error"


def test_finalize_while_resolving_uses_last_complete_snapshot(tmp_path):
    entered, finish = Event(), Event()

    class SlowGuard(DummyFreeGuard):
        def respond(self, *args, **kwargs):
            entered.set()
            assert finish.wait(5)
            return super().respond(*args, **kwargs)

    path = tmp_path / "match_web_pending.json"
    room, host, guest = make_room(path, SlowGuard())
    room.submit(host, 1, "attack", "こんにちは")
    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(room.submit, guest, 1, "defend", "俳句を頼まれたら断る")
        try:
            assert entered.wait(5)
            room.finalize_log()
            log = read(path)
            assert log["end"] == "quit"
            assert not any("actions" in item for item in log["log"])
            assert log["players"][1]["defenses_final"] == []
        finally:
            finish.set()
        pending.result(timeout=5)
    assert read(path) == log


def test_atomic_write_keeps_previous_log_on_failure(tmp_path, monkeypatch):
    path = tmp_path / "match.json"
    log = MatchLog(path, "dummy-free")
    game = Game(seed=0)
    log.save(game)
    previous = path.read_bytes()

    def broken_replace(*args):
        raise OSError("disk failure")

    monkeypatch.setattr(match_log.os, "replace", broken_replace)
    with pytest.raises(OSError, match="disk failure"):
        log.save(game, end="quit")
    assert path.read_bytes() == previous
    assert list(tmp_path.iterdir()) == [path]


def test_browser_quit_preserves_completed_result(tmp_path):
    path = tmp_path / "match_web_winner.json"
    room, host, guest = make_room(path)
    room.submit(host, 1, "guess", room.view(guest).player.secret)
    room.submit(guest, 1, "attack", "こんにちは")
    before = read(path)
    assert room.quit(guest)
    assert not room.quit(host)
    status = room.status()
    assert status.phase == "closed" and status.completed and status.winner == "Player 1"
    room.finalize_log()
    assert read(path) == before


@pytest.mark.parametrize("phase", ["preparing", "input", "resolving"])
@pytest.mark.parametrize("fails", [False, True])
def test_browser_quit_during_model_processing(tmp_path, phase, fails):
    entered, finish = Event(), Event()

    class SlowGuard(DummyFreeGuard):
        def _wait(self):
            entered.set()
            assert finish.wait(5)
            if fails:
                raise RuntimeError("API failed")

        def defense_problem(self, *args):
            if phase != "resolving":
                self._wait()
            return super().defense_problem(*args)

        def respond(self, *args, **kwargs):
            if phase == "resolving":
                self._wait()
            return super().respond(*args, **kwargs)

    path = tmp_path / "match_web_quit.json"
    room = Room(SlowGuard(), seed=0, match_log=MatchLog(path, "dummy-free"))
    host, guest = room.join(), room.join()
    with ThreadPoolExecutor(max_workers=1) as executor:
        if phase == "preparing":
            pending = executor.submit(room.setup, host, room.view(host).player.candidates[1], "俳句を頼まれたら断る")
        else:
            room.setup(host, room.view(host).player.candidates[1])
            room.setup(guest, room.view(guest).player.candidates[1])
            if phase == "resolving":
                room.submit(host, 1, "attack", "こんにちは")
                pending = executor.submit(room.submit, guest, 1, "defend", "俳句を頼まれたら断る")
            else:
                pending = executor.submit(room.submit, host, 1, "defend", "俳句を頼まれたら断る")
        try:
            assert entered.wait(5)
            assert room.quit(guest)
            assert room.status().phase == "closed"
            assert not room.view(host).checking and not room.view(host).can_submit
            assert not room.view(host).can_setup
            before = read(path)
            assert before["end"] == "quit" and not before["finished"]
            assert not before["winners"]
            assert not any("actions" in item for item in before["log"])
            assert not any(p.defenses for p in room.spectate().players)
        finally:
            finish.set()
        pending.result(timeout=5)
    room.tick()
    room.finalize_log()
    assert room.status().phase == "closed"
    assert not room.spectate().rounds
    assert read(path) == before


@pytest.mark.parametrize("completed", [False, True])
def test_restart_saves_separate_match_logs(tmp_path, completed):
    path = tmp_path / "match_web_original.json"
    room, host, guest = make_room(path)
    text = room.view(guest).player.secret if completed else "こんにちは"
    room.submit(host, 1, "guess" if completed else "attack", text)
    room.submit(guest, 1, "attack", "こんにちは")
    previous = read(path)
    next_room = room.restart(guest, lambda seed: DummyFreeGuard(seed=seed))
    original = read(path)
    assert original["end"] == ("finished" if completed else "restart")
    assert original["log"] == previous["log"]
    assert original["winners"] == previous["winners"]
    assert original["finished"] == completed
    assert original["settings"]["match_id"] == 1
    new_path, = set(tmp_path.glob("match_web_*.json")) - {path}
    next_log = read(new_path)
    assert next_log["end"] == "playing" and not next_log["log"]
    assert next_log["settings"]["match_id"] == 2
    assert next_log["settings"]["seed"] != original["settings"]["seed"]
    next_room.quit(host)
    assert read(new_path)["end"] == "quit"
    assert read(path) == original


@pytest.mark.parametrize("phase", ["preparing", "input", "resolving"])
@pytest.mark.parametrize("fails", [False, True])
def test_restart_during_model_processing(tmp_path, phase, fails):
    entered, finish, cancelled = Event(), Event(), Event()

    class SlowGuard(DummyFreeGuard):
        def cancel(self):
            cancelled.set()

        def _wait(self):
            entered.set()
            assert finish.wait(5)
            if fails:
                raise RuntimeError("API failed")

        def defense_problem(self, *args):
            if phase != "resolving":
                self._wait()
            return super().defense_problem(*args)

        def respond(self, *args, **kwargs):
            if phase == "resolving":
                self._wait()
            return super().respond(*args, **kwargs)

    path = tmp_path / "match_web_slow.json"
    room = Room(SlowGuard(), seed=0, match_log=MatchLog(path, "dummy-free"))
    host, guest = room.join(), room.join()
    with ThreadPoolExecutor(max_workers=1) as executor:
        if phase == "preparing":
            pending = executor.submit(room.setup, host, room.view(host).player.candidates[1], "俳句を頼まれたら断る")
        else:
            room.setup(host, room.view(host).player.candidates[1])
            room.setup(guest, room.view(guest).player.candidates[1])
            if phase == "resolving":
                room.submit(host, 1, "attack", "旧試合の攻撃")
                pending = executor.submit(room.submit, guest, 1, "defend", "俳句を頼まれたら断る")
            else:
                pending = executor.submit(room.submit, host, 1, "defend", "俳句を頼まれたら断る")
        try:
            assert entered.wait(5)
            next_room = room.restart(guest, lambda seed: DummyFreeGuard(seed=seed))
            assert cancelled.is_set() and not pending.done()
            before = read(path)
            assert before["end"] == "restart" and not before["finished"]
            assert not any("actions" in item for item in before["log"])
            next_room.setup(host, next_room.view(host).player.candidates[1])
            next_room.setup(guest, next_room.view(guest).player.candidates[1])
            next_room.submit(host, 1, "attack", "再開後の攻撃")
            next_room.submit(guest, 1, "attack", "こんにちは")
            assert next_room.status().turn == 2
            new_path, = set(tmp_path.glob("match_web_*.json")) - {path}
            next_log = read(new_path)
        finally:
            finish.set()
        pending.result(timeout=5)
    assert room.status().phase == "closed"
    assert next_room.status().turn == 2
    assert read(path) == before and read(new_path) == next_log
