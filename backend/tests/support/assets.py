import os
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[3]
SAMPLES = ROOT / "samples" if (ROOT / "samples").is_dir() else ROOT / "var/examples"
SAMPLES = Path(os.getenv("DOCLENS_TEST_INPUTS", SAMPLES))
ORDER_HEADER = [
    "supplier_id",
    "supplier_name",
    "supplier_inn",
    "order_number",
    "order_date",
    "currency",
    "vat_included",
    "vat_rate",
    "sku",
    "name",
    "qty",
    "unit",
    "price",
    "line_total",
]
ORDER_ROW = [
    "S1",
    "ООО «Демо Поставка»",
    "0000000000",
    "42",
    "2026-03-08",
    "RUB",
    "yes",
    "20.00",
    "D-10",
    "SSD 1 ТБ",
    10,
    "шт",
    "5200.00",
    "52000.00",
]


def book(changes=None, extra=None):
    wb = Workbook()
    ws = wb.active
    ws.title = "Order"
    ws.append(ORDER_HEADER)
    ws.append(ORDER_ROW)
    if extra:
        ws.append(extra)
    for cell, value in (changes or {}).items():
        ws[cell] = value
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


@lru_cache(maxsize=1)
def order_data():
    # A clean checkout contains no original files. Use independently authored synthetic data in CI.
    path = SAMPLES / "order-42.xlsx"
    return path.read_bytes() if path.exists() else book()


RECEIPT_HEADER = [
    "supplier_id",
    "order_number",
    "receipt_number",
    "receipt_date",
    "sku",
    "qty",
    "unit",
]


def receipt_book(number="GR-8", qty=8, *, edits=None, extra=()):
    wb = Workbook()
    ws = wb.active
    ws.title = "Receipt"
    ws.append(RECEIPT_HEADER)
    ws.append(["S1", "42", number, "2026-03-11", "D-10", qty, "шт"])
    for row in extra:
        ws.append(row)
    for cell, value in (edits or {}).items():
        ws[cell] = value
    data = BytesIO()
    wb.save(data)
    return data.getvalue()
