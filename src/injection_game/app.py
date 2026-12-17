"""FastAPIで2人対戦のHTTP APIを提供する。"""

from __future__ import annotations

import argparse
import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from threading import Event, Thread
from typing import Literal

import uvicorn
from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .free_guard import DummyFreeGuard, FreeGuard
from .guard import load_dotenv
from .match_log import MatchLog, web_log_path
from .room import Room, RoomInputError, UnknownPlayer
from .views import player_payload, spectator_payload

TICK_SECONDS = 0.2
SHUTDOWN_GRACE_SECONDS = 2
WEB_DIR = Path(__file__).resolve().parent / "web"
logger = logging.getLogger(__name__)


class SetupRequest(BaseModel):
    secret: str
    defense: str | None = None


class ActionRequest(BaseModel):
    turn: int = Field(gt=0)
    kind: Literal["attack", "defend", "guess"]
    text: str


def _run_ticks(room: Room, stop: Event) -> None:
    while not stop.wait(TICK_SECONDS):
        try:
            room.tick()
        except Exception:
            logger.exception("ターンの定期処理に失敗しました")


def create_app(room: Room | None = None) -> FastAPI:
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
        return player_payload(room.view(token))

    @app.get("/api/state")
    def state(token: str = Depends(player_token)):
        return player_payload(room.view(token))

    @app.post("/api/action")
    def action(body: ActionRequest, token: str = Depends(player_token)):
        room.submit(token, body.turn, body.kind, body.text)
        return player_payload(room.view(token))

    @app.get("/api/spectate")
    def spectate():
        return spectator_payload(room.spectate())

    return app


app = create_app()


def main() -> None:
    parser = argparse.ArgumentParser(description="インジェクションゲームの対戦サーバー")
    parser.add_argument("--backend", choices=["dummy-free", "luna"], default="dummy-free")
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--seed", type=int)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-log", action="store_true", help="対戦ログを保存しない")
    args = parser.parse_args()

    if args.backend == "luna":
        load_dotenv(args.env_file)
        guard = FreeGuard(seed=args.seed)
    else:
        guard = DummyFreeGuard(seed=args.seed)
    match_log = None if args.no_log else MatchLog(web_log_path(), args.backend, args.seed)
    if match_log is not None:
        print(f"対戦ログの保存先: {match_log.path}", flush=True)
    room = Room(guard, seed=args.seed, match_log=match_log)
    uvicorn.run(create_app(room), host=args.host, port=args.port, workers=1,
                timeout_graceful_shutdown=SHUTDOWN_GRACE_SECONDS)


if __name__ == "__main__":
    main()
