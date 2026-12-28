"""Fixed template reader. Only the child process opens untrusted workbooks."""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from doclens.application.errors import Problem
from doclens.domain.money import (
    format_money,
    included_vat,
    json_money,
    line_amount,
    normalize_sku,
    normalize_unit,
    parse_rate,
    quantity,
)
from doclens.extraction.ingest import invalid, limit

HEADER = [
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


@dataclass(frozen=True)
class ImportPreview:
    data: dict[str, Any]


def issue(cell: str, message: str) -> Problem:
    return Problem(422, "INVALID_CELL", message, cell=cell)


def text(value: Any, cell: str) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 512
        or "\x00" in value
    ):
        raise issue(cell, "Укажите непустое текстовое значение до 512 символов")
    return value.strip()


def iso(value: str, cell: str) -> str:
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise issue(cell, "Укажите дату в формате ГГГГ-ММ-ДД")


def rows(path: Path, title: str, header: list[str]) -> list[list[Any]]:
    try:
        with path.open("rb") as file:
            book = load_workbook(
                file, read_only=True, data_only=False, keep_links=False
            )
            try:
                if book.sheetnames != [title]:
                    raise issue("A1", "Оставьте один лист " + title)
                sheet = book[title]
                sheet.reset_dimensions()
                result = []
                for index, row in enumerate(sheet.iter_rows(), 1):
                    if index > 1001:
                        raise limit("В таблице больше 1 000 товарных строк")
                    if len(row) > len(header):
                        raise issue(
                            f"{get_column_letter(len(header) + 1)}{index}",
                            "Лишняя колонка",
                        )
                    for col, c in enumerate(row, 1):
                        if c.data_type in ("f", "e", "d", "b"):
                            raise issue(
                                f"{get_column_letter(col)}{index}",
                                "Нужны значения в формате шаблона",
                            )
                    fields = [c.value for c in row] + [None] * (len(header) - len(row))
                    if index == 1:
                        for col, (label, required) in enumerate(
                            zip(fields, header, strict=True), 1
                        ):
                            if label != required:
                                raise issue(
                                    f"{get_column_letter(col)}1",
                                    "Ожидается колонка " + required,
                                )
                    else:
                        result.append(fields)
            finally:
                book.close()
    except Problem:
        raise
    except Exception:  # noqa: BLE001 - openpyxl errors include input text
        raise invalid() from None
    if not result:
        raise issue("A2", "Добавьте товарные строки")
    return result


def read_order(path: Path, *, keep_repeated: bool = False) -> dict[str, Any]:
    items = rows(path, "Order", HEADER)
    lines = []
    seen = set()
    repeated: set[str] = set()
    total = Decimal("0.00")
    first = items[0][:8]
    for i, values in enumerate(items, 2):
        for j, (value, original) in enumerate(zip(values[:8], first, strict=True), 1):
            cell = f"{get_column_letter(j)}{i}"
            if value != original:
                raise issue(cell, "Реквизиты заказа должны совпадать во всех строках")
            if j < 8:
                text(value, cell)
        sku = normalize_sku(text(values[8], f"I{i}"))
        if sku in seen:
            if not keep_repeated:
                raise Problem(
                    422,
                    "REPEATED_SKU",
                    "Артикул повторяется. Проверьте каждую позицию.",
                    cell=f"I{i}",
                )
            repeated.add(sku)
        seen.add(sku)
        name = text(values[9], f"J{i}")
        try:
            qty = quantity(values[10])
        except ValueError:
            raise issue(f"K{i}", "Нужно целое положительное количество") from None
        unit = normalize_unit(text(values[11], f"L{i}"))
        if unit != "шт":
            raise issue(f"L{i}", "Укажите количество в штуках")
        try:
            price = json_money(values[12])
        except ValueError:
            raise issue(f"M{i}", "Цена должна быть текстом, например 125.00") from None
        try:
            amount = json_money(values[13])
            if amount != line_amount(price, qty):
                raise issue(
                    f"N{i}", "Сумма строки не равна произведению количества и цены"
                )
            total += amount
            format_money(total)
        except ValueError:
            raise issue(
                f"N{i}", "Укажите допустимую сумму текстом с двумя знаками"
            ) from None
        lines.append(
            {
                "sku": sku,
                "name": name,
                "qty": qty,
                "unit": unit,
                "price": format_money(price),
                "line_total": format_money(amount),
                "vat_rate": first[7],
                "source_row": i,
            }
        )
    supplier, name, inn, number, when, currency, vat = (
        str(v).strip() for v in first[:7]
    )
    if not re.fullmatch(r"[0-9]{10}(?:[0-9]{2})?", inn):
        raise issue("C2", "ИНН должен состоять из 10 или 12 цифр и храниться как текст")
    if currency != "RUB":
        raise issue("F2", "Поддерживается только RUB")
    if vat not in ("yes", "no"):
        raise issue("G2", "Укажите yes для включённого НДС или no для режима без НДС")
    tax = None
    if vat == "yes":
        try:
            tax = format_money(included_vat(total, parse_rate(first[7])))
        except ValueError:
            raise issue("H2", "Укажите ставку НДС текстом с двумя знаками") from None
    elif first[7] is not None:
        raise issue("H2", "Для режима без НДС оставьте ставку пустой")
    return {
        "supplier_id": supplier,
        "supplier_name": name,
        "supplier_inn": inn,
        "number": number,
        "date": iso(when, "E2"),
        "currency": currency,
        "vat_included": vat == "yes",
        "vat_total": tax,
        "total": format_money(total),
        "lines": lines,
        "row_count": len(lines),
        "repeated_skus": sorted(repeated),
    }


def preview_order(blob: Any, *, keep_repeated: bool = False) -> ImportPreview:
    from doclens.extraction.isolated import parse_file

    blob.verify()
    return ImportPreview(
        parse_file(blob.path, "order", options={"keep_repeated": keep_repeated})
    )
