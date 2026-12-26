"""Geometry in normalized top-left coordinates on the visible page."""

from dataclasses import dataclass
from math import ceil, isfinite
from pathlib import Path
from typing import Self

import pypdfium2 as pdfium
from PIL import Image, ImageOps

from doclens.extraction.ingest import invalid, page_size

Point = tuple[float, float]
Box = tuple[float, float, float, float]
Polygon = tuple[Point, ...]


class GeometryError(ValueError):
    """The evidence cannot be mapped back to the visible original."""


def corners(box: Box) -> Polygon:
    x, y, x1, y1 = box
    return ((x, y), (x1, y), (x1, y1), (x, y1))


def bounds(points: Polygon) -> Box:
    if not points or not all(isfinite(a) for p in points for a in p):
        raise GeometryError("Пустая или некорректная область")
    xs, ys = zip(*points, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


@dataclass(frozen=True)
class Transform:
    matrix: tuple[float, ...] = (1, 0, 0, 0, 1, 0, 0, 0, 1)

    def __post_init__(self) -> None:
        if len(self.matrix) != 9 or not all(isfinite(n) for n in self.matrix):
            raise GeometryError("Некорректная матрица")

    @classmethod
    def rotation(cls, degrees: int) -> Self:
        options = {
            0: (1, 0, 0, 0, 1, 0, 0, 0, 1),
            90: (0, -1, 1, 1, 0, 0, 0, 0, 1),
            180: (-1, 0, 1, 0, -1, 1, 0, 0, 1),
            270: (0, 1, 0, -1, 0, 1, 0, 0, 1),
        }
        if degrees % 360 not in options:
            raise GeometryError("Поворот страницы должен быть кратным 90°")
        return cls(options[degrees % 360])

    @classmethod
    def scale(cls, x: float, y: float) -> Self:
        return cls((x, 0, 0, 0, y, 0, 0, 0, 1))

    def apply(self, p: Point) -> Point:
        x, y = p
        a, b, c, d, e, f, g, h, i = self.matrix
        divisor = g * x + h * y + i
        if abs(divisor) < 1e-12 or not isfinite(divisor):
            raise GeometryError("Вырожденная проекция")
        return (a * x + b * y + c) / divisor, (d * x + e * y + f) / divisor

    def then(self, other: "Transform") -> "Transform":
        return Transform(
            tuple(
                sum(other.matrix[3 * r + k] * self.matrix[k * 3 + c] for k in range(3))
                for r in range(3)
                for c in range(3)
            )
        )

    def inverse(self) -> "Transform":
        a, b, c, d, e, f, g, h, i = self.matrix
        inv = (
            e * i - f * h,
            c * h - b * i,
            b * f - c * e,
            f * g - d * i,
            a * i - c * g,
            c * d - a * f,
            d * h - e * g,
            b * g - a * h,
            a * e - b * d,
        )
        det = a * inv[0] + b * inv[3] + c * inv[6]
        if abs(det) < 1e-12:
            raise GeometryError("Не удалось восстановить исходные координаты")
        return Transform(tuple(v / det for v in inv))


def map_to_original(point: Point, transform: Transform) -> Point:
    return transform.inverse().apply(point)


@dataclass(frozen=True)
class PageFrame:
    source: Path
    page_no: int
    image: Image.Image
    rotation: int = 0
    cropbox: Box | None = None
    dpi: int | None = None
    exif: int = 1

    @property
    def width(self) -> int:
        return self.image.width

    @property
    def height(self) -> int:
        return self.image.height


def render_page(source: Path, page_no: int, dpi: int = 200) -> PageFrame:
    if page_no < 1 or dpi <= 0:
        raise GeometryError("Неверная страница или разрешение")
    with source.open("rb") as f:
        pdf = f.read(5) == b"%PDF-"
    if pdf:
        with pdfium.PdfDocument(source) as document:
            if page_no > len(document):
                raise GeometryError("Нет такой страницы")
            page = document[page_no - 1]
            w, h = page.get_size()
            scale = dpi / 72
            page_size(ceil(w * scale), ceil(h * scale))
            bitmap = page.render(scale=scale)
            try:
                raster = bitmap.to_pil().convert("RGB")
                return PageFrame(
                    source, page_no, raster, page.get_rotation(), page.get_bbox(), dpi
                )
            finally:
                bitmap.close()
                page.close()
    if page_no != 1:
        raise invalid()
    with Image.open(source, formats=["PNG", "JPEG"]) as image:
        page_size(*image.size)
        orientation = int(image.getexif().get(274, 1))
        upright = ImageOps.exif_transpose(image)
        if "A" in upright.getbands():
            background = Image.new("RGB", upright.size, "white")
            background.paste(upright, mask=upright.getchannel("A"))
            upright = background
        return PageFrame(source, 1, upright.convert("RGB"), exif=orientation)
