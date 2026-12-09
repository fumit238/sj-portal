"""SJ業務ポータル：データベースのバックアップ（ポータルが動いたままでも安全に取れる）。

使い方: python backup_db.py <データフォルダ>
- <データフォルダ>/backups/portal-YYYYMMDD-HHMMSS.sqlite3 を作る
- 30日より古いバックアップは消す
- .env に BACKUP_COPY_DIR があれば、そのフォルダにもコピーする（USBメモリなど）
"""
import shutil
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

KEEP_DAYS = 30


def read_env(path):
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
    return values


def main():
    data = Path(sys.argv[1])
    env = read_env(data / ".env")
    source = data / env.get("DB_FILE", "portal.sqlite3")
    if not source.exists():
        print(f"データベースが見つかりません：{source}")
        return 1
    backups = data / "backups"
    backups.mkdir(parents=True, exist_ok=True)
    target = backups / f"portal-{datetime.now():%Y%m%d-%H%M%S}.sqlite3"
    with sqlite3.connect(source) as src, sqlite3.connect(target) as dst:
        src.backup(dst)
    with sqlite3.connect(target) as check:
        if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            print("バックアップの確認に失敗しました。")
            return 1
    print(f"バックアップしました：{target}")

    limit = time.time() - KEEP_DAYS * 24 * 3600
    for old in backups.glob("portal-*.sqlite3"):
        if old.stat().st_mtime < limit:
            old.unlink()

    copy_dir = env.get("BACKUP_COPY_DIR", "")
    if copy_dir:
        destination = Path(copy_dir)
        if destination.exists():
            shutil.copy2(target, destination / target.name)
            print(f"別の場所にもコピーしました：{destination}")
        else:
            print(f"別の場所（{destination}）が見つからないため、コピーしませんでした。USBメモリなどがつながっているか確かめてください。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
