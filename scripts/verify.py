"""Reproducible checks. Install dependencies separately with uv sync --frozen."""

import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
UV = ["uv", "run", "--frozen", "--no-sync", "--offline"]


def checks():
    npm = shutil.which("npm") or "npm"
    frontend = ROOT / "frontend"
    return {
        "fast": [
            (ROOT, [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"]),
            (BACKEND, [*UV, "ruff", "check", "."]),
            (BACKEND, [*UV, "ruff", "format", "--check", "."]),
            (BACKEND, [*UV, "mypy", "src"]),
            (
                BACKEND,
                [*UV, "pytest", "-q", "tests/unit", "tests/contract", "tests/ml"],
            ),
        ],
        "integration": [(BACKEND, [*UV, "pytest", "-q", "tests/integration"])],
        "ocr": [
            (ROOT, [sys.executable, "scripts/prepare_models.py", "--offline"]),
            (BACKEND, [*UV, "pytest", "-q", "tests/extraction"]),
        ],
        "web": [
            (frontend, [npm, "run", name])
            for name in ("check:format", "lint", "test:unit", "build")
        ],
        "e2e": [(frontend, [npm, "run", "e2e"])],
    }


def run(profile):
    suites = checks()
    codes = {}
    for name in suites.keys() if profile == "all" else [profile]:
        start = time.monotonic()
        if not suites[name]:
            print(f"{name} BLOCKED — профиль не подготовлен")
            codes[name] = 1
            continue
        for cwd, command in suites[name]:
            print(f"[{name}] {subprocess.list2cmdline(command)}", flush=True)
            try:
                code = subprocess.run(command, cwd=cwd, check=False).returncode
            except FileNotFoundError:
                print(f"Для запуска нужен {command[0]}")
                code = 1
            if code:
                break
        codes[name] = code
        print(
            name,
            "FAIL" if code else "OK",
            f"{time.monotonic() - start:.1f} с",
            flush=True,
        )
    return int(any(codes.values()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("profile", choices=[*checks(), "all"])
    sys.exit(run(parser.parse_args().profile))
