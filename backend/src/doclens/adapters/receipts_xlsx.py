"""Fixed warehouse template. Worksheet parsing only in the isolated process."""

from pathlib import Path
from typing import Any
from unicodedata import normalize

from doclens.adapters.orders_xlsx import ImportPreview, iso, issue, rows, text
from doclens.domain.money import normalize_sku, normalize_unit, quantity
from doclens.extraction.isolated import parse_file
from doclens.storage.blobs import BlobRef

HEADER = [
    "supplier_id",
    "order_number",
    "receipt_number",
    "receipt_date",
    "sku",
    "qty",
    "unit",
]


def read_receipt(path: Path) -> dict[str, Any]:
    items = rows(path, "Receipt", HEADER)
    first = items[0][:4]
    lines = []
    seen = set()
    for i, row in enumerate(items, 2):
        for j, field in enumerate("ABCD"):
            cell = f"{field}{i}"
            if row[j] != first[j]:
                raise issue(cell, "Укажите одну приёмку и один заказ во всём файле")
            text(row[j], cell)
        sku = normalize_sku(text(row[4], f"E{i}"))
        if sku in seen:
            raise issue(
                f"E{i}", "Артикул повторяется. Уточните позиции документа приёмки."
            )
        seen.add(sku)
        try:
            qty = quantity(row[5])
        except ValueError:
            raise issue(f"F{i}", "Нужно целое положительное количество") from None
        unit = normalize_unit(text(row[6], f"G{i}"))
        if unit != "шт":
            raise issue(f"G{i}", "Укажите количество в штуках")
        lines.append({"sku": sku, "qty": qty, "unit": unit, "source_row": i})
    return {
        "supplier_id": text(first[0], "A2"),
        "order_number": text(first[1], "B2"),
        "receipt_number": normalize("NFC", text(first[2], "C2")),
        "receipt_date": iso(text(first[3], "D2"), "D2"),
        "lines": lines,
        "row_count": len(lines),
    }


def preview_receipt(blob: BlobRef) -> ImportPreview:
    blob.verify()
    return ImportPreview(parse_file(blob.path, "receipt"))
