"""「このポータルのアドレス」画面。

学内ネットワークのアドレス（例：192.168.10.23）は、パソコンをつなぎ直したときなどに変わることがある。
サーバーのパソコンで開くと、今のアドレスと QRコードを大きく表示し、そのまま印刷して掲示できる。
"""
import socket
import subprocess
import sys

import segno
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.shortcuts import render
from django.utils.safestring import mark_safe
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from .management_access import can_manage_accounts

LOCAL_ADDRESSES = {"127.0.0.1", "::1"}


def lan_addresses():
    """このパソコンの学内ネットワークでのアドレス（IPv4）。よく使われるものを先頭にする。"""
    found = []
    try:
        # 実際には通信しない。外へ出るときに使われるネットワークのアドレスを調べるだけ
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("10.255.255.255", 1))
        found.append(probe.getsockname()[0])
        probe.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(info[4][0])
    except OSError:
        pass
    result = []
    for address in found:
        if address not in result and not address.startswith(("127.", "169.254.", "0.")):
            result.append(address)
    return result


def wifi_names():
    """このパソコンがつながっている Wi-Fi の名前（SSID）。読み取れなければ空のリスト。

    有線LANだけでつながっている、Wi-Fi が切れている、Windows 11 で位置情報の許可がなく
    名前を読めない、Windows 以外で動いている、のいずれかのときは空になる。
    """
    if sys.platform != "win32":
        return []
    try:
        result = subprocess.run(
            ["netsh", "wlan", "show", "interfaces"], capture_output=True, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return []
    # 画面の文字コードが UTF-8 に設定されたパソコンでは netsh も UTF-8 で返すため、先に UTF-8 として読む。
    # 読めなければ Windows の画面の文字コード（日本語版は Shift_JIS）で読む。
    try:
        text = result.stdout.decode("utf-8")
    except UnicodeDecodeError:
        try:
            text = result.stdout.decode("oem", errors="replace")
        except LookupError:
            text = result.stdout.decode("cp932", errors="replace")
    names = []
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip() == "SSID" and value.strip() and value.strip() not in names:
            names.append(value.strip())
    return names


def portal_urls():
    port = settings.PORTAL_PORT
    suffix = "" if port == 80 else f":{port}"
    addresses = [f"http://{address}{suffix}/" for address in lan_addresses()]
    computer_name = socket.gethostname()
    return addresses, f"http://{computer_name}{suffix}/"


@require_safe
@never_cache
def portal_address(request):
    from_server = request.META.get("REMOTE_ADDR") in LOCAL_ADDRESSES
    if not (from_server or can_manage_accounts(request.user)):
        raise PermissionDenied
    addresses, by_name = portal_urls()
    main = addresses[0] if addresses else None
    qr = mark_safe(segno.make(main, error="m").svg_inline(scale=7, border=2)) if main else ""
    return render(request, "accounts/portal_address.html", {
        "main_url": main, "other_urls": addresses[1:], "name_url": by_name, "qr_svg": qr,
        "wifi_names": wifi_names() if main else [],
    })
