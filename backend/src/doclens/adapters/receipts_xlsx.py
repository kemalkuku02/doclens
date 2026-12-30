"""Fixed warehouse template. Worksheet parsing only in the isolated process."""

import re
from datetime import UTC, datetime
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


def receipt_time(value: str) -> dict[str, str]:
    """A date uses the organisation's zone. Never guess a missing offset."""
    if len(value) == 10:
        return {"receipt_date": iso(value, "D2"), "time_precision": "day"}
    if re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?"
        r"(?:Z|[+-](?:(?:0[0-9]|1[0-3]):[0-5][0-9]|14:00))",
        value,
    ) and not value.endswith("-00:00"):
        try:
            local = datetime.fromisoformat(value)
            return {
                "receipt_date": local.date().isoformat(),
                "time_precision": "instant",
                "source_timezone": local.isoformat()[-6:],
                "received_at": local.astimezone(UTC).isoformat(),
            }
        except (OverflowError, ValueError):
            pass
    raise issue(
        "D2",
        "Укажите дату ГГГГ-ММ-ДД или время с часовым поясом, например 2026-03-10T09:00:00+03:00",
    )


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
        **receipt_time(text(first[3], "D2")),
        "lines": lines,
        "row_count": len(lines),
    }


def preview_receipt(blob: BlobRef) -> ImportPreview:
    blob.verify()
    return ImportPreview(parse_file(blob.path, "receipt"))
