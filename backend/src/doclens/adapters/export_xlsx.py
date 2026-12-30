"""Build a self-contained, read-only report. All document strings stay literal."""

import re
from collections.abc import Sequence
from decimal import Decimal
from io import BytesIO
from typing import Any

from openpyxl import Workbook
from openpyxl.cell import Cell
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


HEADING_FONT = Font(name="Calibri", size=11, color="FFFFFF", bold=True)
BODY_FONT = Font(name="Calibri", size=11, color="183449")
HEADING_FILL = PatternFill("solid", fgColor="13685E")
BANDS = (PatternFill("solid", fgColor="FFFFFF"), PatternFill("solid", fgColor="EFF6F6"))
LEFT = Alignment(vertical="center", wrap_text=True, horizontal="left")
RIGHT = Alignment(vertical="center", wrap_text=True, horizontal="right")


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
    # append() assigns the row number in constant time. max_row scans all earlier cells.
    cells = [Cell(sheet) for _ in values]
    sheet.append(cells)
    n = cells[0].row
    for i, (cell, value) in enumerate(zip(cells, values, strict=True), 1):
        cell.font = HEADING_FONT if header else BODY_FONT
        cell.fill = HEADING_FILL if header else BANDS[n % 2]
        cell.alignment = (
            RIGHT if i in money + signed or isinstance(value, (int, Decimal)) else LEFT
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


def stock_summary(summary: Any, report: dict[str, Any]) -> None:
    revision = report["inventory"].get("ledger_revision")
    row(summary, ["Остатки при сверке", revision])
    if report["current_ledger_revision"] is not None:
        row(summary, ["Остатки при выгрузке", report["current_ledger_revision"]])
    row(
        summary,
        [
            "Время учёта",
            "Остатки приводятся до решения по этому снимку. План не резервирует товар.",
        ],
    )
    row(
        summary,
        [
            "План",
            "Распределение по партиям на листе «Движения»"
            if report["allocation_plan"]
            else "Не сформирован",
        ],
    )
    if report["stock_changed"]:
        row(summary, ["Нужна новая сверка", "После расчёта изменились остатки."])
    lines = {l["line_id"]: l for l in report["stock_lines"]}
    numbers = {
        l["receipt_line_id"]: h["receipt_number"]
        for h in report["inventory"].get("receipts", [])
        for l in h["lines"]
    }
    for issue in report["stock_warnings"]:
        line = lines.get(issue["order_line_id"], {})
        label = (
            "Конфликт возврата"
            if issue["code"] == "RETURN_CONFLICT"
            else "Конфликт распределения"
        )
        reference = numbers.get(issue["receipt_line_id"])
        value = " · ".join(
            str(x)
            for x in [
                line.get("sku"),
                reference,
                str(issue["available"]).replace("-", "−")
                + " "
                + str(line.get("unit") or ""),
            ]
            if x
        )
        row(summary, [label, value + ". Проверьте согласование."])


def stock_sheets(book: Any, report: dict[str, Any], title: str) -> None:
    """Every number comes from the same saved check. Later decisions have separate rows."""
    inventory = report["inventory"]
    stock = section(
        book,
        "Остатки",
        title,
        [17, 31, 9, 13, 13, 13, 16, 16, 16, 14, 39],
        [
            "Артикул",
            "Наименование",
            "Ед.",
            "Заказано",
            "Принято",
            "Возврат",
            "Распределено",
            "Свободно в заказе",
            "Свободно на складе",
            "Строка заказа",
            "ID строки заказа",
        ],
    )
    lots = section(
        book,
        "Партии",
        title,
        [18, 20, 16, 13, 12, 12, 15, 12, 13, 31, 39, 39, 66, 35, 18, 24],
        [
            "Артикул",
            "Приёмка",
            "Дата приёмки",
            "Строка XLSX",
            "Принято",
            "Возврат",
            "Распределено",
            "Свободно",
            "Ревизия",
            "Проведено",
            "ID партии",
            "ID приёмки",
            "SHA-256 накладной",
            "Получено (UTC)",
            "Точность",
            "Зона источника",
        ],
    )
    moves = section(
        book,
        "Движения",
        title,
        [20, 10, 16, 19, 12, 12, 12, 30, 39, 39, 39, 39],
        [
            "Событие",
            "№ счёта, строка",
            "Артикул",
            "Приёмка",
            "Строка XLSX",
            "Кол-во",
            "Ревизия",
            "Время",
            "ID партии",
            "ID решения",
            "ID движения",
            "Сторно для ID",
        ],
    )
    lines = {line["line_id"]: line for line in report["stock_lines"]}
    invoice = {item["line_id"]: item for item in report["lines"]}
    sources = {
        l["receipt_line_id"]: (h, l)
        for h in inventory.get("receipts", [])
        for l in h["lines"]
    }
    for item in report["stock"]:
        line = lines[item["order_line_id"]]
        free = item["receipt_available"]
        row(
            stock,
            [
                line["sku"],
                line["name"],
                line["unit"],
                item["ordered_qty"],
                item["received_qty"],
                item["returned_qty"],
                item["allocated_qty"],
                item["order_available"],
                "Нет данных" if free is None else free,
                line.get("source_row"),
                line["line_id"],
            ],
        )
        for lot in item["lots"]:
            header, source = sources[lot["receipt_line_id"]]
            row(
                lots,
                [
                    line["sku"],
                    header["receipt_number"],
                    header["receipt_date"],
                    source["source_row"],
                    lot["received_qty"],
                    lot["returned_qty"],
                    lot["allocated_qty"],
                    lot["available"],
                    header["ledger_revision"],
                    header["posted_at"],
                    lot["receipt_line_id"],
                    lot["receipt_id"],
                    header["source_hash"],
                    header["received_at"],
                    "Точное время" if header["time_precision"] == "instant" else "День",
                    header["source_timezone"],
                ],
            )

    def movement(label: str, part: dict[str, Any], decision: dict[str, Any]) -> None:
        header, source = sources[part["receipt_line_id"]]
        row(
            moves,
            [
                label,
                invoice[part["invoice_line_id"]]["position"],
                lines[part["order_line_id"]]["sku"],
                header["receipt_number"],
                source["source_row"],
                part["qty"],
                decision.get("ledger_revision", inventory.get("ledger_revision")),
                decision.get("posted_at", report["as_of"]),
                part["receipt_line_id"],
                decision.get("id"),
                part.get("allocation_id") or part.get("reversal_id"),
                part.get("reversed_id"),
            ],
        )

    for part in report["allocation_plan"]:
        movement("План", part, {})
    for decision in report["decisions"]:
        for part in decision.get("allocations", []):
            movement("Согласовано", part, decision)
        for part in decision.get("reversals", []):
            movement("Сторно", part, decision)
    if inventory.get("returns"):
        returns = section(
            book,
            "Возвраты",
            title,
            [16, 20, 20, 14, 12, 13, 29, 30, 48, 38, 38],
            [
                "Артикул",
                "Приёмка",
                "Возврат",
                "Строка XLSX",
                "Кол-во",
                "Ревизия",
                "Время возврата",
                "Проведено",
                "Основание",
                "ID возврата",
                "ID партии",
            ],
        )
        for event in inventory["returns"]:
            header, source = sources[event["receipt_line_id"]]
            row(
                returns,
                [
                    lines[source["order_line_id"]]["sku"],
                    header["receipt_number"],
                    event["return_number"],
                    source["source_row"],
                    event["qty"],
                    event["ledger_revision"],
                    event["returned_at"],
                    event["posted_at"],
                    event["reason"],
                    event["return_id"],
                    event["receipt_line_id"],
                ],
            )


def workbook(report: dict[str, Any]) -> bytes:
    warehouse = "inventory" in report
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
        (
            "Статус на дату",
            "Исторический срез · только чтение"
            if report.get("historical")
            else LABEL[report["freshness"]],
        ),
        ("Сверка", LABEL[report["check_status"]]),
        ("Решение", LABEL[report["decision_status"]]),
        ("Открытые вопросы", len(report["open_questions"])),
        (
            "Режим",
            "Заказ и счёт · без проверки приёмок"
            if report["mode"] == "two_way"
            else "Заказ, счёт и приёмки"
            if warehouse
            else "Склад не проверялся · версия 1.0",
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
    if warehouse:
        stock_summary(summary, report)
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
        [9, 18, 40, 12, 14, 15, 12, 16, 16, 19, 17, 17, 18, 12]
        + ([13] if warehouse else []),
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
        ]
        + (["Покрыто"] if warehouse else []),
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
            ]
            + ([line["covered"]] if warehouse else []),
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
    open_ids = {q["id"] for q in report["open_questions"]}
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
                "Открыт" if f["id"] in open_ids else "Согласован",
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
                "Пересмотр после возврата"
                if e["command"] == "allocation_review"
                else actions.get(event.get("decision"), e["command"]),
                e.get("return_number") or e.get("path"),
                e.get("previous_value"),
                e.get("qty", e.get("value")),
                e["reason"],
                e.get("return_id") or e["after_ref"],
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
    if warehouse:
        stock_sheets(book, report, title)
    for sheet in book.worksheets[1:]:
        sheet.auto_filter.ref = (
            f"A2:{get_column_letter(sheet.max_column)}{sheet.max_row}"
        )
    output = BytesIO()
    book.save(output)
    return output.getvalue()
