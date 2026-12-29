"""Local-only operations. Backup protocol is private to scripts/backup.py."""

import argparse
import json
import sys
from typing import BinaryIO

from doclens.application.commands import pack
from doclens.application.sessions import issue_code
from doclens.settings import Settings
from doclens.storage.archive import MAX_MANIFEST
from doclens.storage.backup import backup_snapshot, recover, write_blobs
from doclens.storage.db import Database
from doclens.storage.diagnostics import diagnostics


def snapshot(db: Database, source: BinaryIO, dest: BinaryIO) -> None:
    if source.readline(32) != b"snapshot-1\n":
        raise ValueError("Missing backup controller")
    with backup_snapshot(db) as (identifier, inventory):
        dest.write((pack([identifier, inventory]) + "\n").encode())
        dest.flush()
        if source.readline(32) != b"dump-complete\n":
            raise ValueError("Database dump failed")
        write_blobs(db, inventory, dest)
        dest.flush()


def restore(db: Database, source: BinaryIO) -> None:
    if db.settings.profile != "test":
        raise ValueError("Recovery requires a test profile")
    metadata = source.readline(MAX_MANIFEST)
    if not metadata.endswith(b"\n"):
        raise ValueError("Truncated inventory")
    recover(db, json.loads(metadata), source)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["login", "snapshot", "restore", "diagnose"])
    args = parser.parse_args()
    db = Database(Settings.from_env())
    try:
        if args.command == "login":
            print("Код входа на 10 минут", issue_code(db))
        elif args.command == "diagnose":
            print(pack(diagnostics(db)))
        elif args.command == "snapshot":
            snapshot(db, sys.stdin.buffer, sys.stdout.buffer)
        elif args.command == "restore":
            restore(db, sys.stdin.buffer)
    except Exception:  # noqa: BLE001 - keep raw exceptions out of console logs
        # Keep database diagnostics and raw file paths out of container logs.
        raise SystemExit(
            "Операция не выполнена. Проверьте профиль, доступ к томам и состояние базы"
        ) from None
    finally:
        db.dispose()


if __name__ == "__main__":
    main()
