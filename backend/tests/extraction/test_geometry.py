import pypdfium2 as pdfium
import pytest
from hypothesis import given
from hypothesis import strategies as st
from PIL import Image

from doclens.extraction.evidence import EvidenceRef, evidence_for
from doclens.extraction.page_geometry import (
    GeometryError,
    Transform,
    map_to_original,
    render_page,
)
from doclens.extraction.text_layer import extract_words
from tests.support.assets import SAMPLES


def price(frame):
    words = extract_words(frame)
    selected = [w for w in words if w.text in {"5", "700,00", "5 700,00"}]
    assert "".join(w.text for w in selected).replace(" ", "") == "5700,00"
    assert all(w.confidence is None for w in selected)
    references = evidence_for(selected, "v1")
    assert len(references) == 1
    ref = references[0]
    assert ref.version_id == "v1" and ref.page_no == frame.page_no
    x, y, x1, y1 = ref.bbox
    return (x + x1) / 2, (y + y1) / 2


def test_price_cell():
    frame = render_page(SAMPLES / "invoice-c.pdf", 1, 200)
    x, y = price(frame)
    assert 0.58964 < x < 0.75931 and 0.46443 < y < 0.51551
    assert frame.image.size == (frame.width, frame.height)


@pytest.mark.parametrize("degrees", [0, 90, 180, 270])
def test_crop_rotation(degrees, tmp_path):
    source = SAMPLES / "invoice-c.pdf"
    out = tmp_path / "cropped.pdf"
    x, y = price(render_page(source, 1, 100))
    with pdfium.PdfDocument(source) as pdf:
        page = pdf[0]
        width, height = page.get_size()
        page.set_cropbox(10, 30, 530, 750)
        page.set_rotation(degrees)
        pdf.save(out)
    frame = render_page(out, 1, 144)
    a = (x * width - 10) / 520
    b = (y * height - (height - 750)) / 720
    target = {0: (a, b), 90: (1 - b, a), 180: (1 - a, 1 - b), 270: (b, 1 - a)}[degrees]
    assert price(frame) == pytest.approx(target, abs=0.003)
    x, y = target
    patch = frame.image.convert("L").crop(
        (
            (x - 0.025) * frame.width,
            (y - 0.025) * frame.height,
            (x + 0.025) * frame.width,
            (y + 0.025) * frame.height,
        )
    )
    assert patch.getextrema()[0] < 140


def test_exif(tmp_path):
    source = tmp_path / "oriented.jpg"
    exif = Image.Exif()
    exif[274] = 6
    Image.new("RGB", (300, 150)).save(source, exif=exif)
    frame = render_page(source, 1, 200)
    assert frame.image.size == (150, 300)
    assert not extract_words(frame)


def test_no_false_evidence():
    assert not evidence_for([], "v1")
    with pytest.raises(GeometryError):
        map_to_original((1, 1), Transform((0,) * 9))
    with pytest.raises(GeometryError):
        EvidenceRef("v1", 1, (0.1, 0.2, 1.1, 0.4))
    with pytest.raises(GeometryError):
        EvidenceRef("v1", 0, (0.1, 0.2, 0.3, 0.4))


@given(st.floats(0, 1), st.floats(0, 1), st.sampled_from([0, 90, 180, 270]))
def test_transform_round_trip(x, y, angle):
    projective = Transform((1, 0.11, 0.015, 0.1, 0.86, 0.25, 0.07, 0.17, 1))
    transform = Transform.rotation(angle).then(projective).then(Transform.scale(3, 5))
    assert map_to_original(transform.apply((x, y)), transform) == pytest.approx(
        (x, y), abs=1e-8
    )


def test_page_two_and_multiple_fragments(tmp_path):
    source = SAMPLES / "invoice-c.pdf"
    out = tmp_path / "both.pdf"
    with pdfium.PdfDocument.new() as pdf, pdfium.PdfDocument(source) as incoming:
        pdf.import_pages(incoming)
        pdf.import_pages(incoming)
        pdf.save(out)
    words = [
        next(w for w in extract_words(render_page(out, n)) if "700,00" in w.text)
        for n in (1, 2)
    ]
    refs = evidence_for(words, "version")
    assert [r.page_no for r in refs] == [1, 2]
    assert refs[0].bbox == refs[1].bbox
    assert price(render_page(out, 2)) == pytest.approx(price(render_page(out, 1)))
