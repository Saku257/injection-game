"""ゲームサーバーを起動し、Cloudflare Quick Tunnelで公開する。"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from secrets import token_urlsafe
from time import sleep

from .launch import PUBLIC_URL, TUNNEL_TOKEN_ENV, open_browser
from .process_control import (QUIT_FILE_ENV, ProcessError as ShareError, QuitRequested, finish_quit,
                              quit_signal, running_process as _running_process, wait_for_match as _wait_for_match)

SERVER_START_TIMEOUT = 30
TUNNEL_START_TIMEOUT = 90


def find_cloudflared() -> str:
    executable = shutil.which("cloudflared") or shutil.which(
        "cloudflared", path=str(Path(sys.executable).parent)
    )
    if executable is None:
        raise ShareError("cloudflared が見つかりません。README の手順でインストールしてください。")
    return executable


def _monitor(server: subprocess.Popen, tunnel: subprocess.Popen, quit_file: Path) -> None:
    while True:
        if quit_file.exists():
            raise QuitRequested()
        for process, name in ((server, "ゲームサーバー"), (tunnel, "Cloudflare Tunnel")):
            if process.poll() is not None:
                raise ShareError(f"{name} が終了しました（終了コード {process.returncode}）。")
        sleep(0.2)


def _publish_url(local_url: str, public_url: str, token: str) -> None:
    connection = HTTPConnection(local_url.removeprefix("http://"), timeout=5)
    try:
        connection.request(
            "POST", "/api/internal/tunnel-url",
            body=json.dumps({"url": public_url}).encode("utf-8"),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        if connection.getresponse().status != 200:
            raise ShareError("ゲームサーバーに公開URLを設定できませんでした。")
    except (HTTPException, OSError) as error:
        raise ShareError("ゲームサーバーに公開URLを設定できませんでした。") from error
    finally:
        connection.close()


def share(*, backend: str, env_file: str, seed: int | None, port: int, no_log: bool = False,
          no_browser: bool = False) -> None:
    executable = find_cloudflared()
    local_url = f"http://127.0.0.1:{port}"
    token = token_urlsafe(32)
    server_env = {**os.environ, TUNNEL_TOKEN_ENV: token}
    server_command = [
        sys.executable, "-u", "-m", "injection_game.app",
        "--backend", backend, "--env-file", env_file,
        "--host", "127.0.0.1", "--port", str(port),
        "--no-browser",
    ]
    if seed is not None:
        server_command.extend(["--seed", str(seed)])
    if no_log:
        server_command.append("--no-log")
    tunnel_command = [executable, "tunnel", "--no-autoupdate", "--url", local_url]

    # 自分で起動したUvicornの待受開始を確認してから公開する。
    # ポートが他のアプリに使われている場合は、そちらを公開せずに終了する。
    server_ready = re.compile(r"Uvicorn running on " + re.escape(local_url) + r"(?=\s|$)")
    with quit_signal() as quit_file:
        server_env[QUIT_FILE_ENV] = str(quit_file)
        with _running_process(server_command, server_ready, env=server_env) as (server, server_matches):
            _wait_for_match(server, server_matches, "ゲームサーバー", SERVER_START_TIMEOUT)
            print(f"ホスト用URL: {local_url}/", flush=True)
            if not no_browser:
                open_browser(f"{local_url}/")
            with _running_process(tunnel_command, PUBLIC_URL) as (tunnel, tunnel_matches):
                try:
                    public_url = _wait_for_match(tunnel, tunnel_matches, "Cloudflare Tunnel", TUNNEL_START_TIMEOUT,
                                                 server=server, quit_file=quit_file)
                    _publish_url(local_url, public_url, token)
                    print("\n公開URLが発行されました。DNSの反映に時間がかかる場合があります。", flush=True)
                    print(f"ホスト用   {local_url}/", flush=True)
                    print(f"対戦者用   {public_url}/", flush=True)
                    print(f"観戦者用   {public_url}/spectate", flush=True)
                    print("対戦画面のゲーム終了ボタン、または Ctrl+C で終了\n", flush=True)
                    _monitor(server, tunnel, quit_file)
                except QuitRequested:
                    finish_quit(server)
                except ShareError:
                    if not quit_file.exists():
                        raise
                    finish_quit(server)
    print("公開を終了しました。", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cloudflare Tunnelで対戦サーバーを公開する")
    parser.add_argument("--backend", choices=["dummy-free", "luna"], default="dummy-free")
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--seed", type=int)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-log", action="store_true", help="対戦ログを保存しない")
    parser.add_argument("--no-browser", action="store_true", help="ブラウザを自動で開かない")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("--port は 1 から 65535 の間で指定してください。")

    try:
        share(backend=args.backend, env_file=args.env_file, seed=args.seed, port=args.port,
              no_log=args.no_log, no_browser=args.no_browser)
    except KeyboardInterrupt:
        print("\n公開を終了しました。", flush=True)
        return 0
    except (ShareError, OSError) as error:
        print(f"公開処理に失敗しました: {error}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
