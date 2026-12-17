"""ゲームサーバーを起動し、Cloudflare Quick Tunnelで公開する。"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import signal
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from time import monotonic, sleep

SERVER_START_TIMEOUT = 30
TUNNEL_START_TIMEOUT = 90
STOP_TIMEOUT = 5
PUBLIC_URL = re.compile(r"https://(?!api\.)[a-z0-9][a-z0-9-]*\.trycloudflare\.com(?=\s|\||$)")


class ShareError(RuntimeError):
    """公開の起動または実行に失敗した。"""


def find_cloudflared() -> str:
    executable = shutil.which("cloudflared") or shutil.which(
        "cloudflared", path=str(Path(sys.executable).parent)
    )
    if executable is None:
        raise ShareError("cloudflared が見つかりません。README の手順でインストールしてください。")
    return executable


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
def _running_process(command: list[str], pattern: re.Pattern):
    """出力を読み取りながら実行し、例外やCtrl+Cでも子プロセスを停止する。"""
    process_options = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
        if os.name == "nt" else {"start_new_session": True}
    )
    process = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", **process_options,
    )
    matches = Queue(maxsize=1)
    reader = Thread(target=_read_output, args=(process, pattern, matches), daemon=True)
    try:
        reader.start()
        yield process, matches
    finally:
        _stop_process(process)
        if reader.ident is not None:
            reader.join(timeout=STOP_TIMEOUT)
        else:
            process.stdout.close()


def _wait_for_match(process: subprocess.Popen, matches: Queue, name: str, timeout: float,
                    *, server: subprocess.Popen | None = None) -> str:
    deadline = monotonic() + timeout
    while True:
        if server is not None and server.poll() is not None:
            raise ShareError(f"ゲームサーバーが終了しました（終了コード {server.returncode}）。")
        if process.poll() is not None:
            raise ShareError(f"{name} が起動前に終了しました（終了コード {process.returncode}）。")
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise ShareError(f"{name} の起動を {timeout:g} 秒以内に確認できませんでした。")
        try:
            matched = matches.get(timeout=min(remaining, 0.2))
        except Empty:
            continue
        if process.poll() is not None:
            raise ShareError(f"{name} が起動前に終了しました（終了コード {process.returncode}）。")
        return matched


def _monitor(server: subprocess.Popen, tunnel: subprocess.Popen) -> None:
    while True:
        for process, name in ((server, "ゲームサーバー"), (tunnel, "Cloudflare Tunnel")):
            if process.poll() is not None:
                raise ShareError(f"{name} が終了しました（終了コード {process.returncode}）。")
        sleep(0.2)


def share(*, backend: str, env_file: str, seed: int | None, port: int, no_log: bool = False) -> None:
    executable = find_cloudflared()
    local_url = f"http://127.0.0.1:{port}"
    server_command = [
        sys.executable, "-u", "-m", "injection_game.app",
        "--backend", backend, "--env-file", env_file,
        "--host", "127.0.0.1", "--port", str(port),
    ]
    if seed is not None:
        server_command.extend(["--seed", str(seed)])
    if no_log:
        server_command.append("--no-log")
    tunnel_command = [executable, "tunnel", "--no-autoupdate", "--url", local_url]

    # 自分で起動したUvicornの待受開始を確認してから公開する。
    # ポートが他のアプリに使われている場合は、そちらを公開せずに終了する。
    server_ready = re.compile(r"Uvicorn running on " + re.escape(local_url) + r"(?=\s|$)")
    with _running_process(server_command, server_ready) as (server, server_matches):
        _wait_for_match(server, server_matches, "ゲームサーバー", SERVER_START_TIMEOUT)
        print(f"ホスト用URL: {local_url}/", flush=True)
        with _running_process(tunnel_command, PUBLIC_URL) as (tunnel, tunnel_matches):
            public_url = _wait_for_match(tunnel, tunnel_matches, "Cloudflare Tunnel", TUNNEL_START_TIMEOUT,
                                         server=server)
            print("\n公開URLが発行されました。DNSの反映に時間がかかる場合があります。", flush=True)
            print(f"ホスト用   {local_url}/", flush=True)
            print(f"対戦者用   {public_url}/", flush=True)
            print(f"観戦者用   {public_url}/spectate", flush=True)
            print("Ctrl+C で終了\n", flush=True)
            _monitor(server, tunnel)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cloudflare Tunnelで対戦サーバーを公開する")
    parser.add_argument("--backend", choices=["dummy-free", "luna"], default="dummy-free")
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--seed", type=int)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-log", action="store_true", help="対戦ログを保存しない")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("--port は 1 から 65535 の間で指定してください。")

    try:
        share(backend=args.backend, env_file=args.env_file, seed=args.seed, port=args.port, no_log=args.no_log)
    except KeyboardInterrupt:
        print("\n公開を終了しました。", flush=True)
        return 0
    except (ShareError, OSError) as error:
        print(f"公開処理に失敗しました: {error}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
