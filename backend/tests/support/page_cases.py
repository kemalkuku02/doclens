"""Two-page synthetic supplier form, repeated SKU, continuation and subtotal."""

import os

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas


def pages_pdf(folder, *, ambiguous=False):
    target = folder / "two-page.pdf"
    font = os.getenv(
        "PROBE_FONT",
        "C:/Windows/Fonts/arial.ttf"
        if os.name == "nt"
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    )
    pdfmetrics.registerFont(TTFont("TwoPage", font))
    c = Canvas(str(target), pagesize=(600, 820), invariant=True)

    def write(x, y, text):
        c.setFont("TwoPage", 10)
        c.drawString(x, 820 - y, text)

    def header(y):
        for x, text in zip(
            [35, 123, 296, 344, 425, 512],
            ["Код", "Наименование", "Ед.", "Кол-во", "Цена", "Сумма"],
            strict=True,
        ):
            write(x, y, text)

    def line(y):
        for x, text in zip(
            [35, 123, 296, 344, 425, 512],
            ["X-37", "Кабель", "шт.", "2", "15,00", "30,00"],
            strict=True,
        ):
            write(x, y, text)

    for i, title in enumerate(
        [
            "Счёт № 107 от 10.10.2026",
            "Поставщик ООО Весна",
            "ИНН 0123456789",
            "Валюта RUB",
            "Без НДС",
        ]
    ):
        write(35, 65 + i * 20, title)
    header(190)
    line(723)
    write(440, 760, "Промежуточный итог 30,00")
    write(464, 798, "Страница 1 из 2")
    c.showPage()
    header(47)
    write(123, 68, "Возможная позиция" if ambiguous else "для помещения")
    line(104)
    write(35, 130, "Всего позиций 2")
    write(420, 156, "Итого 60,00")
    write(464, 798, "Страница 2 из 2")
    c.save()
    return target


def large_invoice(folder, *, count=1000):
    """Fifty positions on each page. The last pages use the same repeated header."""
    font = os.getenv(
        "PROBE_FONT",
        "C:/Windows/Fonts/arial.ttf"
        if os.name == "nt"
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    )
    pdfmetrics.registerFont(TTFont("LargeForm", font))
    path = folder / f"positions-{count}.pdf"
    page = Canvas(str(path), pagesize=(595, 940), invariant=True)
    total_pages = (count + 49) // 50
    for n in range(total_pages):
        page.setFont("LargeForm", 10)
        page.setFillColor("#152C43")
        if not n:
            for i, text in enumerate(
                [
                    "Счёт № 0000087 от 10.10.2026",
                    "Поставщик ООО Весна",
                    "ИНН 0123456789",
                    "Валюта RUB",
                    "Без НДС",
                ]
            ):
                page.drawString(33, 915 - 16 * i, text)

        def line(y, values):
            for x, value in zip((33, 116, 302, 355, 422, 503), values, strict=True):
                page.drawString(x, y, value)

        line(822, ["Код", "Наименование", "Ед.", "Кол-во", "Цена", "Сумма"])
        for i in range(50):
            index = n * 50 + i + 1
            if index > count:
                break
            price = f"{1000 + index},00"
            line(
                798 - 14 * i,
                [f"R-{index:04}", "Кабель монтажный", "шт.", "1", price, price],
            )
        if n == total_pages - 1:
            page.drawString(33, 82, f"Всего позиций {count}")
            page.drawString(
                420, 60, f"Итого {1000 * count + count * (count + 1) // 2},00"
            )
        page.drawString(432, 24, f"Страница {n + 1} из {total_pages}")
        page.showPage()
    page.save()
    return path
