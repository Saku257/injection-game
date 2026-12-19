import asyncio

import pytest
import uvicorn

from injection_game import app, launch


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
