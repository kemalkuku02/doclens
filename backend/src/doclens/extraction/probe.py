"""Offline feasibility probe for trusted synthetic inputs only."""

from dataclasses import dataclass
from pathlib import Path
from time import perf_counter

import pdfplumber
from PIL import Image, ImageOps

from doclens.extraction.ocr_adapter import ModelUnavailable, Region, regions


@dataclass(frozen=True)
class Page:
    number: int
    method: str
    text: str
    error: str | None = None
    regions: tuple[Region, ...] = ()


@dataclass(frozen=True)
class ProbeReport:
    pages: list[Page]
    seconds: float
    ram_bytes: int


def _scan(image: Image.Image, number: int, detector: str) -> Page:
    try:
        found = regions(image, detector)
    except ModelUnavailable:
        return Page(number, "ocr", "", "MODEL_UNAVAILABLE")
    return Page(number, "ocr", "\n".join(r.text for r in found), regions=found)


def probe(files: list[Path], *, detector: str = "v6") -> ProbeReport:
    import psutil

    start = perf_counter()
    pages = []
    for path in files:
        if path.suffix.lower() == ".pdf":
            with pdfplumber.open(path) as doc:
                for page in doc.pages:
                    text = page.extract_text()
                    if text.strip():
                        pages.append(Page(page.page_number, "text", text))
                    else:
                        pages.append(
                            _scan(
                                page.to_image(resolution=200).original,
                                page.page_number,
                                detector,
                            )
                        )
        else:
            with Image.open(path) as image:
                pages.append(_scan(ImageOps.exif_transpose(image), 1, detector))
    return ProbeReport(
        pages, perf_counter() - start, psutil.Process().memory_info().rss
    )
