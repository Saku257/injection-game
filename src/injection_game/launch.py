"""Web版の起動時に使うURLとブラウザの処理。"""

import ipaddress
import re
import socket
import webbrowser
from threading import Thread

TUNNEL_TOKEN_ENV = "INJECTION_GAME_TUNNEL_TOKEN"
PUBLIC_URL = re.compile(r"https://(?!api\.)[a-z0-9][a-z0-9-]*\.trycloudflare\.com(?=\s|\||$)")


def http_url(host: str, port: int) -> str:
    if ":" in host:
        host = f"[{host}]"
    return f"http://{host}:{port}"


def local_url(host: str, port: int) -> str:
    return http_url({"0.0.0.0": "127.0.0.1", "::": "::1"}.get(host, host), port)


def lan_address() -> str:
    """OSが外向きの通信に選ぶIPv4アドレスを取得する。"""
    candidates = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as connection:
            # UDPのconnectで経路を選択する。パケットは送信しない。
            connection.connect(("192.0.2.1", 9))
            candidates.append(connection.getsockname()[0])
    except OSError:
        pass
    try:
        candidates.extend(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    for candidate in candidates:
        address = ipaddress.IPv4Address(candidate)
        if not address.is_loopback and not address.is_unspecified and not address.is_link_local:
            return str(address)
    raise ValueError("LAN IPを取得できません。--advertise-host で共有先のIPアドレスを指定してください。")


def share_url(host: str, port: int, advertise_host: str | None = None) -> str:
    if advertise_host:
        try:
            ipaddress.ip_address(advertise_host)
        except ValueError:
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*", advertise_host):
                raise ValueError("--advertise-host にはIPアドレスまたはホスト名を指定してください。")
        host = advertise_host
    elif host in ("0.0.0.0", "::"):
        host = lan_address()
    return http_url(host, port)


def open_browser(url: str) -> None:
    """ブラウザの終了待ちでサーバーやTunnelの起動を止めない。"""
    def launch():
        try:
            if webbrowser.open(url):
                return
        except (webbrowser.Error, OSError):
            pass
        print(f"ブラウザを自動で開けませんでした。手動で {url} を開いてください。", flush=True)

    Thread(target=launch, name="open-browser", daemon=True).start()
