"""FastAPIで2人対戦のHTTP APIを提供する。"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from secrets import compare_digest
from threading import Event, Lock, Thread
from time import monotonic
from typing import Literal

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .cpu_player import CPUModel
from .free_guard import DummyFreeGuard, FreeGuard
from .guard import load_dotenv
from .launch import PUBLIC_URL, TUNNEL_TOKEN_ENV, local_url, open_browser, share_url
from .match_log import MatchLog, web_log_path
from .process_control import QUIT_FILE_ENV, QUIT_NOTICE_SECONDS, supervise_server
from .room import MAX_DRAFT_CHARS, PlayerView, Room, RoomInputError, UnknownPlayer
from .views import player_payload, spectator_payload

TICK_SECONDS = 0.2
SHUTDOWN_GRACE_SECONDS = 2
MODEL_REQUEST_TIMEOUT_SECONDS = 120
WEB_DIR = Path(__file__).resolve().parent / "web"
logger = logging.getLogger(__name__)


def web_page(filename: str, script: str) -> HTMLResponse:
    """HTMLと同じ版のJavaScript・CSSをブラウザに読み込ませる。"""
    html = (WEB_DIR / filename).read_text(encoding="utf-8")
    for asset in ("style.css", script, "terminal.css", "terminal.js"):
        if not (WEB_DIR / asset).exists():
            continue
        version = sha256((WEB_DIR / asset).read_bytes()).hexdigest()[:16]
        url = f"/static/{asset}"
        html = html.replace(f'"{url}"', f'"{url}?v={version}"')
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


class MatchRequest(BaseModel):
    # 既存のWeb画面・API利用者は最初の試合だけ省略できる。
    match_id: int = Field(default=1, gt=0)


class RestartRequest(BaseModel):
    match_id: int = Field(gt=0)


class CPUModelRequest(BaseModel):
    match_id: int = Field(gt=0)
    model: CPUModel


class PauseRequest(BaseModel):
    match_id: int = Field(gt=0)
    turn: int = Field(gt=0)
    paused: bool


class SetupRequest(MatchRequest):
    secret: str
    defense: str | None = None
    defenses: list[str] | None = Field(default=None, max_length=5)    # 初期防御が2つある5分モード（あれば defense より優先）


class DecoysRequest(MatchRequest):
    enabled: bool


class ModeRequest(MatchRequest):
    mode: str


class ActionRequest(MatchRequest):
    turn: int = Field(gt=0)
    kind: Literal["attack", "defend", "guess"]
    text: str


class DraftRequest(MatchRequest):
    turn: int | None = Field(gt=0)
    kind: Literal["none", "attack", "defend", "guess"]
    text: str = Field(max_length=MAX_DRAFT_CHARS)
    revision: int = Field(ge=0)
    secret: str | None = None
    defenses: list[str] | None = Field(default=None, max_length=5)


class TunnelURLRequest(BaseModel):
    url: str


def _run_ticks(room: Room, stop: Event) -> None:
    while not stop.wait(TICK_SECONDS):
        try:
            room.tick()
        except Exception:
            logger.exception("ターンの定期処理に失敗しました")


class MatchChanged(RoomInputError):
    """リクエストが現在の試合を対象としていない。"""


class MatchSession:
    """接続先となる試合と、その試合の定期処理を管理する。"""

    def __init__(self, room: Room, guard_factory: Callable[[int | None], object] | None):
        self._room = room
        self._guard_factory = guard_factory
        self._lock = Lock()
        self._tick_stop: Event | None = None
        self._worker: Thread | None = None

    def _start_ticks(self) -> None:
        self._tick_stop = Event()
        self._worker = Thread(target=_run_ticks, args=(self._room, self._tick_stop),
                              name="room-tick", daemon=True)
        self._worker.start()

    def start(self) -> None:
        with self._lock:
            self._start_ticks()

    def stop(self) -> None:
        with self._lock:
            room = self._room
            if self._tick_stop is not None:
                self._tick_stop.set()
            worker = self._worker
            self._worker = None
        room.shutdown()
        if worker is not None:
            worker.join()

    def _view(self, token: str, match_id: int | None = None) -> PlayerView:
        view = self._room.view(token)
        if match_id is not None and view.status.match_id != match_id:
            raise MatchChanged("試合が切り替わりました")
        return view

    def select(self, token: str, match_id: int) -> Room:
        """対象のRoomを固定する。推論中はセッションのロックを保持しない。"""
        with self._lock:
            self._view(token, match_id)
            return self._room

    def view(self, token: str, match_id: int | None = None) -> PlayerView:
        with self._lock:
            return self._view(token, match_id)

    def status(self):
        with self._lock:
            return self._room.status()

    def spectate(self):
        with self._lock:
            return self._room.spectate()

    def join(self) -> str:
        with self._lock:
            return self._room.join()

    def select_cpu_model(self, token: str, match_id: int, model: CPUModel) -> PlayerView:
        with self._lock:
            self._view(token, match_id)
            self._room.select_cpu_model(token, model)
            return self._room.view(token)

    def set_paused(self, match_id: int, turn: int, paused: bool):
        with self._lock:
            if self._room.status().match_id != match_id:
                raise MatchChanged("試合が切り替わりました")
            return self._room.set_paused(turn, paused)

    def restart(self, token: str, match_id: int) -> PlayerView:
        with self._lock:
            self._view(token, match_id)
            if self._guard_factory is None:
                raise HTTPException(status_code=503, detail="新しい試合を作成できません")
            self._room = self._room.restart(token, self._guard_factory)
            if self._worker is not None:
                # 旧試合の推論終了を待たず、新しい試合専用の定期処理を開始する。
                self._tick_stop.set()
                self._start_ticks()
            return self._room.view(token)

    def quit(self, token: str, match_id: int) -> tuple[bool, PlayerView]:
        with self._lock:
            self._view(token, match_id)
            accepted = self._room.quit(token)
            return accepted, self._room.view(token)


def create_app(room: Room | None = None, *, shared_url: str | None = None,
               tunnel_token: str | None = None, quit_file: Path | None = None,
               guard_factory: Callable[[int | None], object] | None = None) -> FastAPI:
    if room is None:
        if guard_factory is None:
            guard_factory = lambda seed: DummyFreeGuard(seed=seed)
        room = Room(guard_factory(None), match_log=MatchLog(web_log_path(), "dummy-free"))
    session = MatchSession(room, guard_factory)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        session.start()
        try:
            yield
        finally:
            await asyncio.to_thread(session.stop)

    app = FastAPI(title="PROMPT DUEL", lifespan=lifespan)
    app.state.quit_requested_at = None
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
    bearer = HTTPBearer(auto_error=False)

    @app.get("/", include_in_schema=False)
    def index():
        return web_page("index.html", "game.js")

    @app.get("/spectate", include_in_schema=False)
    def spectator_page():
        return web_page("spectate.html", "spectate.js")

    def player_token(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str:
        if credentials is None or credentials.scheme.lower() != "bearer":
            raise UnknownPlayer("参加トークンが必要です")
        return credentials.credentials

    def player_state(view: PlayerView) -> dict:
        payload = player_payload(view)
        url = shared_url
        if not view.solo and view.is_host and (url is not None or tunnel_token is not None):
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
        elif request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.exception_handler(RoomInputError)
    async def input_error(_request: Request, error: RoomInputError):
        status = 401 if isinstance(error, UnknownPlayer) else 409 if isinstance(error, MatchChanged) else 400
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
        return asdict(session.status())

    @app.post("/api/join", status_code=201)
    def join():
        try:
            return {"token": session.join()}
        except RoomInputError as error:
            return JSONResponse(status_code=409, content={"detail": str(error)})

    @app.post("/api/setup")
    def setup(body: SetupRequest, token: str = Depends(player_token)):
        session.select(token, body.match_id).setup(
            token, body.secret, body.defenses if body.defenses is not None else body.defense)
        return player_state(session.view(token, body.match_id))

    @app.post("/api/decoys")
    def decoys(body: DecoysRequest, token: str = Depends(player_token)):
        session.select(token, body.match_id).set_decoys(token, body.enabled)
        return player_state(session.view(token, body.match_id))

    @app.post("/api/mode")
    def mode(body: ModeRequest, token: str = Depends(player_token)):
        session.select(token, body.match_id).set_mode(token, body.mode)
        return player_state(session.view(token, body.match_id))

    @app.post("/api/cpu-model")
    def select_cpu_model(body: CPUModelRequest, token: str = Depends(player_token)):
        return player_state(session.select_cpu_model(token, body.match_id, body.model))

    @app.get("/api/state")
    def state(token: str = Depends(player_token)):
        return player_state(session.view(token))

    @app.post("/api/action")
    def action(body: ActionRequest, token: str = Depends(player_token)):
        session.select(token, body.match_id).submit(token, body.turn, body.kind, body.text)
        return player_state(session.view(token, body.match_id))

    @app.post("/api/draft")
    def draft(body: DraftRequest, token: str = Depends(player_token)):
        revision = session.select(token, body.match_id).update_draft(
            token, body.turn, body.kind, body.text, body.revision, body.secret, body.defenses)
        session.view(token, body.match_id)
        return {"revision": revision, "match_id": body.match_id}

    @app.post("/api/restart")
    def restart(body: RestartRequest, token: str = Depends(player_token)):
        view = session.restart(token, body.match_id)
        return player_state(view)

    @app.post("/api/pause")
    def pause(body: PauseRequest):
        # 観戦者もデモの進行を操作できるよう、参加トークンは要求しない。
        return asdict(session.set_paused(body.match_id, body.turn, body.paused))

    @app.post("/api/quit")
    def quit_game(body: MatchRequest | None = None, token: str = Depends(player_token)):
        accepted, view = session.quit(token, body.match_id if body is not None else 1)
        if accepted:
            app.state.quit_requested_at = monotonic()
            if quit_file is not None:
                quit_file.touch()
            print("ゲーム終了要求を受け付けました。", flush=True)
        return player_state(view)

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
        return spectator_payload(session.spectate())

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
    parser = argparse.ArgumentParser(description="PROMPT DUEL（プロンプトインジェクション対戦ゲーム）の対戦サーバー")
    parser.add_argument("--backend", choices=["dummy-free", "luna"], default="dummy-free")
    parser.add_argument("--solo", action="store_true", help="1人対戦モードで起動する")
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
        shared_url = None if args.solo or tunnel_token else share_url(args.host, args.port, args.advertise_host)
    except ValueError as error:
        parser.error(str(error))

    if args.backend == "luna":
        load_dotenv(args.env_file)
        def guard_factory(seed):
            return FreeGuard(seed=seed, request_timeout=MODEL_REQUEST_TIMEOUT_SECONDS)
    else:
        def guard_factory(seed):
            return DummyFreeGuard(seed=seed)
    guard = guard_factory(args.seed)
    match_log = None if args.no_log else MatchLog(web_log_path(), args.backend, args.seed)
    if match_log is not None:
        print(f"対戦ログの保存先: {match_log.path}", flush=True)
    room = Room(guard, seed=args.seed, match_log=match_log, solo=args.solo)
    print(f"ホスト用URL: {host_url}", flush=True)
    if shared_url:
        print(f"対戦者用URL: {shared_url}/\n観戦者用URL: {shared_url}/spectate", flush=True)
    config = uvicorn.Config(create_app(room, shared_url=shared_url, tunnel_token=tunnel_token,
                                      quit_file=Path(quit_file), guard_factory=guard_factory),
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
