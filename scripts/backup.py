"""Offline backup controller. The key and the working volume stay outside the archive."""

import argparse
import json
import os
import secrets
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from dev import ROOT, compose_config, discard_test, make_test, protect_directory


def run_in_project():
    venv = ROOT / "backend/.venv"
    if Path(sys.prefix).resolve() != venv.resolve():
        python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        if not python.is_file():
            raise SystemExit(
                "Один раз подготовьте окружение командой uv sync --project backend --frozen --group cpu-ocr"
            )
        raise SystemExit(subprocess.call([str(python), *sys.argv]))
    sys.path.insert(0, str(ROOT / "backend/src"))


def recovery_key(path, create=False):
    from cryptography.fernet import Fernet

    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Invalid key file")
    if create and not path.exists():
        if path.parent == ROOT / "var/recovery-keys":
            protect_directory(path.parent)
        else:
            raise ValueError("Supply the existing owner-managed key")
        with os.fdopen(
            os.open(path, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600), "wb"
        ) as out:
            out.write(Fernet.generate_key())
            out.flush()
            os.fsync(out.fileno())
    if not path.is_file() or (os.name != "nt" and path.stat().st_mode & 0o077):
        raise ValueError("Private key file required")
    return path.read_bytes().strip()


@contextmanager
def pipe(config, *args, read=False, write=False):
    prefix, env = config
    with subprocess.Popen(
        [*prefix, *args],
        env=env,
        cwd=ROOT,
        stdout=subprocess.PIPE if read else subprocess.DEVNULL,
        stdin=subprocess.PIPE if write else subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as proc:
        try:
            yield proc
            if proc.stdin:
                proc.stdin.close()
            if proc.wait(timeout=120) != 0:
                raise RuntimeError("Container operation failed")
        finally:
            if proc.poll() is None:
                # Closing the controller pipe releases a waiting snapshot.
                if proc.stdin and not proc.stdin.closed:
                    try:
                        proc.stdin.close()
                    except BrokenPipeError:
                        pass
                if proc.stdout:
                    proc.stdout.close()
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()


def create(profile, output, key_file):
    from doclens.storage.archive import MAX_MANIFEST, save
    from doclens.storage.backup import dump_args

    config = compose_config(profile)
    _, env = config
    output = output.resolve()
    if output == key_file.parent.resolve() or key_file.resolve().is_relative_to(output):
        raise ValueError("Keep key outside archive storage")
    key = recovery_key(key_file, create=True)
    started = datetime.now(UTC)
    folder = output / (started.strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(6))
    with pipe(
        config,
        "exec",
        "-T",
        "api",
        "python",
        "-m",
        "doclens.cli",
        "snapshot",
        read=True,
        write=True,
    ) as control:
        control.stdin.write(b"snapshot-1\n")
        control.stdin.flush()
        line = control.stdout.readline(MAX_MANIFEST)
        if not line.endswith(b"\n"):
            raise RuntimeError("No database snapshot")
        snapshot, inventory = json.loads(line)
        if inventory["profile"] != profile:
            raise ValueError("Unexpected profile")

        def sources():
            with pipe(
                config,
                "exec",
                "-T",
                "db",
                *dump_args(env["DB_NAME"], snapshot),
                read=True,
            ) as database:
                yield "database", database.stdout
            control.stdin.write(b"dump-complete\n")
            control.stdin.flush()
            yield "documents", control.stdout
            if control.wait(timeout=30) != 0:
                raise RuntimeError("Incomplete file stream")

        manifest = save(folder, key, inventory, sources())
    receipt = (
        ROOT
        / "var"
        / profile
        / ("last-backup-" + env["DOCLENS_DATABASE_VOLUME"] + ".json")
    )
    pending = receipt.with_suffix("." + secrets.token_hex(8))
    pending.write_text(
        json.dumps({"created_at": started.isoformat(), "schema": inventory["schema"]}),
        encoding="utf-8",
    )
    pending.replace(receipt)
    return manifest


def restore(path, key_file):
    from doclens.storage.archive import MANIFEST, open_bundle
    from doclens.storage.backup import restore_args

    if path.name != MANIFEST or key_file.resolve().is_relative_to(
        path.parent.resolve()
    ):
        raise ValueError("Expected a committed backup and separate key")
    bundle = open_bundle(path, recovery_key(key_file))
    run = secrets.token_hex(6)
    make_test(run)
    try:
        config = compose_config("test", run, browser=True)
        prefix, env = config
        subprocess.run(
            [*prefix, "up", "--wait", "--no-build", "--pull", "never", "db"],
            cwd=ROOT,
            env=env,
            check=True,
            timeout=100,
        )
        with pipe(
            config, "exec", "-T", "db", *restore_args(env["DB_NAME"]), write=True
        ) as db:
            for block in bundle.read("database"):
                db.stdin.write(block)
        with pipe(
            config,
            "run",
            "--no-deps",
            "--rm",
            "-T",
            "--pull",
            "never",
            "-e",
            "POSTGRES_USER=doclens",
            "-e",
            "POSTGRES_PASSWORD",
            "api",
            "python",
            "-m",
            "doclens.cli",
            "restore",
            write=True,
        ) as api:
            api.stdin.write(
                json.dumps(
                    bundle.inventory, separators=(",", ":"), ensure_ascii=False
                ).encode()
                + b"\n"
            )
            for block in bundle.read("documents"):
                api.stdin.write(block)
        counts = bundle.inventory["counts"]
        return {
            k: counts[k]
            for k in ("blobs", "invoices", "checks", "decisions", "audit_events")
        }
    finally:
        discard_test(run)


def main():
    parser = argparse.ArgumentParser(
        description="Защищённая копия DocLens и учебное восстановление"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    save = sub.add_parser("create")
    save.add_argument("--profile", choices=["local", "demo"], required=True)
    save.add_argument("--output", type=Path, default=ROOT / "var/backups")
    load = sub.add_parser("restore")
    load.add_argument("--target", choices=["test"], required=True)
    load.add_argument("--manifest", type=Path, required=True)
    for cmd in (save, load):
        cmd.add_argument(
            "--key-file", type=Path, default=ROOT / "var/recovery-keys/owner.key"
        )
    args = parser.parse_args()
    run_in_project()
    start = time.monotonic()
    try:
        if args.command == "create":
            manifest = create(args.profile, args.output, args.key_file)
            result = {"manifest": str(manifest)}
        else:
            result = restore(args.manifest, args.key_file)
        print(
            json.dumps(
                {"ok": True, "seconds": round(time.monotonic() - start, 2), **result},
                ensure_ascii=False,
            )
        )
    except (
        OSError,
        RuntimeError,
        ValueError,
        KeyError,
        subprocess.SubprocessError,
    ) as exc:
        failure = type(exc).__name__
        if isinstance(exc, OSError) and exc.errno == 28:
            failure = "DISK_FULL"
        raise SystemExit(
            f"Операция не завершена ({failure}). Проверьте место, версию образа, доступ, ключ и целостность копии"
        ) from None


if __name__ == "__main__":
    main()
