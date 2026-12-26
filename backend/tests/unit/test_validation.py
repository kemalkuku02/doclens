from dataclasses import replace
from decimal import Decimal

import pytest

from doclens.domain.money import included_vat
from doclens.domain.types import Policy, Snapshot, VatMethod
from doclens.domain.validate import validate_document
from tests.support.case_loader import load_cases, to_snapshot_input


def snapshot(id="T01"):
    example = next(c for c in load_cases() if c.id == id)
    return Snapshot.from_input(**to_snapshot_input(example))


@pytest.mark.parametrize(
    "case",
    [c for c in load_cases() if c.id in {"T03", "T11", "T14", "T19", "T20", "T29"}],
    ids=lambda c: c.id,
)
def test_invalid_inputs(case):
    s = Snapshot.from_input(**to_snapshot_input(case))
    validation = validate_document(s, Policy())
    codes = {f.code for f in validation.findings}
    assert set(case.expect["must_have"]) <= codes
    assert not set(case.expect["must_not_have"]) & codes
    assert all(f.explanation and f.path for f in validation.findings)
    assert validation == validate_document(s, Policy())


def test_independent_total():
    s = snapshot("T03")
    result = validate_document(
        replace(s, invoice=replace(s.invoice, total="52000.01")), Policy()
    )
    assert {f.code for f in result.findings} == {
        "OCR_UNCERTAIN",
        "DOCUMENT_TOTAL_MISMATCH",
    }
    assert "invoice.total" in result.performed
    assert any(
        step.path == "invoice.lines.0.line_total" and step.reason
        for step in result.skipped
    )
    assert snapshot("T14").invoice.lines[0].price is None


def test_vat_method():
    s = snapshot()
    assert included_vat(Decimal("52000.00"), Decimal("20.00")) == Decimal("8666.67")
    line = replace(s.invoice.lines[0], qty=1, price="0.03", line_total="0.03")
    inv = replace(
        s.invoice,
        lines=(line, replace(line, line_id="i2", sku="D-2")),
        total="0.06",
        vat_total="0.01",
    )
    s = replace(s, invoice=inv)
    assert not validate_document(s, Policy()).findings
    assert {
        f.code for f in validate_document(s, Policy(vat_method=VatMethod.LINE)).findings
    } == {"VAT_MISMATCH"}
    assert {
        f.code
        for f in validate_document(s, Policy(vat_method=VatMethod.UNKNOWN)).findings
    } == {"UNSUPPORTED_TERMS"}


@pytest.mark.parametrize(
    "field,bad",
    [
        ("price", None),
        ("qty", -1),
        ("qty", True),
        ("price", "1.234"),
        ("line_total", None),
        ("sku", " "),
        ("name", ""),
        ("vat_rate", None),
    ],
)
def test_bad_row_cannot_pass(field, bad):
    s = snapshot()
    line = replace(s.invoice.lines[0], **{field: bad})
    result = validate_document(
        replace(s, invoice=replace(s.invoice, lines=(line,))), Policy()
    )
    assert any(
        f.blocking and f.path == "invoice.lines.0." + field for f in result.findings
    )


def test_partial_is_not_zero():
    s = snapshot()
    for doc in (
        replace(s.invoice, complete=False, total="1.00"),
        replace(s.invoice, lines=()),
    ):
        result = validate_document(replace(s, invoice=doc), Policy())
        assert "FIELD_MISSING" in {f.code for f in result.findings}
        assert "invoice.total" not in result.performed


def test_explicit_tax_exemption_and_zero_rate():
    s = snapshot()
    line = replace(s.invoice.lines[0], vat_rate=None)
    doc = replace(s.invoice, vat_included=False, lines=(line,), vat_total=None)
    assert not validate_document(replace(s, invoice=doc), Policy()).findings
    doc = replace(doc, vat_included=None)
    assert any(
        f.path == "invoice.vat_included"
        for f in validate_document(replace(s, invoice=doc), Policy()).findings
    )
    doc = replace(
        doc,
        vat_included=True,
        vat_total="0.00",
        lines=(replace(line, vat_rate="0.00"),),
    )
    assert not validate_document(replace(s, invoice=doc), Policy()).findings


@pytest.mark.parametrize(
    "field,bad",
    [
        ("supplier_inn", "001"),
        ("date", "2026-02-29"),
        ("date", "20260328"),
        ("number", 12),
        ("supplier_name", " "),
        ("currency", ""),
        ("total", "1e4"),
        ("vat_total", "0.01"),
        ("vat_included", "yes"),
    ],
)
def test_bad_header(field, bad):
    s = snapshot()
    doc = replace(s.invoice, **{field: bad})
    result = validate_document(replace(s, invoice=doc), Policy())
    assert any(f.path == "invoice." + field and f.blocking for f in result.findings)


def test_partial_evidence_does_not_duplicate_errors():
    s = snapshot("T14")
    v = validate_document(
        replace(s, uncertain=frozenset({"invoice.lines.0.price"})), Policy()
    )
    assert [f.code for f in v.findings] == ["FIELD_MISSING"]


def test_overflow_is_visible():
    s = snapshot()
    maximum = "999999999999999999.99"
    line = replace(s.invoice.lines[0], price=maximum, qty=2, line_total=maximum)
    doc = replace(s.invoice, lines=(line, replace(line, line_id="i2")))
    v = validate_document(replace(s, invoice=doc), Policy())
    assert [f.code for f in v.findings].count("UNSUPPORTED_TERMS") == 3
