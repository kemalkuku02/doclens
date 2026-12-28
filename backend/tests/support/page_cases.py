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
