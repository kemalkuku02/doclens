"""Reproducible checks. Install dependencies separately with uv sync --frozen."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
UV = ["uv", "run", "--frozen", "--no-sync", "--offline"]


def checks():
    npm = shutil.which("npm") or "npm"
    frontend = ROOT / "frontend"
    # Release matrices exercise HTTP commands against real PostgreSQL, alongside integration tests.
    postgres_contracts = sorted(
        p.relative_to(BACKEND).as_posix()
        for p in (BACKEND / "tests/contract").glob("test_release_*.py")
    )
    venv_python = (
        BACKEND / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    )
    return {
        "fast": [
            (ROOT, [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"]),
            (BACKEND, [*UV, "ruff", "check", "."]),
            (BACKEND, [*UV, "ruff", "format", "--check", "."]),
            (BACKEND, [*UV, "mypy", "src"]),
            (
                BACKEND,
                [
                    *UV,
                    "pytest",
                    "-q",
                    "tests/unit",
                    "tests/contract",
                    "tests/ml",
                    *("--ignore=" + p for p in postgres_contracts),
                ],
            ),
        ],
        "integration": [
            (BACKEND, [*UV, "pytest", "-q", "tests/integration", *postgres_contracts])
        ],
        "ocr": [
            (ROOT, [sys.executable, "scripts/prepare_models.py", "--offline"]),
            (BACKEND, [*UV, "pytest", "-q", "tests/extraction"]),
        ],
        "web": [
            (frontend, [npm, "run", name])
            for name in ("check:format", "lint", "test:unit", "build")
        ],
        "offline": [(ROOT, [sys.executable, "scripts/offline_check.py"])],
        "load": [(ROOT, [str(venv_python), "scripts/load_check.py"])],
        "e2e": [(frontend, [npm, "run", "e2e"])],
    }


def run(profile):
    suites = checks()
    codes = {}
    commands = []
    started = datetime.now(UTC)
    for name in suites.keys() if profile == "all" else [profile]:
        start = time.monotonic()
        if not suites[name]:
            print(f"{name} BLOCKED — профиль не подготовлен")
            codes[name] = 1
            continue
        for cwd, command in suites[name]:
            argv = [Path(command[0]).name, *command[1:]]
            print(f"[{name}] {subprocess.list2cmdline(argv)}", flush=True)
            before = time.monotonic()
            try:
                code = subprocess.run(command, cwd=cwd, check=False).returncode
            except FileNotFoundError:
                print(f"Для запуска нужен {command[0]}")
                code = 1
            commands.append(
                {
                    "profile": name,
                    "directory": cwd.relative_to(ROOT).as_posix(),
                    "argv": argv,
                    "code": code,
                    "seconds": round(time.monotonic() - before, 3),
                }
            )
            if code:
                break
        codes[name] = code
        print(
            name,
            "FAIL" if code else "OK",
            f"{time.monotonic() - start:.1f} с",
            flush=True,
        )
    report = {
        "start_utc": started.isoformat(),
        "commands": commands,
        "profiles": codes,
        "ok": not any(codes.values()),
    }
    path = ROOT / "var/release" / ("verify-" + profile + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return int(not report["ok"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("profile", choices=[*checks(), "all"])
    sys.exit(run(parser.parse_args().profile))
