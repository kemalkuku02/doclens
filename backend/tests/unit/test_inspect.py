from zipfile import ZipFile

import pypdfium2 as pdfium
import pytest
from openpyxl import Workbook
from PIL import Image

from doclens.application.errors import Problem
from doclens.extraction.ingest import inspect_document


def test_page_limit(tmp_path):
    p = tmp_path / "large.pdf"
    with pdfium.PdfDocument.new() as pdf:
        for i in range(21):
            pdf.new_page(200, 100).close()
        pdf.save(p)
    with pytest.raises(Problem) as failure:
        inspect_document(p)
    assert failure.value.status == 413


def test_dimensions(tmp_path):
    p = tmp_path / "ok.pdf"
    with pdfium.PdfDocument.new() as pdf:
        pdf.new_page(200, 100).close()
        pdf.save(p)
    assert inspect_document(p).pages == 1
    image = tmp_path / "oversize.png"
    Image.new("1", (5001, 5000)).save(image)
    with pytest.raises(Problem) as failure:
        inspect_document(image)
    assert failure.value.status == 413


@pytest.mark.parametrize(
    "part",
    [
        "xl/vbaProject.bin",
        "xl/externalLinks/link.xml",
        "../bad.xml",
        "xl/embeddings/file.bin",
    ],
)
def test_foreign_content(tmp_path, part):
    p = tmp_path / "order.xlsx"
    book = Workbook()
    book.save(p)
    with ZipFile(p, "a") as out:
        out.writestr(part, b"unknown")
    with pytest.raises(Problem) as failure:
        inspect_document(p, "orders")
    assert failure.value.status == 415


def test_formula_location(tmp_path):
    p = tmp_path / "order.xlsx"
    book = Workbook()
    book.active["B7"] = "=5+3"
    book.save(p)
    with pytest.raises(Problem) as failure:
        inspect_document(p, "orders")
    assert failure.value.status == 422
    assert failure.value.details["cell"] == "B7"
