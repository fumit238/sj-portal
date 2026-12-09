"""ポータル本体の更新：GitHub に出た新しい版の確認と、更新の受付。

流れ（よくある Windows のアプリと同じ）
1. 開発者が GitHub に「リリース」を出す（windows/release.py）。リリースには
   SJPortal-<版>.zip と、その SHA-256（SJPortal-<版>.zip.sha256）を付ける。
2. サーバーのパソコンが1時間ごとの処理（windows/deadline.ps1）で、6時間に1回 新しい版を確かめ、
   結果を <データ>/update/latest.json に書く。画面を開くたびに GitHub へ問い合わせることはしない。
3. 職員がホームの案内から「ポータルの更新」を開き、「更新する」を押すと、
   <データ>/update/request.json に「どの版に、どのファイルで」を書き、
   Windows のタスク「SJ業務ポータル_更新」（windows/update.ps1）を起動する。
4. update.ps1 がダウンロード・SHA-256 の確認・バックアップ・入れ替えを行い、
   進み具合を <データ>/update/progress.json に書く。失敗したら元の版とデータに戻す。

リポジトリが非公開のときは、.env の PORTAL_UPDATE_TOKEN に読み取り専用のトークンを書く。
"""

import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime


UPDATE_TASK = "SJ業務ポータル_更新"
CHECK_INTERVAL = timedelta(hours=6)
RUNNING_STATES = {"queued", "downloading", "verifying", "installing", "rolling_back"}
# 更新の途中で止まったまま（パソコンの電源が切れたなど）の場合に、ずっと「更新中」にしない
RUNNING_LIMIT = timedelta(hours=1)
USER_AGENT = "SJ-Portal-Updater"


class UpdateError(Exception):
    """利用者に見せる文で、確認・更新ができなかった理由を表す。"""


def state_dir():
    return settings.DATA_DIR / "update"


def _read_json(name):
    path = state_dir() / name
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def _write_json(name, value):
    folder = state_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def parse_version(text):
    match = re.fullmatch(r"v?(\d+(?:\.\d+){0,3})", (text or "").strip())
    return tuple(int(part) for part in match.group(1).split(".")) if match else None


def is_newer(candidate, current):
    new, old = parse_version(candidate), parse_version(current)
    if new is None or old is None:
        return False
    width = max(len(new), len(old))
    return new + (0,) * (width - len(new)) > old + (0,) * (width - len(old))


def repo():
    return getattr(settings, "PORTAL_UPDATE_REPO", "")


def asset_url_prefix():
    return f"https://api.github.com/repos/{repo()}/releases/assets/"


def fetch_latest_release(timeout=10):
    """GitHub の最新のリリースを読み、配布用の ZIP と SHA-256 の場所を返す。"""
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo() or ""):
        raise UpdateError("更新の確認先（PORTAL_UPDATE_REPO）が設定されていません。")
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = getattr(settings, "PORTAL_UPDATE_TOKEN", "")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"https://api.github.com/repos/{repo()}/releases/latest", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise UpdateError(
                "新しい版の情報が見つかりませんでした。まだリリースが出ていないか、リポジトリが非公開で"
                "読み取り用のトークン（.env の PORTAL_UPDATE_TOKEN）が設定されていません。"
            ) from error
        if error.code in (401, 403):
            raise UpdateError(
                "GitHub に断られました（トークンが正しくない・期限切れ、または確認の回数が多すぎます）。"
                "しばらくしてからもう一度確かめてください。"
            ) from error
        raise UpdateError(f"GitHub から新しい版の情報を読めませんでした（{error.code}）。") from error
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        raise UpdateError("GitHub につながりませんでした。このパソコンがインターネットにつながっているか確かめてください。") from error

    version_text = re.sub(r"^v", "", str(data.get("tag_name", "")))
    if parse_version(version_text) is None:
        raise UpdateError(f"リリースの版の番号を読めませんでした（{data.get('tag_name')}）。")
    assets = {asset.get("name"): asset for asset in data.get("assets") or []}
    package = assets.get(f"SJPortal-{version_text}.zip")
    checksum = assets.get(f"SJPortal-{version_text}.zip.sha256")
    return {
        "version": version_text,
        "name": data.get("name") or f"SJ業務ポータル {version_text}",
        "notes": (data.get("body") or "")[:6000],
        "published_at": data.get("published_at"),
        "page_url": data.get("html_url"),
        "zip_url": package.get("url") if package else None,
        "zip_size": package.get("size") if package else None,
        "sha256_url": checksum.get("url") if checksum else None,
    }


def check_for_update(timeout=10):
    """新しい版を確かめて、結果を保存する。保存した内容を返す。"""
    state = {"checked_at": timezone.now().isoformat(), "error": None, "release": None}
    try:
        state["release"] = fetch_latest_release(timeout=timeout)
    except UpdateError as error:
        state["error"] = str(error)
        previous = read_check()
        if previous and previous.get("release"):
            state["release"] = previous["release"]  # つながらないときも、前に確かめた結果は残す
    _write_json("latest.json", state)
    return state


def read_check():
    return _read_json("latest.json")


def check_is_due(now=None):
    state = read_check()
    checked = parse_datetime(state.get("checked_at", "")) if state else None
    return checked is None or (now or timezone.now()) - checked >= CHECK_INTERVAL


def available_release(state=None):
    """今の版より新しく、自動で入れられる（ZIP と SHA-256 がそろった）リリース。なければ None。"""
    state = state if state is not None else read_check()
    release = (state or {}).get("release")
    if not release or not is_newer(release.get("version"), settings.APP_VERSION):
        return None
    return release


def installable(release):
    return bool(
        release and release.get("zip_url") and release.get("sha256_url")
        and release["zip_url"].startswith(asset_url_prefix())
        and release["sha256_url"].startswith(asset_url_prefix())
    )


def read_progress():
    progress = _read_json("progress.json")
    if progress and progress.get("state") in RUNNING_STATES:
        at = parse_datetime(progress.get("at", ""))
        if at and timezone.is_naive(at):
            at = timezone.make_aware(at)
        if at is None or timezone.now() - at > RUNNING_LIMIT:
            progress = {**progress, "state": "stalled"}
    return progress


def update_running():
    progress = read_progress()
    return bool(progress and progress.get("state") in RUNNING_STATES)


def automatic_updates_supported():
    """このパソコンで、画面から更新を始められるか（Windows で、更新のタスクが登録されている）。"""
    if sys.platform != "win32":
        return False
    try:
        result = subprocess.run(
            ["schtasks", "/Query", "/TN", UPDATE_TASK], capture_output=True, timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def start_update(release, user):
    """更新を受け付けて、Windows のタスクを起動する。"""
    if not installable(release):
        raise UpdateError("この版には自動の更新に必要なファイルがありません。開発担当者に知らせてください。")
    if update_running():
        raise UpdateError("いま更新の途中です。終わるまでお待ちください。")
    if not automatic_updates_supported():
        raise UpdateError(
            "このパソコンでは画面からの更新を使えません。新しい版の ZIP で「セットアップ・更新.bat」を実行してください。"
        )
    now = timezone.now().isoformat()
    _write_json("request.json", {
        "version": release["version"],
        "zip_url": release["zip_url"],
        "sha256_url": release["sha256_url"],
        "from_version": settings.APP_VERSION,
        "requested_by": user.display_name,
        "requested_at": now,
    })
    _write_json("progress.json", {
        "state": "queued", "message": "更新を受け付けました。まもなく始まります。",
        "from": settings.APP_VERSION, "to": release["version"], "at": now,
    })
    try:
        result = subprocess.run(
            ["schtasks", "/Run", "/TN", UPDATE_TASK], capture_output=True, timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as error:
        result = None
        reason = str(error)
    else:
        reason = result.stderr.decode("utf-8", errors="replace").strip()
    if result is None or result.returncode != 0:
        _write_json("progress.json", {
            "state": "error", "message": "更新のタスクを起動できませんでした。",
            "from": settings.APP_VERSION, "to": release["version"], "at": timezone.now().isoformat(),
        })
        raise UpdateError(f"更新のタスクを起動できませんでした。{reason}".strip())


# ---- ここから下は、更新のタスク（windows/update.ps1）が manage.py portal_update download で使う ----

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _download(url, destination, *, token="", limit=200 * 1024 * 1024, timeout=60):
    """GitHub の配布ファイルを保存する。

    GitHub は実際のファイルの場所（別のサーバー）へ転送する。転送先にはトークンを送らない
    （送ると断られるうえ、トークンを外へ出すことになる）。
    """
    headers = {"Accept": "application/octet-stream", "User-Agent": USER_AGENT}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        response = opener.open(urllib.request.Request(url, headers=headers), timeout=timeout)
    except urllib.error.HTTPError as error:
        if error.code not in (301, 302, 303, 307, 308):
            raise UpdateError(f"ファイルをダウンロードできませんでした（{error.code}）。") from error
        location = error.headers.get("Location", "")
        if not location.startswith("https://"):
            raise UpdateError("ファイルの転送先が正しくありません。") from error
        response = urllib.request.urlopen(
            urllib.request.Request(location, headers={"User-Agent": USER_AGENT}), timeout=timeout,
        )
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise UpdateError("ファイルをダウンロードできませんでした。インターネットにつながっているか確かめてください。") from error
    size = 0
    with response, open(destination, "wb") as output:
        while chunk := response.read(1024 * 1024):
            size += len(chunk)
            if size > limit:
                raise UpdateError("ファイルが大きすぎます。")
            output.write(chunk)
    return destination


def _sha256(path):
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def extract_package(package, destination, expected_version):
    """配布用の ZIP を展開し、中身が期待した版のポータルかを確かめる。展開したプログラムのフォルダを返す。"""
    import shutil
    import zipfile
    from pathlib import Path, PurePosixPath

    destination = Path(destination)
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True)
    with zipfile.ZipFile(package) as archive:
        for name in archive.namelist():
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts or ":" in name or "\\" in name:
                raise UpdateError(f"ZIP の中に正しくない場所のファイルがあります：{name}")
        archive.extractall(destination)
    entries = [entry for entry in destination.iterdir()]
    root = entries[0] if len(entries) == 1 and entries[0].is_dir() else destination
    settings_file = root / "config" / "settings.py"
    if not (root / "manage.py").exists() or not settings_file.exists() or not (root / "windows" / "setup.ps1").exists():
        raise UpdateError("ZIP の中身が SJ業務ポータルではありません。")
    found = re.search(r'^APP_VERSION = "([\d.]+)"$', settings_file.read_text(encoding="utf-8"), re.MULTILINE)
    if not found or found.group(1) != expected_version:
        raise UpdateError(f"ZIP の中の版（{found.group(1) if found else '不明'}）が、選んだ版（{expected_version}）と違います。")
    return root


def download_requested(work_dir, *, package=None):
    """request.json の版をダウンロードし、SHA-256 を確かめて展開する。展開したフォルダを返す。

    package を渡したときは、ダウンロードの代わりにその ZIP を使う（動作確認用。SHA-256 の確認は省く）。
    """
    from pathlib import Path

    request = _read_json("request.json")
    if not request or not parse_version(request.get("version")):
        raise UpdateError("更新の依頼が見つかりません。")
    version = request["version"]
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    if package is None:
        if not (request.get("zip_url", "").startswith(asset_url_prefix())
                and request.get("sha256_url", "").startswith(asset_url_prefix())):
            raise UpdateError("ダウンロード先が、設定されたリポジトリのものではありません。")
        token = getattr(settings, "PORTAL_UPDATE_TOKEN", "")
        package = _download(request["zip_url"], work_dir / f"SJPortal-{version}.zip", token=token)
        checksum_file = _download(request["sha256_url"], work_dir / f"SJPortal-{version}.zip.sha256", token=token, limit=4096)
        expected = checksum_file.read_text(encoding="utf-8", errors="replace").split()
        if not expected or not re.fullmatch(r"[0-9a-fA-F]{64}", expected[0]):
            raise UpdateError("SHA-256 のファイルを読めませんでした。")
        if _sha256(package).lower() != expected[0].lower():
            raise UpdateError("ダウンロードしたファイルが壊れているか、別のファイルです（SHA-256 が一致しません）。")
    return extract_package(package, work_dir / "package", version)
