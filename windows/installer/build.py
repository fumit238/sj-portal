"""Build the Windows distribution from a committed revision."""

import argparse
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[2]
INSTALLER = Path(__file__).with_name("SJPortalSetup.iss")
WINDOWS_SCRIPTS = (
    "backup", "common", "deadline", "restart", "restore",
    "setup", "start-server", "status", "stop", "uninstall", "update",
)
PAYLOAD = (
    "config",
    "portal",
    "manage.py",
    "requirements.txt",
    "requirements-postgres.txt",
    "windows/backup_db.py",
    "windows/wheels",
    *(f"windows/{name}.ps1" for name in WINDOWS_SCRIPTS),
)


def prepare_payload(revision, staging):
    archive = staging / "source.zip"
    subprocess.run(
        ["git", "archive", "--format=zip", f"--output={archive}", revision, "--", *PAYLOAD],
        cwd=ROOT,
        check=True,
    )
    payload = staging / "payload"
    with ZipFile(archive) as source:
        for name in source.namelist():
            path = Path(name)
            parts = tuple(part.lower() for part in path.parts)
            if (
                path.is_absolute() or path.drive or ".." in parts
                or path.suffix.lower() in {".sqlite3", ".db", ".log", ".backup", ".pfx", ".p12", ".key", ".pem"}
                or any(part in {".env", "data", "media", ".git", ".venv"} or part.startswith(".env.") for part in parts)
            ):
                raise ValueError(f"Unexpected path in packaged files: {name}")
        source.extractall(payload)

    settings = (payload / "config" / "settings.py").read_text(encoding="utf-8")
    version = re.search(r'^APP_VERSION = "(\d+(?:\.\d+)+)"$', settings, re.MULTILINE)
    if not version:
        raise ValueError("APP_VERSION is missing from config/settings.py")
    return payload, version.group(1)


def sign_file(path, sign_tool, thumbprint, timestamp_url):
    subprocess.run([
        sign_tool, "sign", "/sha1", thumbprint, "/fd", "SHA256",
        "/tr", timestamp_url, "/td", "SHA256", str(path),
    ], check=True)
    subprocess.run([sign_tool, "verify", "/pa", str(path)], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iscc", required=True, help="Path to Inno Setup's ISCC.exe")
    parser.add_argument("--revision", default="HEAD", help="Committed Git revision to package")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--python-installer", type=Path,
                        help="同梱する Python の公式インストーラー（python-3.x.y-amd64.exe）。Python が入っていないパソコンに先に入れる")
    parser.add_argument("--signtool", help="Path to Windows SDK SignTool.exe")
    parser.add_argument("--thumbprint", help="Approved code signing certificate in the current user's Personal store")
    parser.add_argument("--timestamp-url", help="RFC 3161 timestamp URL approved by the certificate provider")
    args = parser.parse_args()

    signing_options = (args.signtool, args.thumbprint, args.timestamp_url)
    signed = all(signing_options)
    if any(signing_options) and not signed:
        parser.error("--signtool, --thumbprint and --timestamp-url must be supplied together")
    thumbprint = (args.thumbprint or "").replace(" ", "")
    if signed and not re.fullmatch(r"[0-9a-fA-F]{40}", thumbprint):
        parser.error("--thumbprint must contain 40 hex digits")
    # Only revisions in this checkout may be packaged. Resolve names to immutable commit IDs.
    revision = subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", f"{args.revision}^{{commit}}"],
        cwd=ROOT,
        text=True,
    ).strip()

    with TemporaryDirectory(prefix="sj-portal-build-") as temporary:
        staging = Path(temporary)
        payload, version = prepare_payload(revision, staging)
        if signed:
            for name in WINDOWS_SCRIPTS:
                sign_file(payload / "windows" / f"{name}.ps1", args.signtool, thumbprint, args.timestamp_url)

        recipe = staging / INSTALLER.name
        shutil.copyfile(INSTALLER, recipe)
        defines = [f"/DPortalVersion={version}"]
        if args.python_installer:
            (staging / "python").mkdir()
            shutil.copyfile(args.python_installer, staging / "python" / "python-setup.exe")
            defines.append("/DBundledPython=1")
        if signed:
            defines.append("/DSigned=1")
        subprocess.run([args.iscc, *defines, str(recipe)], cwd=staging, check=True)
        executable = staging / "build" / "SJPortalSetup.exe"
        if signed:
            sign_file(executable, args.signtool, thumbprint, args.timestamp_url)

        args.output.mkdir(parents=True, exist_ok=True)
        output = args.output / f"SJPortalSetup-{version}.exe"
        shutil.copyfile(executable, output)
        print(f"Source revision: {revision}")
        print(f"Installer: {output}")
        print("Python: bundled" if args.python_installer else "Python: not bundled (the PC needs Python 3.12 or later)")
        if not signed:
            print("Unsigned build: Windows SmartScreen shows a warning the first time it is opened.")


if __name__ == "__main__":
    main()
