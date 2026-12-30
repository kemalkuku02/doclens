"""Reproducible checks. Install dependencies separately with uv sync --frozen."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
UV = ["uv", "run", "--frozen", "--no-sync", "--offline"]


def case_matrix(directory):
    """Count only named, successful pytest cases from this run's own JUnit files."""
    two = [f"T{i:02}" for i in range(1, 32)]
    three = [f"R{i:02}" for i in range(1, 15)]
    race = "tests.integration.test_allocation_race"
    expected = {
        "fast": {
            ("tests.contract.test_three_way", f"test_three_way[{key}]"): key
            for key in three[:12]
        },
        "integration": {
            **{
                ("tests.contract.test_release_v1", f"test_release_matrix[{key}]"): key
                for key in two
            },
            (race, "test_r13_fifo_retried_accept_and_reverse"): "R13",
            (race, "test_r14_stale_even_when_caller_substitutes_fresh_revision"): "R14",
        },
    }
    passed = set()
    for profile, names in expected.items():
        report = ET.parse(directory / (profile + ".xml"))
        for case in report.iter("testcase"):
            key = names.get((case.get("classname"), case.get("name")))
            if key is None:
                continue
            if key in passed or any(
                child.tag in {"error", "failure", "skipped"} for child in case
            ):
                raise ValueError(f"Повтор, сбой или пропуск в проверке {key}")
            passed.add(key)
    missing = (set(two) | set(three)) - passed
    if missing:
        raise ValueError(f"Не подтверждены проверки: {', '.join(sorted(missing))}")
    return {"two_way": two, "three_way": three}


def checks(*, junit=False):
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

    def output(profile):
        return [f"--junitxml=../var/release/{profile}.xml"] if junit else []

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
                    *output("fast"),
                ],
            ),
        ],
        "integration": [
            (
                BACKEND,
                [
                    *UV,
                    "pytest",
                    "-q",
                    "tests/integration",
                    *postgres_contracts,
                    *output("integration"),
                ],
            )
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
    suites = checks(junit=profile == "all")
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
    if profile == "all" and report["ok"]:
        try:
            report["cases"] = case_matrix(path.parent)
        except (ValueError, OSError, ET.ParseError) as exc:
            print("Проверка 45 сценариев не пройдена —", exc)
            report["ok"] = False
        else:
            print("Сценарии OK · 31 по заказу и 14 со складом")
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return int(not report["ok"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("profile", choices=[*checks(), "all"])
    sys.exit(run(parser.parse_args().profile))
