import asyncio

import pytest
import uvicorn
from fastapi.testclient import TestClient

from injection_game import app, launch
from injection_game.process_control import QUIT_FILE_ENV


def test_direct_urls(monkeypatch):
    monkeypatch.setattr(launch, "lan_address", lambda: "192.168.10.20")
    assert launch.local_url("0.0.0.0", 9000) == "http://127.0.0.1:9000"
    assert launch.share_url("127.0.0.1", 9000) == "http://127.0.0.1:9000"
    assert launch.share_url("0.0.0.0", 9000) == "http://192.168.10.20:9000"
    assert launch.share_url("0.0.0.0", 9000, "192.168.20.30") == "http://192.168.20.30:9000"
    assert launch.share_url("2001:db8::1", 9000) == "http://[2001:db8::1]:9000"
    with pytest.raises(ValueError):
        launch.share_url("0.0.0.0", 9000, "http://example.com")


@pytest.mark.parametrize("started, browser_url, expected", [
    (True, "http://127.0.0.1:9000/", ["http://127.0.0.1:9000/"]),
    (False, "http://127.0.0.1:9000/", []),
    (True, None, []),
])
def test_browser_opens_after_server_start(monkeypatch, started, browser_url, expected):
    events = []

    async def startup(server, sockets=None):
        server.started = started
        events.append("startup")

    monkeypatch.setattr(uvicorn.Server, "startup", startup)
    monkeypatch.setattr(app, "open_browser", events.append)
    server = app.GameServer(uvicorn.Config(app.create_app()), browser_url)
    asyncio.run(server.startup())
    assert events == ["startup", *expected]


def test_solo_launch(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv(QUIT_FILE_ENV, str(tmp_path / "quit"))
    monkeypatch.delenv(launch.TUNNEL_TOKEN_ENV, raising=False)

    def run(server):
        assert server.browser_url == "http://127.0.0.1:8000/"
        with TestClient(server.config.app) as client:
            token = client.post("/api/join").json()["token"]
            view = client.get("/api/state", headers={"Authorization": f"Bearer {token}"}).json()
            assert view["status"]["phase"] == "selecting_cpu"
            assert view["solo"] and view["cpu_model"] is None
            assert "sharing" not in view
        server.started = True

    monkeypatch.setattr(app.GameServer, "run", run)
    assert app.main(["--solo", "--backend", "dummy-free", "--no-log"]) == 0
    output = capsys.readouterr().out
    assert "ホスト用URL: http://127.0.0.1:8000/" in output
    assert "対戦者用URL" not in output
    assert "観戦者用URL" not in output
