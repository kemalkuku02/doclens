"""OCR word geometry is optional and must never alter the recognized content."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from doclens.extraction import ocr_adapter as ocr
from doclens.extraction.field_parser import extract_fields
from doclens.extraction.page_geometry import PageFrame, corners
from doclens.extraction.table_parser import build_rows

FULL = corners((100, 100, 900, 135))
LABEL = ("Итого", 0.98, corners((108, 101, 399, 134)))
DIGITS = ("1234,56", 0.93, corners((578, 101, 895, 134)))


def total(monkeypatch, parts, rotation=0):
    def engine(image, **options):
        return SimpleNamespace(
            txts=("Итого  1234,56",),
            scores=(0.84,),
            boxes=(FULL,),
            word_results=(parts,) if options.get("return_word_box") else None,
        )

    monkeypatch.setattr(ocr, "checked_models", lambda *_: ("a", "b"))
    monkeypatch.setattr(ocr, "_load", lambda *_: engine)
    with Image.new("RGB", (1000, 500)) as image:
        frame = PageFrame(Path("page"), 1, image, rotation)
        words, meta = ocr.read_page(
            frame, ocr.OCRConfig(straighten=False, orient=False)
        )
    assert len(words) == 1 and words[0].text == "Итого  1234,56"
    result = extract_fields(words, build_rows(words), "ver")
    f = next(f for f in result.values if f.field_type == "total")
    assert f.raw_text == "1234,56" and f.normalized_value == "1234.56"
    assert f.confidence == 0.84 and f.status == "uncertain"
    assert f.evidence[0].engine == "ocr" and len(f.evidence) == 1
    return f.evidence[0], meta


@pytest.mark.parametrize(
    "rotation,expected",
    [(0, (0.578, 0.202, 0.895, 0.268)), (180, (0.105, 0.732, 0.422, 0.798))],
)
def test_word_bounds_follow_the_original_even_after_rotation(
    monkeypatch, rotation, expected
):
    source, meta = total(monkeypatch, (LABEL, DIGITS), rotation)
    assert source.bbox == pytest.approx(expected)
    assert len(source.polygon) == 4
    assert meta["word_boxes"] == 2


@pytest.mark.parametrize(
    "parts",
    [
        None,
        (),
        (LABEL,),
        (DIGITS, LABEL),
        (LABEL, ("1234,55", 0.96, DIGITS[-1])),
        (LABEL, ("1234,56", 0.96, corners((575, 300, 895, 344)))),
        (LABEL, ("1234,56", 0.96, corners((578, 101, 578, 134)))),
        (LABEL, ("1234,56", 0.96, corners((float("nan"), 101, 895, 134)))),
        (LABEL, ("1234,56", 0.96, corners((188, 101, 398, 134)))),
        (LABEL, ("1234,56", 0.96, None)),
    ],
)
def test_ambiguous_or_missing_word_bounds_keep_the_entire_line(monkeypatch, parts):
    ref, meta = total(monkeypatch, parts)
    assert ref.bbox == pytest.approx((0.1, 0.2, 0.9, 0.27))
    assert meta["word_boxes"] == 0


def test_word_alignment_failure_retries_once_without_adjusting_symbols(monkeypatch):
    calls = []

    def engine(image, *, return_word_box):
        calls.append(return_word_box)
        if return_word_box:
            raise IndexError("alignment not available")
        return SimpleNamespace(
            txts=("Счёт № А-012",), scores=(0.76,), boxes=(FULL,), word_results=None
        )

    monkeypatch.setattr(ocr, "checked_models", lambda *_: ("a", "b"))
    monkeypatch.setattr(ocr, "_load", lambda *_: engine)
    with Image.new("RGB", (1000, 500)) as image:
        (ref,) = ocr.regions(image)
    assert calls == [True, False]
    assert ref.text == "Счёт № А-012"
    assert not ref.parts


def test_do_not_trim_a_partial_token_or_a_conflicting_line():
    from dataclasses import replace

    from doclens.extraction.field_parser import header_candidates
    from doclens.extraction.text_layer import Word

    def part(text, x):
        b = (x, 0.1, x + 0.12, 0.14)
        return Word(text, 1, b, corners(b), "ocr", 0.8)

    caption = part("Счёт", 0.1)
    code = part("№007", 0.3)
    line = replace(part("Счёт №007", 0.1), parts=(caption, code))
    assert header_candidates([line])["number"] == [("007", (line,))]
    note = replace(
        part("Итого 85,00", 0.1),
        parts=(part("Итого", 0.1), part("85,00", 0.3)),
        conflicts=("90,00",),
    )
    assert header_candidates([note])["total"] == [("85,00", (note,))]
