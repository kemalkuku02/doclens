"""Blank native XLSX templates. No demonstration data or remote content."""

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from doclens.adapters.orders_xlsx import HEADER

HINTS = {
    "supplier_id": "Текстовый код из карточки поставщика",
    "supplier_name": "Название поставщика",
    "supplier_inn": "ИНН текстом, 10 или 12 цифр",
    "order_number": "Номер заказа текстом, включая ведущие нули",
    "receipt_number": "Номер приёмки текстом, включая ведущие нули",
    "receipt_date": "Дата ГГГГ-ММ-ДД или точное время с часовым поясом, например 2026-03-10T09:00:00+03:00",
    "order_date": "Дата заказа в формате ГГГГ-ММ-ДД",
    "currency": "Валюта заказа, RUB",
    "vat_included": "yes для цены с НДС, no для цены без НДС",
    "vat_rate": "Ставка НДС текстом с двумя знаками после точки. При no оставьте пустой",
    "sku": "Артикул текстом",
    "name": "Наименование позиции",
    "qty": "Целое положительное число",
    "unit": "Штуки",
    "price": "Цена за единицу текстом с двумя знаками после точки",
    "line_total": "Сумма строки текстом с двумя знаками после точки, без формул",
}


def template(title: str = "Order", columns: list[str] | None = None) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = title
    sheet.freeze_panes = "B2"
    sheet.row_dimensions[1].height = 30
    for i, heading in enumerate(columns or HEADER, 1):
        col = get_column_letter(i)
        field = sheet.cell(1, i, heading)
        field.font = Font(name="Calibri", bold=True, color="FFFFFF")
        field.fill = PatternFill("solid", fgColor="13685E")
        field.alignment = Alignment(vertical="center", indent=1)
        sheet.column_dimensions[col].width = (
            35
            if heading in {"name", "supplier_name", "receipt_date"}
            else max(17, len(heading) + 6)
        )
        sheet.column_dimensions[col].number_format = "0" if heading == "qty" else "@"
        if heading in {"vat_included", "qty"}:
            validation = (
                DataValidation(type="list", formula1='"yes,no"')
                if heading == "vat_included"
                else DataValidation(
                    type="whole",
                    operator="between",
                    formula1="1",
                    formula2="1000000000",
                )
            )
            validation.error = HINTS[heading]
            validation.showErrorMessage = True
        else:
            validation = DataValidation()
        validation.prompt = HINTS[heading]
        validation.promptTitle = heading
        validation.showInputMessage = True
        sheet.add_data_validation(validation)
        validation.add(f"{col}2:{col}1001")
    out = BytesIO()
    book.save(out)
    return out.getvalue()
