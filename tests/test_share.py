import re
import sys
from contextlib import contextmanager
from queue import Queue

import pytest

from injection_game import share


def test_extracts_only_a_quick_tunnel_url():
    log = "| https://quiet-cloud-123.trycloudflare.com |"
    assert share.PUBLIC_URL.search(log).group() == "https://quiet-cloud-123.trycloudflare.com"
    assert not share.PUBLIC_URL.search("https://quiet-cloud.trycloudflare.com.example.org")
    assert not share.PUBLIC_URL.search("https://api.trycloudflare.com/tunnel")
    assert not share.PUBLIC_URL.search("https://example.org/")


def test_missing_cloudflared(monkeypatch, capsys):
    monkeypatch.setattr(share.shutil, "which", lambda *args, **kwargs: None)
    assert share.main([]) == 1
    assert "cloudflared が見つかりません" in capsys.readouterr().err


def test_reads_process_output_and_stops_process():
    command = [
        sys.executable, "-u", "-c",
        "import time; print('READY'); time.sleep(60)",
    ]
    with share._running_process(command, re.compile("READY")) as (process, matches):
        assert share._wait_for_match(process, matches, "テスト", 5) == "READY"
        assert process.poll() is None
    assert process.poll() is not None


def test_process_exit_before_start_is_an_error():
    command = [sys.executable, "-u", "-c", "raise SystemExit(3)"]
    with share._running_process(command, re.compile("READY")) as (process, matches):
        with pytest.raises(share.ShareError, match="終了コード 3"):
            share._wait_for_match(process, matches, "テスト", 5)


def test_startup_timeout_cleans_up_process():
    command = [sys.executable, "-u", "-c", "import time; time.sleep(60)"]
    with pytest.raises(share.ShareError, match="起動を"):
        with share._running_process(command, re.compile("READY")) as (process, matches):
            share._wait_for_match(process, matches, "テスト", 0.2)
    assert process.poll() is not None


def test_interrupt_cleans_up_process():
    command = [sys.executable, "-u", "-c", "import time; time.sleep(60)"]
    with pytest.raises(KeyboardInterrupt):
        with share._running_process(command, re.compile("READY")) as (process, _):
            raise KeyboardInterrupt
    assert process.poll() is not None


def test_starts_server_before_tunnel_and_stops_both(monkeypatch, capsys):
    events = []

    class Process:
        def poll(self):
            return None

    @contextmanager
    def running_process(command, pattern):
        server = command[0] == sys.executable
        name = "server" if server else "tunnel"
        events.append("start " + name)
        matches = Queue()
        if server:
            assert command[1:4] == ["-u", "-m", "injection_game.app"]
            assert command[command.index("--backend") + 1] == "luna"
            assert command[command.index("--env-file") + 1] == "custom.env"
            assert command[command.index("--seed") + 1] == "42"
            assert "--no-log" in command
            assert pattern.search("Uvicorn running on http://127.0.0.1:9000 (Press CTRL+C to quit)")
            matches.put("server ready")
        else:
            assert command[-2:] == ["--url", "http://127.0.0.1:9000"]
            matches.put("https://test-tunnel.trycloudflare.com")
        try:
            yield Process(), matches
        finally:
            events.append("stop " + name)

    wait_for_match = share._wait_for_match

    def wait(process, matches, name, timeout, **kwargs):
        events.append("ready " + ("server" if name == "ゲームサーバー" else "tunnel"))
        return wait_for_match(process, matches, name, timeout, **kwargs)

    def monitor(*args):
        events.append("monitor")
        raise KeyboardInterrupt

    monkeypatch.setattr(share, "find_cloudflared", lambda: "cloudflared")
    monkeypatch.setattr(share, "_running_process", running_process)
    monkeypatch.setattr(share, "_wait_for_match", wait)
    monkeypatch.setattr(share, "_monitor", monitor)
    assert share.main(["--backend", "luna", "--env-file", "custom.env", "--seed", "42", "--port", "9000", "--no-log"]) == 0
    assert events == ["start server", "ready server", "start tunnel", "ready tunnel",
                      "monitor", "stop tunnel", "stop server"]
    output = capsys.readouterr().out
    assert "http://127.0.0.1:9000/" in output
    assert "https://test-tunnel.trycloudflare.com/" in output
    assert "https://test-tunnel.trycloudflare.com/spectate" in output


def test_server_failure_does_not_start_tunnel(monkeypatch):
    commands = []

    class FailedProcess:
        returncode = 1

        def poll(self):
            return self.returncode

    @contextmanager
    def running_process(command, pattern):
        commands.append(command)
        yield FailedProcess(), Queue()

    monkeypatch.setattr(share, "find_cloudflared", lambda: "cloudflared")
    monkeypatch.setattr(share, "_running_process", running_process)
    assert share.main([]) == 1
    assert len(commands) == 1
    assert commands[0][0] == sys.executable


def test_server_exit_while_tunnel_starts():
    class FailedServer:
        returncode = 1

        def poll(self):
            return self.returncode

    class RunningTunnel:
        def poll(self):
            return None

    with pytest.raises(share.ShareError, match="ゲームサーバーが終了"):
        share._wait_for_match(RunningTunnel(), Queue(), "Cloudflare Tunnel", 90, server=FailedServer())
