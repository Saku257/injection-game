import sys

from injection_game import process_control


def test_supervisor_stops_unresponsive_server_after_quit(monkeypatch):
    monkeypatch.setattr(process_control, "QUIT_STOP_TIMEOUT", 0.1)
    command = [sys.executable, "-c", "import os, pathlib, time; "
               "pathlib.Path(os.environ['INJECTION_GAME_QUIT_FILE']).touch(); time.sleep(60)"]
    assert process_control.supervise_server(command) == 0


def test_supervisor_passes_through_unexpected_child_exit():
    assert process_control.supervise_server([sys.executable, "-c", "raise SystemExit(3)"]) == 3
