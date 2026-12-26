"""PDF words in reading order with both table and visible coordinates."""

from dataclasses import dataclass
from typing import Any

import pdfplumber
from pdfplumber.utils.text import extract_words as group_words

from doclens.extraction.page_geometry import (
    Box,
    GeometryError,
    PageFrame,
    Polygon,
    Transform,
    bounds,
    corners,
)


@dataclass(frozen=True, slots=True)
class Word:
    text: str
    page_no: int
    layout: Box
    polygon: Polygon
    engine: str = "text"
    confidence: float | None = None

    @property
    def bbox(self) -> Box:
        return bounds(self.polygon)

    @property
    def x(self) -> float:
        return (self.layout[0] + self.layout[2]) / 2

    @property
    def y(self) -> float:
        return (self.layout[1] + self.layout[3]) / 2

    @property
    def height(self) -> float:
        return self.layout[3] - self.layout[1]


def extract_words(frame: PageFrame) -> list[Word]:
    if frame.cropbox is None:
        return []
    x0, y0, x1, y1 = frame.cropbox
    w, h = x1 - x0, y1 - y0
    if w <= 0 or h <= 0:
        raise GeometryError("Пустая область PDF")
    rotation = Transform.rotation(frame.rotation)
    with pdfplumber.open(frame.source, pages=[frame.page_no]) as document:
        page = document.pages[0]
        # pdfminer applies Rotate before reporting characters. Undo it before
        # grouping them, then project just once to the raster used by the viewer.
        left, top = page.mediabox[:2]
        pw, ph = page.width, page.height
        mw, mh = (ph, pw) if frame.rotation in {90, 270} else (pw, ph)
        media = page.page_obj.mediabox
        crop_left = x0 - min(media[0], media[2])
        crop_top = max(media[1], media[3]) - y1
        inverse = rotation.inverse()
        chars: list[dict[str, Any]] = []
        for c in page.dedupe_chars().chars:
            box = (
                (c["x0"] - left) / pw,
                (c["top"] - top) / ph,
                (c["x1"] - left) / pw,
                (c["bottom"] - top) / ph,
            )
            a, b, d, e = bounds(tuple(inverse.apply(point) for point in corners(box)))
            l, r = a * mw - crop_left, d * mw - crop_left
            t, bot = b * mh - crop_top, e * mh - crop_top
            if r <= 0 or l >= w or bot <= 0 or t >= h:
                continue
            chars.append(
                {
                    **c,
                    "x0": max(0, l),
                    "x1": min(w, r),
                    "top": max(0, t),
                    "bottom": min(h, bot),
                    "doctop": t,
                    "upright": True,
                    "width": r - l,
                    "height": bot - t,
                }
            )
        raw = group_words(chars, x_tolerance=2, y_tolerance=2)
    result = []
    for word in raw:
        layout = (word["x0"] / w, word["top"] / h, word["x1"] / w, word["bottom"] / h)
        if layout[0] >= layout[2] or layout[1] >= layout[3]:
            continue
        polygon = tuple(rotation.apply(p) for p in corners(layout))
        result.append(Word(word["text"], frame.page_no, layout, polygon))
    return result
