"""Consistent PostgreSQL snapshot and the verified blobs referenced by it.

Only the isolated recovery profile accepts restored bytes. No file names from
the source, archive paths or login credentials enter the target filesystem.
"""

import hashlib
import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO
from uuid import UUID

from sqlalchemy import text

from doclens import __version__
from doclens.application.commands import Data, pack
from doclens.domain.reconcile import reconcile, replay_unsupported_v10
from doclens.domain.types import Policy, Snapshot, VatMethod
from doclens.storage.db import Database, UnitOfWork

TRANSIENT = ("login_codes", "sessions", "worker_heartbeats")
BLOCK = 256 * 1024


def dump_args(name: str, snapshot: str) -> list[str]:
    if not re.fullmatch("[a-fA-F0-9-]+", snapshot) or not re.fullmatch(
        "doclens_(local|demo|test_[a-f0-9]{12})", name
    ):
        raise ValueError("Invalid database or snapshot")
    return [
        "pg_dump",
        "-Fc",
        "--no-owner",
        "--no-acl",
        "--no-password",
        "-U",
        "doclens",
        "--snapshot",
        snapshot,
        *["--exclude-table-data=public." + table for table in TRANSIENT],
        "-d",
        name,
    ]


def restore_args(name: str) -> list[str]:
    if not re.fullmatch("doclens_test_[a-f0-9]{12}", name):
        raise ValueError("Recovery requires a new test database")
    return [
        "pg_restore",
        "--single-transaction",
        "--exit-on-error",
        "--no-owner",
        "--no-acl",
        "--no-password",
        "-U",
        "doclens",
        "-d",
        name,
    ]


def _inventory(u: UnitOfWork) -> Data:
    u.execute("SET LOCAL TIME ZONE 'UTC'")
    tables = u.rows(
        "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"
    )
    counts, hashes = {}, {}
    for table in tables:
        name = table["tablename"]
        if name in TRANSIENT:
            continue
        if not re.fullmatch("[a-z_][a-z0-9_]*", name):
            raise ValueError("Unexpected table")
        # A digest over the ordered multiset of row hashes. Covers history and
        # idempotency receipts, independent of physical order after pg_restore.
        result = u.one(f"""SELECT count(*) AS n,
            encode(sha256(coalesce(string_agg(h,''::bytea ORDER BY h),''::bytea)), 'hex') AS digest
            FROM (SELECT sha256(convert_to(to_jsonb(t)::text,'UTF8')) h FROM public."{name}" t) s""")
        counts[name] = result["n"]
        hashes[name] = result["digest"]
    return {
        "version": __version__,
        "schema": u.scalar("SELECT version_num FROM alembic_version"),
        "profile": u.scalar("SELECT profile FROM workspaces WHERE id=:ws"),
        "workspace_id": str(u.workspace_id),
        "counts": counts,
        "hashes": hashes,
        "policies": [
            dict(row)
            for row in u.rows(
                "SELECT version,rules FROM policies WHERE workspace_id=:ws ORDER BY version"
            )
        ],
        "pipelines": [
            row["pipeline_version"]
            for row in u.rows(
                "SELECT DISTINCT pipeline_version FROM jobs WHERE workspace_id=:ws ORDER BY pipeline_version"
            )
        ],
        "files": [
            dict(row)
            for row in u.rows(
                "SELECT storage_key::text AS key,sha256,size_bytes FROM blobs WHERE workspace_id=:ws ORDER BY storage_key"
            )
        ],
    }


@contextmanager
def backup_snapshot(
    db: Database, *, timeout: float = 930
) -> Iterator[tuple[str, Data]]:
    with db.open_uow(db.workspace_id) as u:
        if not u.scalar("SELECT pg_try_advisory_xact_lock(42490216)"):
            raise RuntimeError("Backup already in progress")
        u.execute("SET LOCAL idle_in_transaction_session_timeout = '30min'")
        u.execute("SET LOCAL lock_timeout = '60s'")
        # New commands and claims stop here. Existing workers can still renew,
        # publish previews and finish. No application row locks during OCR.
        u.execute("SELECT pg_advisory_xact_lock(42490215)")
        until = time.monotonic() + timeout
        while u.scalar("""SELECT EXISTS (SELECT FROM jobs WHERE workspace_id=:ws
                AND status='processing' AND leased_until>clock_timestamp())"""):
            if time.monotonic() >= until:
                raise TimeoutError("Worker did not drain")
            time.sleep(0.25)
        u.execute("SELECT pg_advisory_xact_lock(42490217)")
        snapshot = u.scalar("SELECT pg_export_snapshot()")
        if not re.fullmatch("[A-Fa-f0-9-]+", snapshot):
            raise RuntimeError("Invalid snapshot ID")
        with db.engine.begin() as conn:
            conn.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            conn.execute(text(f"SET TRANSACTION SNAPSHOT '{snapshot}'"))
            inventory = _inventory(UnitOfWork(conn, u.workspace_id))
        if (
            inventory["schema"] != db.head
            or len(inventory["files"]) != inventory["counts"]["blobs"]
        ):
            raise ValueError("Invalid source schema or scope")
        yield snapshot, inventory
        u.execute("SELECT 1")


def _copy(source: BinaryIO, dest: BinaryIO, size: int, expected: str) -> None:
    digest = hashlib.sha256()
    remaining = size
    while remaining > 0:
        data = source.read(min(BLOCK, remaining))
        if not data:
            raise ValueError("Truncated file")
        if dest.write(data) != len(data):
            raise OSError("Short write")
        digest.update(data)
        remaining -= len(data)
    if digest.hexdigest() != expected:
        raise ValueError("Blob checksum mismatch")


def write_blobs(db: Database, inventory: Data, stream: BinaryIO) -> None:
    root = db.settings.data_dir / "blobs"
    if root.is_symlink() or str(db.workspace_id) != inventory["workspace_id"]:
        raise ValueError("Invalid storage scope")
    for item in inventory["files"]:
        path = root / str(UUID(item["key"]))
        if path.is_symlink() or not path.is_file():
            raise ValueError("Invalid blob path")
        with path.open("rb") as source:
            _copy(source, stream, item["size_bytes"], item["sha256"])
            if source.read(1):
                raise ValueError("Unexpected extra bytes")


def replay(view: Data) -> None:
    check = view["check"]
    versions = check["input_versions"]
    inputs = {
        "invoice": view["invoice"],
        "order": view["order"],
        "as_of": check["as_of"],
        **view.get("inventory", {}),
        "invoice_version": versions["document"],
        "order_version": versions["order"],
        "manual_links": view.get("manual_links", {}),
        "evidence": {
            "duplicate_ids": view.get("duplicate_ids", []),
            "uncertain": [
                f["path"]
                for f in view["fields"]
                if f["status"] == "uncertain" and f["verification"] == "unreviewed"
            ],
        },
    }
    policy = Policy(
        **{**check["policy"], "vat_method": VatMethod(check["policy"]["vat_method"])}
    )
    snapshot = Snapshot.from_input(check["mode"], inputs)
    if check["mode"] == "three_way" and "inventory" not in view:
        if (
            check["accept_allowed"]
            or check.get("policy_version") != "1.0"
            or "ledger_revision" in versions
            or "stock" in check
            or "allocation_plan" in check
        ):
            raise ValueError("Missing or inconsistent stock snapshot")
        actual = replay_unsupported_v10(snapshot, policy).to_dict()
    else:
        actual = reconcile(snapshot, policy).to_dict()
    keys: tuple[str, ...] = (
        "mode",
        "check_status",
        "amounts",
        "positive",
        "negative",
        "pairs",
    )
    if check["mode"] == "three_way" and "inventory" in view:
        keys = (*keys, "stock", "allocation_plan")
    for key in keys:
        if pack(actual[key]) != pack(check[key]):
            raise ValueError("Snapshot calculation mismatch")
    if [f["id"] for f in actual["findings"]] != [f["id"] for f in check["findings"]]:
        raise ValueError("Snapshot findings mismatch")


def _restore_files(root: Path, inventory: Data, stream: BinaryIO) -> None:
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    for item in inventory["files"]:
        path = root / str(UUID(item["key"]))
        with path.open("xb") as dest:
            _copy(stream, dest, item["size_bytes"], item["sha256"])
            dest.flush()
            os.fsync(dest.fileno())
        with path.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != item["sha256"]:
                raise ValueError("Restored file checksum mismatch")
    if stream.read(1):
        raise ValueError("Unexpected trailing content")


def recover(db: Database, inventory: Data, stream: BinaryIO) -> None:
    root = db.settings.data_dir / "blobs"
    if (
        db.settings.profile != "test"
        or not db.settings.db_name
        or root.exists()
        or root.is_symlink()
        or inventory["schema"]
        not in {"007_decisions", "008_receipts", "009_historical", db.head}
    ):
        raise ValueError("New compatible test profile required")
    with db.engine.begin() as conn:
        ws = UUID(inventory["workspace_id"])
        u = UnitOfWork(conn, ws)
        if inventory["version"] not in {"0.1.0", "1.0.0", __version__}:
            raise ValueError("Unsupported source build")
        if _inventory(u) != {**inventory, "version": __version__} or any(
            u.scalar(f"SELECT count(*) FROM {table}") for table in TRANSIENT
        ):
            raise ValueError("Unexpected contents in the recovery database")
        for (view,) in u.execute(
            "SELECT snapshot FROM checks WHERE workspace_id=:ws ORDER BY id"
        ).yield_per(1):
            replay(view)
        _restore_files(root, inventory, stream)
        u.execute("UPDATE workspaces SET profile='test' WHERE id=:ws")
    if inventory["schema"] != db.head:
        # Only after the original schema, stored rows, files and checks are verified.
        db.migrate()
