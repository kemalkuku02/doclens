"""Generate independent study inputs. No answer file is produced or loaded."""

import os
from pathlib import Path

import pypdfium2 as pdfium
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "var/examples"
SUPPLIER = "ООО «Демо Поставка»"


def sheet(name, title, labels, row):
    wb = Workbook()
    ws = wb.active
    ws.title = title
    ws.append(labels.split())
    ws.append(row)
    for cell in ws[1]:
        cell.font = Font(name="Arial", bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F3752")
        ws.column_dimensions[cell.column_letter].width = max(
            16, len(cell.value) + 4, len(str(ws.cell(2, cell.column).value)) + 4
        )
    for cell in ws[2]:
        if isinstance(cell.value, str):
            cell.number_format = "@"
    ws.freeze_panes = "A2"
    ws.row_dimensions[1].height = 24
    ws.row_dimensions[2].height = 22
    wb.save(OUT / name)


def invoice(path, number, price, total, tax, *, qty=10):
    page = Canvas(str(path), pagesize=(595, 842), invariant=True)
    navy = "#152C43"
    green = "#0B6A58"

    def label(x, y, txt, size=11, color=navy, right=False):
        page.setFont("Demo", size)
        page.setFillColor(color)
        (page.drawRightString if right else page.drawString)(x, 842 - y, txt)

    def rule(y):
        page.setStrokeColor("#BDCDD1")
        page.line(34, 842 - y, 561, 842 - y)

    label(35, 51, "УЧЕБНЫЙ ДОКУМЕНТ", 10, green)
    label(560, 51, "Данные вымышлены", 10, navy, True)
    rule(66)
    label(35, 115, f"Счёт № {number} от 10.03.2026", 22)
    for index, (title, value) in enumerate(
        [
            ("Основание", "Заказ № 42 от 08.03.2026"),
            ("Поставщик", SUPPLIER),
            ("ИНН", "0000000000"),
            ("Покупатель", "Магазин электроники"),
            ("Валюта", "RUB"),
        ]
    ):
        label(35, 161 + index * 29, title, 11, green)
        label(162, 161 + index * 29, value, 12)
    label(35, 335, "Товары", 16)
    label(560, 335, "НДС 20% включён в цену", 11, navy, True)
    page.setFillColor("#EBF1F4")
    page.rect(34, 842 - 386, 527, 33, stroke=0, fill=1)
    for x, head, value, right in [
        (43, "Артикул", "D-10", False),
        (114, "Наименование", "SSD 1 ТБ", False),
        (292, "Кол-во", str(qty), True),
        (340, "Ед.", "шт.", True),
        (449, "Цена", price, True),
        (550, "Сумма", total, True),
    ]:
        label(x, 374, head, 10, navy, right)
        label(x, 417, value, 12, navy, right)
    rule(439)
    label(35, 469, "Всего позиций 1")
    label(298, 469, "В том числе НДС 20%")
    label(550, 469, tax, 12, navy, True)
    label(298, 510, "Итого", 16, green)
    label(550, 510, total, 16, green, True)
    rule(752)
    label(35, 778, "Для проверки распознавания. Не подлежит оплате.", 10)
    label(560, 778, "Страница 1 из 1", 10, navy, True)
    page.showPage()
    page.save()


def register_font():
    font = os.getenv(
        "PROBE_FONT",
        "C:/Windows/Fonts/arial.ttf"
        if os.name == "nt"
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    )
    pdfmetrics.registerFont(TTFont("Demo", font))


def build():
    OUT.mkdir(exist_ok=True, parents=True)
    register_font()
    sheet(
        "order-42.xlsx",
        "Order",
        "supplier_id supplier_name supplier_inn order_number order_date currency vat_included vat_rate sku name qty unit price line_total",
        [
            "S1",
            SUPPLIER,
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
        ],
    )
    sheet(
        "receipt-8.xlsx",
        "Receipt",
        "supplier_id order_number receipt_number receipt_date sku qty unit",
        ["S1", "42", "GR-8", "2026-03-11", "D-10", 8, "шт"],
    )
    sheet(
        "receipt-2.xlsx",
        "Receipt",
        "supplier_id order_number receipt_number receipt_date sku qty unit",
        ["S1", "42", "GR-2", "2026-03-12", "D-10", 2, "шт"],
    )
    sheet(
        "receipt-time.xlsx",
        "Receipt",
        "supplier_id order_number receipt_number receipt_date sku qty unit",
        ["S1", "42", "GR-T", "2026-03-10T01:05:00.001034+05:30", "D-10", 10, "шт"],
    )
    invoice(OUT / "invoice-6.pdf", "149", "5 200,00", "31 200,00", "5 200,00", qty=6)
    invoice(OUT / "invoice-4.pdf", "150", "5 200,00", "20 800,00", "3 466,67", qty=4)
    invoice(OUT / "invoice-a.pdf", "147", "5 200,00", "52 000,00", "8 666,67")
    invoice(OUT / "invoice-c.pdf", "148", "5 700,00", "57 000,00", "9 500,00")
    with pdfium.PdfDocument(OUT / "invoice-a.pdf") as pdf:
        pdf[0].render(scale=2.2).to_pil().save(OUT / "scan-a.png")
    print("Учебный комплект", OUT)


if __name__ == "__main__":
    build()
