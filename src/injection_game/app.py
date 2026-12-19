"""FastAPIで2人対戦のHTTP APIを提供する。"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from secrets import compare_digest
from threading import Event, Thread
from time import monotonic
from typing import Literal

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .free_guard import DummyFreeGuard, FreeGuard
from .guard import load_dotenv
from .launch import PUBLIC_URL, TUNNEL_TOKEN_ENV, local_url, open_browser, share_url
from .match_log import MatchLog, web_log_path
from .process_control import QUIT_FILE_ENV, QUIT_NOTICE_SECONDS, supervise_server
from .room import MAX_DRAFT_CHARS, Room, RoomInputError, UnknownPlayer
from .views import player_payload, spectator_payload

TICK_SECONDS = 0.2
SHUTDOWN_GRACE_SECONDS = 2
MODEL_REQUEST_TIMEOUT_SECONDS = 120
WEB_DIR = Path(__file__).resolve().parent / "web"
logger = logging.getLogger(__name__)


class SetupRequest(BaseModel):
    secret: str
    defense: str | None = None


class ActionRequest(BaseModel):
    turn: int = Field(gt=0)
    kind: Literal["attack", "defend", "guess"]
    text: str


class DraftRequest(BaseModel):
    turn: int | None = Field(gt=0)
    kind: Literal["none", "attack", "defend", "guess"]
    text: str = Field(max_length=MAX_DRAFT_CHARS)
    revision: int = Field(ge=0)


class TunnelURLRequest(BaseModel):
    url: str


def _run_ticks(room: Room, stop: Event) -> None:
    while not stop.wait(TICK_SECONDS):
        try:
            room.tick()
        except Exception:
            logger.exception("ターンの定期処理に失敗しました")


def create_app(room: Room | None = None, *, shared_url: str | None = None,
               tunnel_token: str | None = None, quit_file: Path | None = None) -> FastAPI:
    if room is None:
        room = Room(DummyFreeGuard(), match_log=MatchLog(web_log_path(), "dummy-free"))

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        stop = Event()
        worker = Thread(target=_run_ticks, args=(room, stop), name="room-tick")
        worker.start()
        try:
            yield
        finally:
            stop.set()
            await asyncio.to_thread(room.finalize_log)
            await asyncio.to_thread(worker.join)

    app = FastAPI(title="インジェクションゲーム", lifespan=lifespan)
    app.state.quit_requested_at = None
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
    bearer = HTTPBearer(auto_error=False)

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/spectate", include_in_schema=False)
    def spectator_page():
        return FileResponse(WEB_DIR / "spectate.html", headers={"Cache-Control": "no-cache"})

    def player_token(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str:
        if credentials is None or credentials.scheme.lower() != "bearer":
            raise UnknownPlayer("参加トークンが必要です")
        return credentials.credentials

    def player_state(token: str) -> dict:
        view = room.view(token)
        payload = player_payload(view)
        url = shared_url
        if view.is_host and (url is not None or tunnel_token is not None):
            payload["sharing"] = {
                "client_url": f"{url}/" if url else None,
                "spectator_url": f"{url}/spectate" if url else None,
            }
        return payload

    @app.middleware("http")
    async def no_cache(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RoomInputError)
    async def input_error(_request: Request, error: RoomInputError):
        status = 401 if isinstance(error, UnknownPlayer) else 400
        headers = {"Cache-Control": "no-store"}
        if status == 401:
            headers["WWW-Authenticate"] = "Bearer"
        return JSONResponse(status_code=status, content={"detail": str(error)}, headers=headers)

    @app.exception_handler(Exception)
    async def processing_error(_request: Request, error: Exception):
        logger.error("対戦処理中にエラーが発生しました", exc_info=error)
        return JSONResponse(status_code=500, content={"detail": "対戦処理中にエラーが発生しました"},
                            headers={"Cache-Control": "no-store"})

    @app.get("/api/status")
    def status():
        return asdict(room.status())

    @app.post("/api/join", status_code=201)
    def join():
        try:
            return {"token": room.join()}
        except RoomInputError as error:
            return JSONResponse(status_code=409, content={"detail": str(error)})

    @app.post("/api/setup")
    def setup(body: SetupRequest, token: str = Depends(player_token)):
        room.setup(token, body.secret, body.defense)
        return player_state(token)

    @app.get("/api/state")
    def state(token: str = Depends(player_token)):
        return player_state(token)

    @app.post("/api/action")
    def action(body: ActionRequest, token: str = Depends(player_token)):
        room.submit(token, body.turn, body.kind, body.text)
        return player_state(token)

    @app.post("/api/draft")
    def draft(body: DraftRequest, token: str = Depends(player_token)):
        revision = room.update_draft(token, body.turn, body.kind, body.text, body.revision)
        return {"revision": revision}

    @app.post("/api/quit")
    def quit_game(token: str = Depends(player_token)):
        if room.quit(token):
            app.state.quit_requested_at = monotonic()
            if quit_file is not None:
                quit_file.touch()
            print("ゲーム終了要求を受け付けました。", flush=True)
        return player_state(token)

    if tunnel_token is not None:
        @app.post("/api/internal/tunnel-url", include_in_schema=False)
        def set_tunnel_url(body: TunnelURLRequest, token: str = Depends(player_token)):
            nonlocal shared_url
            if not compare_digest(token.encode(), tunnel_token.encode()):
                raise HTTPException(status_code=403, detail="管理用トークンが無効です")
            if not PUBLIC_URL.fullmatch(body.url):
                raise HTTPException(status_code=400, detail="公開URLが無効です")
            shared_url = body.url
            return {"ok": True}

    @app.get("/api/spectate")
    def spectate():
        return spectator_payload(room.spectate())

    return app


app = create_app()


class GameServer(uvicorn.Server):
    def __init__(self, config: uvicorn.Config, browser_url: str | None):
        super().__init__(config)
        self.browser_url = browser_url

    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if self.started and not self.should_exit and self.browser_url:
            open_browser(self.browser_url)

    async def on_tick(self, counter):
        requested_at = self.config.app.state.quit_requested_at
        if requested_at is not None and monotonic() - requested_at >= QUIT_NOTICE_SECONDS:
            self.should_exit = True
        return await super().on_tick(counter)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="インジェクションゲームの対戦サーバー")
    parser.add_argument("--backend", choices=["dummy-free", "luna"], default="dummy-free")
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--seed", type=int)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-log", action="store_true", help="対戦ログを保存しない")
    parser.add_argument("--no-browser", action="store_true", help="ブラウザを自動で開かない")
    parser.add_argument("--advertise-host", help="共有URLに使うIPアドレスまたはホスト名")
    argv = sys.argv[1:] if argv is None else argv
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("--port は 1 から 65535 の間で指定してください。")

    quit_file = os.environ.pop(QUIT_FILE_ENV, None)
    if quit_file is None:
        try:
            return supervise_server([sys.executable, "-u", "-m", "injection_game.app", *argv])
        except KeyboardInterrupt:
            print("\nゲームを終了しました。", flush=True)
            return 0
        except OSError as error:
            logger.error("ゲームサーバーを起動できませんでした: %s", error)
            return 1

    tunnel_token = os.environ.pop(TUNNEL_TOKEN_ENV, None)
    host_url = local_url(args.host, args.port) + "/"
    try:
        shared_url = None if tunnel_token else share_url(args.host, args.port, args.advertise_host)
    except ValueError as error:
        parser.error(str(error))

    if args.backend == "luna":
        load_dotenv(args.env_file)
        guard = FreeGuard(seed=args.seed, request_timeout=MODEL_REQUEST_TIMEOUT_SECONDS)
    else:
        guard = DummyFreeGuard(seed=args.seed)
    match_log = None if args.no_log else MatchLog(web_log_path(), args.backend, args.seed)
    if match_log is not None:
        print(f"対戦ログの保存先: {match_log.path}", flush=True)
    room = Room(guard, seed=args.seed, match_log=match_log)
    print(f"ホスト用URL: {host_url}", flush=True)
    if shared_url:
        print(f"対戦者用URL: {shared_url}/\n観戦者用URL: {shared_url}/spectate", flush=True)
    config = uvicorn.Config(create_app(room, shared_url=shared_url, tunnel_token=tunnel_token,
                                      quit_file=Path(quit_file)),
                            host=args.host, port=args.port, workers=1,
                            timeout_graceful_shutdown=SHUTDOWN_GRACE_SECONDS)
    server = GameServer(config, None if args.no_browser or tunnel_token else host_url)
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    if not server.started:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
