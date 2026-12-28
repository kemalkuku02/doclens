"""Synthetic evaluation ledger. No import from the extraction or matching packages.

Amounts are computed in integer kopecks, the normalised ledger is fixed before
drawing, and reference rectangles come from the typesetter and camera transform.
"""

from __future__ import annotations

import hashlib
import json
import os
from copy import deepcopy
from dataclasses import asdict
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path

import cv2
import numpy as np
import pypdfium2 as pdfium
from PIL import Image
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from doclens.ml.dataset import SEED, Group, split_groups

WIDTH, HEIGHT = 648, 612
VENDORS = ("ООО Северный Парк", "ООО Маяк", "ООО Вектор Снаб")
PRODUCTS = (
    "Кабель силовой",
    "Блок питания",
    "Датчик давления",
    "Реле",
    "Лампа настольная",
    "Модуль управления",
    "Корпус",
)
COLUMNS = (
    (
        ("sku", 30, "Артикул"),
        ("name", 120, "Наименование"),
        ("qty", 311, "Кол-во"),
        ("unit", 381, "Ед."),
        ("price", 447, "Цена"),
        ("line_total", 550, "Сумма"),
    ),
    (
        ("name", 32, "Товар"),
        ("sku", 206, "Код"),
        ("unit", 292, "Ед."),
        ("qty", 352, "Кол-во"),
        ("price", 441, "Цена"),
        ("line_total", 544, "Всего"),
    ),
    (
        ("sku", 36, "Код"),
        ("name", 120, "Описание"),
        ("unit", 301, "Ед."),
        ("qty", 355, "Кол-во"),
        ("price", 440, "Цена"),
        ("line_total", 535, "Сумма"),
    ),
)


def currency(cents):
    return f"{cents // 100}.{cents % 100:02d}"


def ledger(i, vendor):
    head = {
        "number": f"{75131 + i * 379:06d}",
        "date": (date(2026, 1, 7) + timedelta(days=i * 9)).isoformat(),
        "supplier_name": VENDORS[vendor],
        "supplier_inn": f"000800000{vendor + 1}",
        "currency": "RUB",
        "vat_included": False,
    }
    order = {
        **head,
        "supplier_id": f"demo-{vendor}",
        "number": f"Q-{420 + i}",
        "lines": [],
    }
    lines = []
    net = 0
    due = 0
    changes = []
    for j in range(1 + i % 5):
        name = PRODUCTS[(j + 2 * i) % len(PRODUCTS)]
        if i % 5 == 4 and j == 0:
            name = "Комплект крепления усиленный"
        price = 13000 + ((i * 13722 + j * 9373) % 487000)
        qty = 1 + (i * 3 + j) % 13
        delta = (2517 if i % 2 else -418) if j == 0 and i % 3 != 0 else 0
        if delta:
            changes.append(f"invoice.lines.{j}.price")
        line = {
            "sku": f"{7318 + i * 14 + j:05d}",
            "name": name,
            "qty": qty,
            "unit": "шт",
        }
        order["lines"].append(
            dict(
                line,
                line_id=f"order-{j + 1}",
                price=currency(price),
                line_total=currency(price * qty),
            )
        )
        lines.append(
            dict(
                line,
                price=currency(price + delta),
                line_total=currency((price + delta) * qty),
            )
        )
        net += price * qty
        due += (price + delta) * qty
    order["total"] = currency(net)
    head["total"] = currency(due)
    return head, lines, order, changes


def fonts():
    candidates = (
        [
            "C:/Windows/Fonts/arial.ttf",
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/times.ttf",
        ]
        if os.name == "nt"
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
    )
    names = []
    for i, candidate in enumerate(candidates):
        path = Path(os.environ.get("PROBE_FONT", candidate))
        name = f"Evaluation{i}"
        pdfmetrics.registerFont(TTFont(name, str(path)))
        names.append(
            {"name": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        )
    return names


def draw(i, vendor, head, lines):
    buf = BytesIO()
    canvas = Canvas(buf, pagesize=(WIDTH, HEIGHT), invariant=True)
    canvas.setTitle("Учебный счёт")
    canvas.setAuthor("DocLens")
    canvas.setFillColor("#142237")
    font = f"Evaluation{vendor}"
    size = 12 + (i % 3)
    fields = []

    def text(x, y, s, pt):
        canvas.setFont(font, pt)
        canvas.drawString(x, HEIGHT - y, s)

    def write(path, value, x, y, *, prefix="", suffix="", raw=None, pt=size):
        shown = str(value) if raw is None else raw

        def width(s):
            return pdfmetrics.stringWidth(s, font, pt)

        left = x + width(prefix)
        right = left + width(shown)
        assert 0 < left < right < WIDTH, (path, shown)
        text(x, y, prefix + shown + suffix, pt)
        fields.append(
            {
                "path": "invoice." + path,
                "value": value,
                "readable": True,
                "boxes": [
                    {
                        "page_no": 1,
                        "bbox": [
                            (left - 1) / WIDTH,
                            (y - pt * 0.86) / HEIGHT,
                            (right + 1) / WIDTH,
                            (y + pt * 0.24) / HEIGHT,
                        ],
                    }
                ],
            }
        )

    x = [32, 58, 40][vendor]
    write(
        "number",
        head["number"],
        x,
        46,
        prefix=["Счёт № ", "Счет на оплату № ", "Счёт № "][vendor],
        pt=18,
    )
    write(
        "date",
        head["date"],
        [234, 340, 265][vendor],
        46,
        prefix="от ",
        raw=date.fromisoformat(head["date"]).strftime("%d.%m.%Y"),
        pt=18,
    )
    write(
        "supplier_name",
        head["supplier_name"],
        x,
        85,
        prefix=["Поставщик  ", "Продавец  ", "Исполнитель  "][vendor],
    )
    write("supplier_inn", head["supplier_inn"], x, 112, prefix="ИНН  ")
    write("currency", "RUB", x, 139, prefix="Валюта  ")
    write("vat_included", False, x, 166, raw="Без НДС")
    y = 213 + vendor * 6
    cols = COLUMNS[vendor]
    canvas.setStrokeColor("#93A4B5")
    canvas.setLineWidth(0.55)
    if vendor != 2:
        canvas.line(26, HEIGHT - y + 20, 622, HEIGHT - y + 20)
    for _, x, label in cols:
        text(x, y, label, 13)
    if vendor != 2:
        canvas.line(26, HEIGHT - y - 10, 622, HEIGHT - y - 10)
    for index, line in enumerate(lines):
        y += 40
        for key, x, _ in cols:
            value = line[key]
            raw = (
                value.replace(".", ",")
                if key in {"price", "line_total"}
                else str(value)
            )
            if key == "unit":
                raw = "шт."
            if key == "name" and value.endswith("усиленный"):
                raw = "Комплект крепления"
                text(x, y + 17, "усиленный", size)
            write(f"lines.{index}.{key}", value, x, y, raw=raw)
            if key == "name" and raw != value:
                fields[-1]["boxes"][0]["bbox"][3] += 17 / HEIGHT
        if vendor == 1:
            canvas.line(26, HEIGHT - y - 23, 622, HEIGHT - y - 23)
        if line["name"].endswith("усиленный"):
            y += 14
    text(32, 499, "Всего позиций " + str(len(lines)), 13)
    write(
        "total",
        head["total"],
        [383, 330, 367][vendor],
        540,
        raw=head["total"].replace(".", ","),
        pt=16,
        prefix=["Итого   ", "Итого к оплате   ", "К оплате   "][vendor],
    )
    canvas.showPage()
    canvas.save()
    return buf.getvalue(), fields


def camera(img, i, fields, mask):
    rng = np.random.default_rng(SEED + i)
    w, h = img.size
    source = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    tilt = (i % 7 - 3) * 9
    target = np.float32(
        [
            [60 + tilt, 45 - tilt],
            [w - 40, 60 + tilt],
            [w - 70 - tilt, h - 42],
            [42, h - 50 - tilt],
        ]
    )
    matrix = cv2.getPerspectiveTransform(source, target)
    photo = cv2.warpPerspective(
        np.asarray(img), matrix, (w, h), borderValue=(93, 99, 102)
    )
    for f in fields:
        box = f["boxes"][0]
        x, y, a, b = box["bbox"]
        points = np.float32(
            [[[x * w, y * h], [a * w, y * h], [a * w, b * h], [x * w, b * h]]]
        )
        coords = cv2.perspectiveTransform(points, matrix)[0] / [w, h]
        box["bbox"] = [*coords.min(axis=0).tolist(), *coords.max(axis=0).tolist()]
        if mask and f["path"] == "invoice.lines.0.price":
            f["readable"] = False
            x, y, a, b = box["bbox"]
            cv2.rectangle(
                photo,
                (int(x * w) - 8, int(y * h) - 6),
                (int(a * w) + 8, int(b * h) + 6),
                (255, 255, 255),
                -1,
            )
            f["value"] = None
    # Lossy JPEG, soft focus, sensor noise and a reflection near the margin.
    quality = [91, 84, 71, 65, 88][i % 5]
    blur = (i % 4) * 0.43
    if blur:
        photo = cv2.GaussianBlur(photo, (7, 7), blur)
    if i % 3 == 1:
        glare = photo.copy()
        cv2.ellipse(
            glare,
            (int(0.92 * w), int(0.62 * h)),
            (w // 12, h // 5),
            25,
            0,
            360,
            (255, 255, 255),
            -1,
        )
        photo = cv2.addWeighted(photo, 0.70, glare, 0.30, 0)
    sigma = 2 + i % 4
    noise = rng.normal(0, sigma, (h, w, 1)).astype(np.int16)
    photo = np.clip(photo.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    buf = BytesIO()
    Image.fromarray(photo).save(buf, format="JPEG", quality=quality)
    return buf.getvalue(), {
        "jpeg": quality,
        "blur": blur,
        "noise": sigma,
        "tilt_px": tilt,
        "reflection": bool(i % 3 == 1),
        "occluded": mask,
    }


def write_json(path, value):
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
        + "\n",
        encoding="utf-8",
        newline="\n",
    )


def build_demo(root):
    cv2.setNumThreads(1)
    selected_fonts = fonts()
    inputs = root / "inputs"
    inputs.mkdir(parents=True, exist_ok=False)
    groups = []
    truth = {}
    for i in range(30):
        vendor = 0 if i < 18 else 1 if i < 24 else 2
        head, lines, order, changes = ledger(i, vendor)
        data, fields = draw(i, vendor, head, lines)
        with pdfium.PdfDocument(data) as document:
            page = document[0]
            bitmap = page.render(scale=200 / 72)
            img = bitmap.to_pil().convert("RGB")
            bitmap.close()
            page.close()
        scan = BytesIO()
        img.convert("L").save(scan, format="PNG", dpi=(200, 200))
        boxes = deepcopy(fields)
        photo, params = camera(img, i, boxes, i in (9, 18, 27))
        img.close()
        for medium, suffix, content, ref, variant in (
            ("text", "pdf", data, fields, {}),
            ("scan", "png", scan.getvalue(), fields, {"dpi": 200}),
            ("photo", "jpg", photo, boxes, params),
        ):
            digest = hashlib.sha256(content).hexdigest()
            doc = f"kit-{i + 1:02d}-{medium}"
            original = f"kit-{i + 1:02d}"
            filename = digest + "." + suffix
            (inputs / filename).write_bytes(content)
            groups.append(
                Group(
                    doc,
                    f"simulated-{vendor + 1}",
                    f"template-{vendor + 1}",
                    original,
                    medium,
                    True,
                    digest,
                    original,
                )
            )
            truth[doc] = {
                "file": filename,
                "source": "synthetic",
                "pages": 1,
                "fields": ref,
                "order": order,
                "changes": changes,
                "variant": variant,
                "font": selected_fonts[vendor],
            }
    write_json(root / "groups.json", [asdict(g) for g in groups])
    write_json(root / "truth.json", truth)
    write_json(root / "split.json", split_groups(groups))
    return groups
