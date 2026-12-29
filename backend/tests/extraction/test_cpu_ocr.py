"""Exercise the actual ONNX runtime using only pixels in the study inputs."""

import socket
from pathlib import Path

import pytest
from PIL import Image
from reportlab.pdfgen.canvas import Canvas

from doclens.application.errors import Problem
from doclens.extraction import ExtractionConfig, extract_document
from doclens.extraction.field_parser import extract_fields
from doclens.extraction.isolated import parse_file
from doclens.extraction.ocr_adapter import OCRConfig, recognize
from doclens.extraction.page_geometry import corners, render_page
from doclens.extraction.table_parser import build_rows
from doclens.extraction.text_layer import Word, merge_sources
from tests.support.assets import SAMPLES


def mixed_pdf(path: Path):
    pdf = Canvas(str(path), pagesize=(595, 842), invariant=True)
    pdf.drawString(28, 785, "Cover 001")
    pdf.showPage()
    pdf.drawImage(str(SAMPLES / "scan-a.png"), 0, 0, width=595, height=842)
    pdf.drawString(365, 820, "Shipping document 2026")
    pdf.save()
    return path


def test_scan_and_mixed(tmp_path, monkeypatch):
    def offline(*args, **kwargs):
        raise AssertionError("network access")

    monkeypatch.setattr(socket.socket, "connect", offline)
    monkeypatch.setattr(socket, "getaddrinfo", offline)
    monkeypatch.setenv("HOME", str(tmp_path))
    for page, path in enumerate(
        [SAMPLES / "scan-a.png", mixed_pdf(tmp_path / "two.pdf")], 1
    ):
        output = extract_document(path, ExtractionConfig("v", enable_ocr=True))
        assert output.pages[-1].engine == ("ocr" if page == 1 else "mixed")
        if page == 2:
            assert output.pages[0].engine == "text"
        assert output.invoice["total"] == "52000.00"
        assert len(output.invoice["lines"]) == 1
        price = next(f for f in output.fields if f.field_type == "price")
        assert price.normalized_value == "5200.00"
        assert price.confidence is not None and 0 <= price.confidence <= 1
        ref = price.evidence[0]
        assert ref.engine == "ocr" and ref.page_no == page
        x, y, r, b = ref.bbox
        assert 0.5 < x < r < 0.83 and 0.4 < y < b < 0.58 and len(ref.polygon) == 4
        details = output.pages[-1].transforms["ocr"]
        assert details["recognizer"].endswith(".onnx")
        assert details["word_boxes"] >= 2, "Fixture has labelled multi-word lines"
        assert len(details["source_to_work"]) == 9


def test_missing_models_block_only_required_ocr(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCLENS_WEIGHTS", str(tmp_path))
    with pytest.raises(Problem) as e:
        parse_file(
            SAMPLES / "scan-a.png",
            "extract",
            options={"version_id": "v", "enable_ocr": True},
        )
    assert e.value.code == "MODEL_UNAVAILABLE" and e.value.status != 503
    text = parse_file(
        SAMPLES / "invoice-c.pdf",
        "extract",
        options={"version_id": "v", "enable_ocr": True},
    )
    assert text["invoice"]["total"] == "57000.00"


def test_timeout_leaves_parser_available():
    with pytest.raises(Problem) as e:
        parse_file(
            SAMPLES / "scan-a.png",
            "extract",
            timeout=0.03,
            options={"version_id": "v", "enable_ocr": True},
        )
    assert e.value.code == "PARSE_TIMEOUT"
    assert (
        parse_file(SAMPLES / "invoice-a.pdf", "inspect", options={"kind": "invoices"})[
            "pages"
        ]
        == 1
    )


def test_exif_and_rotation(tmp_path):
    with Image.open(SAMPLES / "scan-a.png") as original:
        original.transpose(Image.Transpose.ROTATE_90).convert("RGB").save(
            tmp_path / "rot.jpg", quality=96, exif=Image.Exif()
        )
    frame = render_page(tmp_path / "rot.jpg", 1)
    words = recognize(frame, OCRConfig())
    price = next(w for w in words if "5200" in w.text.replace(" ", ""))
    assert 0.40 < price.bbox[0] < 0.57 and 0.17 < price.bbox[1] < 0.40
    assert 0.57 < price.layout[0] < 0.79


def token(text, left, right, engine="text"):
    box = (left, 0.42, right, 0.45)
    return Word(text, 1, box, corners(box), engine, 0.92 if engine == "ocr" else None)


@pytest.mark.parametrize("price,expected", [("5 200,00", False), ("5 700,00", True)])
def test_overlaid_amount_keeps_sources_and_conflicts(price, expected):
    text = [
        token("Итого", 0.1, 0.22),
        token("5", 0.55, 0.56),
        token("200,00", 0.57, 0.66),
    ]
    ocr = [token("Итого", 0.1, 0.22, "ocr"), token(price, 0.546, 0.669, "ocr")]
    words = merge_sources(text, ocr)
    result = extract_fields(words, build_rows(words), "v")
    field = next(f for f in result.values if f.field_type == "total")
    assert field.normalized_value == "5200.00"
    assert {e.engine for e in field.evidence} == {"text", "ocr"}
    assert (field.status == "uncertain") == expected
    if expected:
        assert price in field.alternatives and "SOURCE_CONFLICT" in field.reasons


def test_isolated_cpu_pipeline():
    result = parse_file(
        SAMPLES / "scan-a.png",
        "extract",
        options={"version_id": "v", "enable_ocr": True},
    )
    assert result["invoice"]["lines"][0]["price"] == "5200.00"
    assert result["pages"][0]["engine"] == "ocr"


def test_child_progress_and_page_budget(tmp_path):
    source = mixed_pdf(tmp_path / "pages.pdf")
    reported = []
    with pytest.raises(Problem) as failure:
        parse_file(
            source,
            "extract",
            options={"version_id": "v"},
            page_timeout=0.01,
            timeout=30,
        )
    assert failure.value.code == "PARSE_TIMEOUT"
    with pytest.raises(Problem) as stopped:
        parse_file(
            source,
            "extract",
            options={"version_id": "v"},
            progress=lambda page: reported.append(page) or False,
        )
    assert stopped.value.code == "CANCELLED" and reported == [1]
    reported.clear()
    result = parse_file(
        source,
        "extract",
        options={"version_id": "v"},
        progress=lambda page: reported.append(page) or True,
    )
    assert reported == [1, 2] and len(result["pages"]) == 2


def test_correct_tilt_and_perspective_on_real_raster():
    import cv2
    import numpy as np

    from doclens.extraction.align import align

    with Image.open(SAMPLES / "scan-a.png") as original:
        sheet = original.convert("RGB")
    sheet.thumbnail((1100, 1300))
    tilted = sheet.rotate(5, expand=True, fillcolor="white")
    corrected, steps, angle = align(tilted)
    assert abs(angle + 5) < 0.6
    assert [name for name, _ in steps] == ["deskew"]
    assert align(corrected)[2] == 0
    w, h = sheet.size
    target = np.asarray(
        [[0.08, 0.07], [0.93, 0.04], [0.96, 0.90], [0.06, 0.97]], dtype=np.float32
    )
    unit = np.asarray([[0, 0], [1, 0], [1, 1], [0, 1]], dtype=np.float32)
    scale = np.array([w, h], dtype=np.float32)
    matrix = cv2.getPerspectiveTransform(unit * scale, target * scale)
    photo = Image.fromarray(
        cv2.warpPerspective(np.asarray(sheet), matrix, (w, h), borderValue=(35, 35, 35))
    )
    _, steps, _ = align(photo)
    assert steps[0][0] == "perspective"
    for src, dst in zip(unit, target, strict=True):
        assert (
            np.max(abs((np.array(steps[0][1].inverse().apply(src)) - dst) * scale))
            <= 2.0
        )


def test_mixed_script_within_read_word_is_visible():
    from doclens.extraction.table_parser import Row, TableResult

    word = token("SSD 1 TБ", 0.1, 0.3, "ocr")
    table = TableResult((Row(1, {"name": (word,)}),), (), (), ())
    result = extract_fields([word], table, "example")
    field = next(f for f in result.values if f.field_type == "name")
    assert field.raw_text == "SSD 1 TБ"
    assert field.status == "uncertain" and "MIXED_SCRIPT" in field.reasons
