"""Build a self-contained, read-only report. All document strings stay literal."""

import re
from collections.abc import Sequence
from decimal import Decimal
from io import BytesIO
from typing import Any

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
MONEY = "#,##0.00;[Red]-#,##0.00;0.00"
SIGNED = "+#,##0.00;[Red]-#,##0.00;0.00"
LABEL = {
    "matched": "Совпало",
    "blocked": "Требуется проверка",
    "not_run": "Без сверки с заказом",
    "differences": "Расхождения",
    "pending": "Ожидает решения",
    "accepted": "Согласован",
    "disputed": "Оспорен",
    "current": "Действующий",
    "superseded": "Исторический",
    "stale": "Устаревший",
}


def literal(cell: Any, value: str) -> None:
    clean = CONTROL.sub("�", value)
    cell.value = clean
    cell.data_type = "s"
    cell.number_format = "@"
    if clean.lstrip().startswith(("=", "+", "-", "@")):
        cell.quotePrefix = True


def row(
    sheet: Any,
    values: Sequence[Any],
    *,
    money: tuple[int, ...] = (),
    signed: tuple[int, ...] = (),
    header: bool = False,
) -> None:
    n = sheet.max_row + 1
    for i, value in enumerate(values, 1):
        cell = sheet.cell(n, i)
        cell.font = Font(
            name="Calibri", size=11, color="FFFFFF" if header else "183449", bold=header
        )
        cell.fill = PatternFill(
            "solid", fgColor="13685E" if header else ("EFF6F6" if n % 2 else "FFFFFF")
        )
        cell.alignment = Alignment(
            vertical="center",
            wrap_text=True,
            horizontal="right" if i in money + signed else "left",
        )
        if value is None:
            continue
        if i in money + signed:
            amount = Decimal(value)
            if len(amount.as_tuple().digits) > 15:
                literal(cell, str(value))
                cell.comment = Comment(
                    "Сохранено текстом для точности до копейки", "DocLens"
                )
            else:
                cell.value = amount
                cell.number_format = SIGNED if i in signed else MONEY
        elif isinstance(value, str):
            literal(cell, value)
        else:
            cell.value = value
    if header:
        sheet.row_dimensions[n].height = 30


def section(
    book: Any, title: str, subtitle: str, widths: list[int], headers: list[str]
) -> Any:
    sheet = book.create_sheet(title)
    sheet.sheet_view.showGridLines = False
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    for i, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(i)].width = width
    sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(widths))
    top = sheet["A1"]
    literal(top, "DocLens   /   " + title + "     ·     " + subtitle)
    top.font = Font(name="Calibri", size=14, bold=True, color="FFFFFF")
    top.fill = PatternFill("solid", fgColor="143249")
    top.alignment = Alignment(vertical="center", indent=1, wrap_text=True)
    sheet.row_dimensions[1].height = 40
    row(sheet, headers, header=True)
    sheet.freeze_panes = "B3"
    sheet.print_title_rows = "1:2"
    return sheet


def workbook(report: dict[str, Any]) -> bytes:
    book = Workbook()
    book.remove(book.active)
    book.properties.creator = "DocLens"
    invoice = report["invoice"]
    order = report["order"]
    title = f"Счёт № {invoice.get('number') or '—'}   ·   {report['as_of']}"
    summary = section(book, "Сводка", title, [32, 65], ["Параметр", "Значение"])
    for key, value in [
        ("ID проверки", report["check_id"]),
        ("Срез", report["as_of"]),
        ("Создан", report["generated_at"]),
        ("Версия счёта", report["revision"]),
        ("Версия решения", report.get("decision_version", 0)),
        ("Правила", report["policy_version"]),
        ("Статус на дату", LABEL[report["freshness"]]),
        ("Сверка", LABEL[report["check_status"]]),
        ("Решение", LABEL[report["decision_status"]]),
        ("Открытые вопросы", len(report["open_questions"])),
        (
            "Режим",
            "Заказ и счёт · без проверки приёмок"
            if report["mode"] == "two_way"
            else "Заказ, счёт и приёмки",
        ),
        (
            "Полнота",
            "Итог не рассчитан" if report["is_partial"] else "Все позиции проверены",
        ),
        ("Поставщик", invoice.get("supplier_name")),
        ("ИНН", invoice.get("supplier_inn")),
        ("Счёт", invoice.get("number")),
        ("Дата счёта", invoice.get("date")),
        ("Заказ", order.get("number")),
        ("Версия заказа", order.get("version_no")),
        ("Валюта", report["currency"]),
    ]:
        row(summary, [key, value])
    for warning in report.get("diagnostics", []):
        row(summary, ["Примечание", warning])
    row(summary, ["Сумма счёта", invoice.get("total")], money=(2,))
    row(summary, ["В том числе НДС", invoice.get("vat_total")], money=(2,))
    amounts = report["amounts"] or {}
    for key, value in [
        ("Отклонение цены", amounts.get("price_delta")),
        ("Отклонение количества", amounts.get("quantity_delta")),
        ("Увеличение", report.get("positive")),
        ("Уменьшение", report.get("negative")),
        ("Сумма к проверке", amounts.get("total_delta")),
    ]:
        row(summary, [key, value], signed=(2,))
    for skip in report["skipped"]:
        row(summary, ["Пропущено · " + skip["path"], skip["reason"]])
    items = section(
        book,
        "Строки",
        title,
        [9, 18, 40, 12, 14, 15, 12, 16, 16, 19, 17, 17, 18, 12],
        [
            "№",
            "Артикул",
            "Наименование",
            "Ед.",
            "Кол-во",
            "Строка XLSX",
            "Заказано",
            "Цена заказа",
            "Цена счёта",
            "Сумма строки",
            "Δ цены",
            "Δ количества",
            "Δ всего",
            "Стр.",
        ],
    )
    for line in report["lines"]:
        delta = line["amounts"] or {}
        row(
            items,
            [
                line["position"],
                line.get("sku"),
                line.get("name"),
                line.get("unit"),
                line.get("qty"),
                line["order_row"],
                line["order_qty"],
                line["order_price"],
                line.get("price"),
                line.get("line_total"),
                delta.get("price_delta"),
                delta.get("quantity_delta"),
                delta.get("total_delta"),
                ", ".join(map(str, line["pages"])),
            ],
            money=(8, 9, 10),
            signed=(11, 12, 13),
        )
    questions = section(
        book,
        "Вопросы",
        title,
        [33, 37, 48, 20, 20, 20, 11, 20, 52],
        [
            "Код",
            "Поле",
            "Пояснение",
            "Ожидалось",
            "В документе",
            "Δ по позиции",
            "Стр.",
            "Состояние",
            "Основание исключения",
        ],
    )
    reasons = (
        report["decisions"][-1]["reason_by_finding"]
        if report["decisions"] and report["decision_status"] == "accepted"
        else {}
    )
    for f in report["findings"]:
        row(
            questions,
            [
                f["code"],
                f["path"],
                f["explanation"],
                f.get("expected"),
                f.get("actual"),
                f.get("total_delta"),
                ", ".join(str(e["page_no"]) for e in f.get("evidence_refs", [])),
                "Открыт" if f in report["open_questions"] else "Согласован",
                reasons.get(f["id"]),
            ],
            signed=(6,),
        )
    history = section(
        book,
        "История",
        title,
        [35, 24, 27, 38, 21, 21, 42, 45],
        [
            "Время",
            "Сотрудник",
            "Действие",
            "Поле",
            "До правки",
            "После правки",
            "Основание",
            "Связанный объект",
        ],
    )
    recorded = {d["id"]: d for d in report["decisions"]}
    issues = {f["id"]: f for f in report["findings"]}
    actions = {
        "accepted": "Счёт согласован",
        "disputed": "Счёт оспорен",
        "reversed": "Решение отменено",
    }
    for e in report["history"]:
        event = recorded.get(e["after_ref"], {})
        row(
            history,
            [
                str(e["created_at"]),
                e["login"] or "DocLens",
                actions.get(event.get("decision"), e["command"]),
                e.get("path"),
                e.get("previous_value"),
                e.get("value"),
                e["reason"],
                e["after_ref"],
            ],
        )
        # A reversal closes the exception but must not erase the earlier operator's justification.
        for key, reason in event.get("reason_by_finding", {}).items():
            issue = issues[key]
            row(
                history,
                [
                    str(e["created_at"]),
                    e["login"],
                    "Принято исключение",
                    issue["path"],
                    issue.get("expected"),
                    issue.get("actual"),
                    reason,
                    key,
                ],
            )
    for sheet in (items, questions, history):
        sheet.auto_filter.ref = (
            f"A2:{get_column_letter(sheet.max_column)}{sheet.max_row}"
        )
    output = BytesIO()
    book.save(output)
    return output.getvalue()
