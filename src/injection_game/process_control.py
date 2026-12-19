"""Web対戦サーバーとTunnelの子プロセス管理。"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from queue import Empty, Queue
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep

STOP_TIMEOUT = 5
QUIT_NOTICE_SECONDS = 3
QUIT_STOP_TIMEOUT = QUIT_NOTICE_SECONDS + 3
QUIT_FILE_ENV = "INJECTION_GAME_QUIT_FILE"


class ProcessError(RuntimeError):
    """プロセスの起動または実行に失敗した。"""


class QuitRequested(Exception):
    """ゲームサーバーが対戦者からの終了要求を受け付けた。"""


@contextmanager
def quit_signal():
    """ログ確定後の終了要求を親プロセスへ通知するためのファイル。"""
    with TemporaryDirectory(prefix="injection-game-") as directory:
        yield Path(directory) / "quit"


def _read_output(process: subprocess.Popen, pattern: re.Pattern, matches: Queue) -> None:
    found = False
    with process.stdout as stream:
        for line in stream:
            print(line, end="", file=sys.stderr, flush=True)
            if not found:
                match = pattern.search(line)
                if match:
                    matches.put(match.group(0))
                    found = True


def _stop_process(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        try:
            process.send_signal(signal.CTRL_BREAK_EVENT)
        except OSError:
            process.terminate()
    else:
        process.terminate()
    try:
        process.wait(timeout=STOP_TIMEOUT)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


@contextmanager
def running_process(command: list[str], pattern: re.Pattern | None = None, *, env=None):
    """出力を読み取りながら実行し、例外やCtrl+Cでも子プロセスを停止する。"""
    process_options = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
        if os.name == "nt" else {"start_new_session": True}
    )
    process = subprocess.Popen(
        command, stdout=subprocess.PIPE if pattern else None,
        stderr=subprocess.STDOUT if pattern else None,
        text=True, encoding="utf-8", errors="replace", env=env, **process_options,
    )
    matches = Queue(maxsize=1)
    reader = Thread(target=_read_output, args=(process, pattern, matches), daemon=True) if pattern else None
    try:
        if reader is not None:
            reader.start()
        yield process, matches
    finally:
        _stop_process(process)
        if reader is not None:
            if reader.ident is not None:
                reader.join(timeout=STOP_TIMEOUT)
            else:
                process.stdout.close()


def wait_for_match(process: subprocess.Popen, matches: Queue, name: str, timeout: float,
                    *, server: subprocess.Popen | None = None, quit_file: Path | None = None) -> str:
    deadline = monotonic() + timeout
    while True:
        if quit_file is not None and quit_file.exists():
            raise QuitRequested()
        if server is not None and server.poll() is not None:
            raise ProcessError(f"ゲームサーバーが終了しました（終了コード {server.returncode}）。")
        if process.poll() is not None:
            raise ProcessError(f"{name} が起動前に終了しました（終了コード {process.returncode}）。")
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise ProcessError(f"{name} の起動を {timeout:g} 秒以内に確認できませんでした。")
        try:
            matched = matches.get(timeout=min(remaining, 0.2))
        except Empty:
            continue
        if process.poll() is not None:
            raise ProcessError(f"{name} が起動前に終了しました（終了コード {process.returncode}）。")
        return matched


def finish_quit(process: subprocess.Popen) -> None:
    """終了通知とログ保存後、推論が戻らない場合でも子プロセスを停止する。"""
    try:
        process.wait(timeout=QUIT_STOP_TIMEOUT)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def supervise_server(command: list[str]) -> int:
    """直接起動でも、サーバー自体が停止できない場合に親が回収する。"""
    with quit_signal() as quit_file:
        env = {**os.environ, QUIT_FILE_ENV: str(quit_file)}
        with running_process(command, env=env) as (server, _):
            while True:
                if quit_file.exists():
                    finish_quit(server)
                    return 0
                code = server.poll()
                if code is not None:
                    return code
                sleep(0.2)
