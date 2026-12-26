"""Development only. Ground truth stays outside the extractor."""

import os
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import pypdfium2 as pdfium
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas


@dataclass
class Example:
    path: Path
    page: int
    price: str
    polygon: list[list[float]]


def build(folder: Path) -> list[Example]:
    font = os.getenv(
        "PROBE_FONT",
        "C:/Windows/Fonts/arial.ttf"
        if os.name == "nt"
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    )
    pdfmetrics.registerFont(TTFont("Probe", font))
    cases = []
    for i, price in enumerate(["1818,00", "8008,00", "1001,00", "6858,00"]):
        path = folder / f"text{i}.pdf"
        pdf = Canvas(str(path), pagesize=(500, 380), invariant=True)
        page = 2 if i == 1 else 1
        size = 8 if i == 2 else 15
        for n in range(page):
            pdf.setFont("Probe", 18)
            pdf.drawString(35, 330, f"Учебный счёт № {100 + i}    Страница {n + 1}")
            pdf.setFont("Probe", size)
            for x, label, value in zip(
                [35, 170, 290, 390],
                ["Артикул", "Количество", "Цена", "Сумма"],
                ["АB-0О8", "1", price, price],
                strict=True,
            ):
                pdf.drawString(x, 270, label)
                pdf.drawString(x, 230, value)
            pdf.showPage()
        pdf.save()
        poly = [[0.57, 0.35], [0.75, 0.35], [0.75, 0.42], [0.57, 0.42]]
        cases.append(Example(path, page, price, poly))
    for kind in ("scan", "photo"):
        for i, case in enumerate(cases[:4]):
            with pdfium.PdfDocument(case.path) as doc:
                img = np.array(
                    doc[case.page - 1].render(scale=3).to_pil().convert("RGB")
                )
            points = np.float32(case.polygon)
            if kind == "photo":
                h, w = img.shape[:2]
                source = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
                target = np.float32(
                    [[100, 10], [w - 40, 90], [w - 5, h - 50], [50, h - 5]]
                )
                matrix = cv2.getPerspectiveTransform(source, target)
                img = cv2.warpPerspective(img, matrix, (w, h), borderValue=(80, 80, 80))
                points = cv2.perspectiveTransform(
                    (points * np.float32([w, h]))[None], matrix
                )[0] / [w, h]
                if i == 1:
                    img = cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
                    points = np.column_stack((1 - points[:, 1], points[:, 0]))
                if i == 3:
                    img = cv2.GaussianBlur(img, (15, 15), 4)
            path = folder / f"{kind}{i}.png"
            path.write_bytes(cv2.imencode(".png", img)[1].tobytes())
            cases.append(Example(path, 1, case.price, points.tolist()))
    return cases
