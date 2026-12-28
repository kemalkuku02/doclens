"""Disposable browser test profile. The test owns its storage and never seeds another profile."""

import argparse
import hashlib
import json
import re
import sys
from decimal import Decimal
from pathlib import Path

from dev import ROOT, stack


def finish(run):
    folder = ROOT / "var" / ("test_" + run)
    stack("discard-test", "test", run, browser=True)
    for name in ["e2e", "password"]:
        (folder / name).unlink(missing_ok=True)
    folder.rmdir()


def start(run, case):
    folder = ROOT / "var" / ("test_" + run)
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    (folder / "e2e").write_text("doclens_test_" + run)
    stack("prepare", "test", run, browser=True)
    try:
        path = ROOT / "var/examples/invoice-a.pdf"
        if not path.is_file():
            raise SystemExit(
                "Сначала создайте учебный комплект scripts/build_examples.py"
            )
        if case == "duplicate":
            sys.path.insert(0, str(ROOT / "backend"))
            from tests.support.assets import book, ORDER_ROW

            (path.parent / "repeated.xlsx").write_bytes(book(extra=ORDER_ROW))
        if case == "large":
            sys.path.insert(0, str(ROOT / "backend"))
            from tests.support.page_cases import large_invoice

            large_invoice(path.parent)
        if case == "pages":
            sys.path.insert(0, str(ROOT / "backend"))
            from tests.support.page_cases import pages_pdf

            pages_pdf(path.parent)
        replay = (
            hashlib.sha256(path.read_bytes()).hexdigest() + ":5700.00"
            if case == "B"
            else ""
        )
        url = stack("up", "test", run, browser=True, replay=replay)
        code = stack("login", "test", run, browser=True, replay=replay)
        print(json.dumps({"url": url, "code": code}))
    except BaseException:
        finish(run)
        raise


def verify(book: Path, report: Path):
    from openpyxl import load_workbook

    doc = json.loads(report.read_text(encoding="utf-8"))
    workbook = load_workbook(book, read_only=True)
    try:
        summary = dict(workbook["Сводка"].iter_rows(min_row=3, values_only=True))
        assert summary["ID проверки"] == doc["check_id"]
        assert summary["Открытые вопросы"] == len(doc["open_questions"])
        assert Decimal(str(summary["Сумма счёта"])) == Decimal(doc["invoice"]["total"])
        if doc["amounts"]:
            assert Decimal(str(summary["Сумма к проверке"])) == Decimal(
                doc["amounts"]["total_delta"]
            )
        else:
            assert summary["Сумма к проверке"] is None
        if "Симуляция ошибки OCR" in doc.get("diagnostics", []):
            assert summary["Примечание"] == "Симуляция ошибки OCR"
        assert not any(c.data_type == "f" for s in workbook for row in s for c in row)
    finally:
        workbook.close()


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "verify":
        verify(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        p = argparse.ArgumentParser()
        p.add_argument("command", choices=["start", "stop"])
        p.add_argument("run")
        p.add_argument(
            "case",
            nargs="?",
            default="A",
            choices=["A", "B", "C", "D", "E", "scan", "pages", "duplicate", "large"],
        )
        args = p.parse_args()
        if not re.fullmatch(r"[a-f0-9]{12}", args.run):
            p.error("Укажите допустимое имя временного профиля")
        if args.command == "start":
            start(args.run, args.case)
        else:
            finish(args.run)
