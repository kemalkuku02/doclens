"""Disposable browser test profile. The test owns its storage and never seeds another profile."""

import argparse
import hashlib
import json
import re
import sys
from decimal import Decimal
from pathlib import Path

from dev import ROOT, make_test, stack
from dev import discard_test as finish


def start(run, case):
    make_test(run)
    try:
        path = ROOT / "var/examples/invoice-a.pdf"
        if not path.is_file():
            raise SystemExit(
                "Сначала создайте учебный комплект scripts/build_examples.py"
            )
        if case == "duplicate":
            sys.path.insert(0, str(ROOT / "backend"))
            from tests.support.assets import ORDER_ROW, book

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


def verify_warehouse(book, doc, summary):
    def records(name):
        return list(book[name].iter_rows(min_row=3, values_only=True))

    assert summary["Остатки при сверке"] == doc["input_versions"]["ledger_revision"]
    assert summary.get("Остатки при выгрузке") == doc["current_ledger_revision"]
    if doc["historical"]:
        assert "Исторический" in summary["Статус на дату"]
    if doc["amounts"]:
        assert Decimal(str(summary["Отклонение цены"])) == Decimal(
            doc["amounts"]["price_delta"]
        )
        assert Decimal(str(summary["Отклонение количества"])) == Decimal(
            doc["amounts"]["quantity_delta"]
        )
    assert [r[14] for r in records("Строки")] == [
        line["covered"] for line in doc["lines"]
    ]
    for row, line in zip(records("Остатки"), doc["stock"], strict=True):
        assert row[10] == line["order_line_id"]
        assert row[3:8] == tuple(
            line[k]
            for k in (
                "ordered_qty",
                "received_qty",
                "returned_qty",
                "allocated_qty",
                "order_available",
            )
        )
        assert row[8] == (
            "Нет данных"
            if line["receipt_available"] is None
            else line["receipt_available"]
        )
    original = {
        r["receipt_line_id"]: (item, r)
        for item in doc["inventory"]["receipts"]
        for r in item["lines"]
    }
    lots = [lot for line in doc["stock"] for lot in line["lots"]]
    for row, lot in zip(records("Партии"), lots, strict=True):
        header, source = original[lot["receipt_line_id"]]
        assert row[1:4] == (
            header["receipt_number"],
            header["receipt_date"],
            source["source_row"],
        )
        assert row[8:10] == (header["ledger_revision"], header["posted_at"])
        assert row[4:8] == tuple(
            lot[k]
            for k in ("received_qty", "returned_qty", "allocated_qty", "available")
        )
        assert row[10:] == (
            lot["receipt_line_id"],
            lot["receipt_id"],
            header["source_hash"],
            header["received_at"],
            "Точное время" if header["time_precision"] == "instant" else "День",
            header["source_timezone"],
        )
    expected = [("План", p, None) for p in doc["allocation_plan"]]
    for event in doc["decisions"]:
        for label, key in [("Согласовано", "allocations"), ("Сторно", "reversals")]:
            expected.extend((label, p, event["id"]) for p in event.get(key, []))
    for row, (label, p, decision) in zip(records("Движения"), expected, strict=True):
        assert row[0] == label and row[5] == p["qty"]
        assert row[8:] == (
            p["receipt_line_id"],
            decision,
            p.get("allocation_id") or p.get("reversal_id"),
            p.get("reversed_id"),
        )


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
        if doc["mode"] == "three_way":
            verify_warehouse(workbook, doc, summary)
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
        elif (ROOT / "var" / ("test_" + args.run)).exists():
            # A regular startup failure already cleaned up. A timeout may leave
            # resources behind. discard_test independently verifies the owner marker.
            finish(args.run)
