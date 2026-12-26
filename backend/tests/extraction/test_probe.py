import re
import socket
from pathlib import Path

from doclens.extraction.probe import probe

SAMPLES = Path(__file__).resolve().parents[3] / "samples"


def test_cpu_probe(monkeypatch):
    def offline(*args, **kwargs):
        raise AssertionError("network access")

    monkeypatch.setattr(socket.socket, "connect", offline)
    report = probe([SAMPLES / "invoice-a.pdf", SAMPLES / "scan-a.png"])
    pdf, scan = report.pages
    assert pdf.method == "text" and "Счёт" in pdf.text and "5 200,00" in pdf.text
    assert scan.method == "ocr" and not scan.error
    assert re.search(r"[А-Яа-я]{4}", scan.text)
    assert "5200" in re.sub(r"\s", "", scan.text)
    assert report.seconds > 0 and report.ram_bytes > 0


def test_missing_weights(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCLENS_WEIGHTS", str(tmp_path))
    report = probe([SAMPLES / "scan-a.png", SAMPLES / "invoice-c.pdf"])
    assert report.pages[0].error == "MODEL_UNAVAILABLE"
    assert "5 700,00" in report.pages[1].text


def test_development_set(tmp_path):
    from tests.support.probe_set import build

    cases = build(tmp_path)
    assert len(cases) == 12
    assert sum(c.path.suffix == ".pdf" for c in cases) == 4
    assert any(c.page == 2 for c in cases)
    assert all(
        c.path.is_file() and all(0 <= n <= 1 for p in c.polygon for n in p)
        for c in cases
    )
    for c in cases[:4]:
        assert c.price in probe([c.path]).pages[c.page - 1].text


def test_integrity(tmp_path, monkeypatch):
    from doclens.extraction.models import checked_models

    monkeypatch.setenv("DOCLENS_WEIGHTS", str(tmp_path))
    (tmp_path / "cyrillic_PP-OCRv5_rec_mobile.onnx").write_bytes(b"corrupt")
    assert checked_models() is None
