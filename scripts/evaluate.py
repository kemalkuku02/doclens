"""Measure synthetic invoices in the offline worker. No model training."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
REPORTS = ROOT / "var" / "evaluation"
VENV = BACKEND / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
IMAGE = "doclens_demo-worker"
MEDIA = {"pdf": "text", "png": "scan", "jpg": "photo"}


def checksum(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def source_digest():
    base = BACKEND / "src" / "doclens"
    dig = hashlib.sha256()
    for folder in ("extraction", "domain"):
        for path in sorted((base / folder).rglob("*.py")):
            dig.update(path.relative_to(base).as_posix().encode())
            dig.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return dig.hexdigest()


def command(*args):
    return subprocess.check_output(args, cwd=ROOT, encoding="utf-8").strip()


def measure(run):
    from doclens.extraction.models import checked_models
    from tests.support.evaluation_set import build_demo, write_json

    if checked_models() is None:
        raise SystemExit(
            "Нет проверенных весов. Выполните python scripts/prepare_models.py --offline"
        )
    image = command("docker", "image", "inspect", IMAGE, "--format", "{{.Id}}")
    if not image.startswith("sha256:"):
        raise SystemExit("Не удалось проверить образ")
    print("Отдельный синтетический набор", run.name, flush=True)
    build_demo(run)
    record = {
        "started_utc": datetime.now(UTC).isoformat(),
        "source_commit": command("git", "rev-parse", "HEAD"),
        "worker": image,
        "pipeline_hash": source_digest(),
        "dependency_lock": checksum(BACKEND / "uv.lock"),
        "generator_hash": checksum(BACKEND / "tests/support/evaluation_set.py"),
        "runner_hash": checksum(ROOT / "scripts/evaluation_worker.py"),
        "manifests": {
            p: checksum(run / p) for p in ("truth.json", "groups.json", "split.json")
        },
    }
    write_json(run / "provenance.json", record)
    args = [
        "docker",
        "run",
        "--rm",
        "--network",
        "none",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,size=1g",
        "--cap-drop",
        "ALL",
        "--pids-limit",
        "120",
        "--memory",
        "8g",
        "--cpus",
        "4",
    ]
    for path, target in [
        (run / "inputs", "/inputs"),
        (ROOT / "var/weights", "/weights"),
        (ROOT / "scripts/evaluation_worker.py", "/runner.py"),
        (BACKEND / "src/doclens", "/app/src/doclens"),
    ]:
        args += ["--mount", f"type=bind,source={path},target={target},readonly"]
    args += [image, "python", "-u", "/runner.py"]
    with (
        (run / "predictions.jsonl").open("x", encoding="utf-8", newline="\n") as out,
        subprocess.Popen(
            args, cwd=ROOT, stdout=subprocess.PIPE, encoding="utf-8"
        ) as process,
    ):
        count = 0
        for line in process.stdout:
            obj = json.loads(line)
            out.write(line)
            out.flush()
            if "runtime" in obj:
                print(obj["runtime"], flush=True)
            elif obj["stage"] == "measured":
                count += 1
                if count % 5 == 0 or obj["error"]:
                    print(count, "/ 90", obj["ms"], obj["error"] or "OK", flush=True)
        if process.wait() != 0 or count != 90:
            raise SystemExit("Незавершённый прогон. Не включайте его в результаты.")
    if record["pipeline_hash"] != source_digest():
        raise SystemExit("Код изменился в ходе измерения")
    write_json(
        run / "complete.json",
        {
            "finished_utc": datetime.now(UTC).isoformat(),
            "predictions": checksum(run / "predictions.jsonl"),
        },
    )


def score_run(run):
    from evaluation_report import report

    if not (run / "complete.json").is_file():
        raise SystemExit(
            "Незавершённый или неизвестный прогон. Проверьте ID и дождитесь завершения."
        )
    try:
        report(run)
    except (OSError, ValueError, KeyError) as exc:
        if isinstance(exc, PermissionError):
            raise SystemExit(
                "Проверьте доступ к файлам прогона и каталогу отчёта."
            ) from None
        raise SystemExit(
            "Не удалось проверить результаты. Сверьте исходные файлы, версию кода и веса. "
            "После изменений запустите новый замер."
        ) from None


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--profile", choices=["demo"], required=True)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument(
        "--measure-only",
        action="store_true",
        help="Сохранить полный необработанный прогон",
    )
    mode.add_argument(
        "--score",
        metavar="RUN",
        help="Повторно подсчитать законченный собственный запуск",
    )
    args = ap.parse_args()
    if not VENV.is_file():
        raise SystemExit("Выполните uv sync --project backend --frozen --group cpu-ocr")
    if Path(sys.prefix).resolve() != VENV.parents[1].resolve():
        raise SystemExit(
            subprocess.call(
                [str(VENV), str(Path(__file__).resolve()), *sys.argv[1:]], cwd=ROOT
            )
        )
    sys.path[:0] = [str(BACKEND / "src"), str(BACKEND)]
    if args.score:
        import re

        if not re.fullmatch(r"[0-9]{8}T[0-9]{12}Z", args.score):
            ap.error("Некорректный ID")
        run = REPORTS / args.score
        if run.is_symlink() or run.resolve().parent != REPORTS.resolve():
            ap.error("Недопустимый каталог прогона")
    else:
        run = REPORTS / datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        run.mkdir(parents=True, exist_ok=False)
        measure(run)
    if not args.measure_only:
        score_run(run)
    print(run)


if __name__ == "__main__":
    main()
