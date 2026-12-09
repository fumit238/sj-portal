"""開発者用：新しい版を GitHub の「リリース」として出す。

就職課のパソコンのポータルは、ここで出したリリースを6時間に1回確かめ、職員の画面に
「新しい版があります」と表示する。職員が「更新する」を押すと、このリリースの ZIP を
ダウンロードし、SHA-256 を確かめてから入れ替える。

手順
  1. config/settings.py の APP_VERSION を上げる（例：2.1 → 2.2）
  2. CHANGELOG.md の先頭に「## 2.2（日付）」の項を書く（そのままリリースの説明になり、職員の画面にも出る）
  3. コミットして GitHub に push する
  4. python windows/release.py            （まず --dry-run で中身を確かめてもよい）

必要なもの：git と GitHub CLI（gh。gh auth login でログイン済み）
"""

import argparse
import hashlib
import re
import shutil
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run(*args, capture=True, check=True):
    result = subprocess.run(args, cwd=ROOT, capture_output=capture, text=True, encoding="utf-8")
    if check and result.returncode != 0:
        sys.exit(f"失敗しました：{' '.join(args)}\n{(result.stderr or '').strip()}")
    return (result.stdout or "").strip()


def find_gh():
    for candidate in (shutil.which("gh"), r"C:\Program Files\GitHub CLI\gh.exe"):
        if candidate and Path(candidate).exists():
            return candidate
    sys.exit("GitHub CLI（gh）が見つかりません。https://cli.github.com/ から入れて、gh auth login でログインしてください。")


def app_version():
    text = (ROOT / "config" / "settings.py").read_text(encoding="utf-8")
    found = re.search(r'^APP_VERSION = "(\d+(?:\.\d+)+)"$', text, re.MULTILINE)
    if not found:
        sys.exit("config/settings.py に APP_VERSION が見つかりません。")
    return found.group(1)


def release_notes(version):
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    found = re.search(rf"^## {re.escape(version)}\b[^\n]*\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    if not found or not found.group(1).strip():
        sys.exit(f"CHANGELOG.md に「## {version}」の項がありません。変更内容を書いてから実行してください。")
    return found.group(1).strip()


def main():
    parser = argparse.ArgumentParser(description="新しい版を GitHub のリリースとして出す")
    parser.add_argument("--dry-run", action="store_true", help="ZIP を作って確かめるだけで、GitHub には出さない")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    args = parser.parse_args()

    version = app_version()
    tag = f"v{version}"
    notes = release_notes(version)

    if run("git", "status", "--porcelain", "--untracked-files=no"):
        sys.exit("コミットしていない変更があります。コミットしてから実行してください（リリースにはコミット済みの内容だけが入ります）。")
    head = run("git", "rev-parse", "HEAD")
    if run("git", "tag", "--list", tag):
        sys.exit(f"{tag} はすでにあります。config/settings.py の APP_VERSION を上げてください。")

    # 配布用の ZIP（コミット済みの内容だけ）。中のフォルダ名も版ごとに分ける
    args.output.mkdir(parents=True, exist_ok=True)
    package = args.output / f"SJPortal-{version}.zip"
    run("git", "archive", "--format=zip", f"--prefix=SJPortal-{version}/", f"--output={package}", head)
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    checksum = args.output / f"{package.name}.sha256"
    checksum.write_text(f"{digest}  {package.name}\n", encoding="utf-8")
    notes_file = args.output / f"notes-{version}.md"
    notes_file.write_text(notes + "\n", encoding="utf-8")
    print(f"版：{version}（コミット {head[:7]}）")
    print(f"ZIP：{package}（{package.stat().st_size / 1024 / 1024:.1f} MB）")
    print(f"SHA-256：{digest}")

    if args.dry_run:
        print("--dry-run のため、GitHub には出していません。")
        return

    gh = find_gh()
    pushed = run("git", "branch", "-r", "--contains", head, check=False)
    if "origin/" not in pushed:
        sys.exit("このコミットがまだ GitHub に push されていません。push してから実行してください。")
    run(gh, "release", "create", tag, str(package), str(checksum),
        "--title", f"SJ業務ポータル {version}", "--notes-file", str(notes_file), "--target", head, capture=False)
    print(f"リリース {tag} を出しました。就職課のポータルには、6時間以内（職員が「今すぐ確かめる」を押せばすぐ）に表示されます。")


if __name__ == "__main__":
    main()
