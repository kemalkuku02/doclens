from dataclasses import replace
from uuid import uuid4

import pytest

from doclens.extraction import ExtractionConfig, extract_document
from doclens.extraction.field_parser import extract_fields
from doclens.extraction.page_geometry import render_page
from doclens.extraction.table_parser import build_rows
from doclens.extraction.text_layer import extract_words
from tests.support.assets import SAMPLES


@pytest.mark.parametrize(
    "file,number,price,total,tax",
    [
        ("invoice-a.pdf", "147", "5200.00", "52000.00", "8666.67"),
        ("invoice-c.pdf", "148", "5700.00", "57000.00", "9500.00"),
    ],
)
def test_two_clean_pdfs(file, number, price, total, tax, tmp_path):
    source = tmp_path / "opaque"
    source.write_bytes((SAMPLES / file).read_bytes())
    version = str(uuid4())
    result = extract_document(source, ExtractionConfig(version))
    invoice = result.invoice
    assert invoice["number"] == number and invoice["date"] == "2026-03-10"
    assert (
        invoice["supplier_inn"] == "0000000000"
        and invoice["supplier_name"] == "ООО «Демо Поставка»"
    )
    assert invoice["currency"] == "RUB" and invoice["vat_included"] is True
    assert invoice["total"] == total and invoice["vat_total"] == tax
    assert not result.diagnostics and not result.uncertain and invoice["complete"]
    (line,) = invoice["lines"]
    assert line["sku"] == "D-10" and line["name"] == "SSD 1 ТБ"
    assert line["price"] == price and line["qty"] == 10 and line["unit"] == "шт"
    assert line["line_total"] == total and line["vat_rate"] == "20.00"
    price_field = next(f for f in result.fields if f.path.endswith(".price"))
    assert price_field.raw_text != price and price_field.normalized_value == price
    assert price_field.confidence is None and price_field.status == "parsed"
    assert all(
        f.evidence and f.evidence[0].version_id == version for f in result.fields
    )
    assert result == extract_document(source, ExtractionConfig(version))


def words():
    return extract_words(render_page(SAMPLES / "invoice-c.pdf", 1))


def test_shift_columns():
    original = words()
    moved = []
    for w in original:
        x, y, x1, y1 = w.layout
        if 0.42 < w.y < 0.51 and 0.6 < w.x < 0.79:
            moved.append(replace(w, layout=(x - 0.025, y, x1 - 0.025, y1)))
        else:
            moved.append(w)
    rows = build_rows(moved)
    assert rows.complete and len(rows.rows) == 1
    assert extract_fields(moved, rows, "v1").invoice["lines"][0]["price"] == "5700.00"


def test_lost_row_is_not_zero():
    filtered = [w for w in words() if w.text != "D-10"]
    assert not build_rows(filtered).complete
    filtered = [w for w in words() if not 0.48 < w.y < 0.51]
    result = build_rows(filtered)
    assert not result.complete and result.diagnostics


def test_second_supplier_is_ambiguous():
    tokens = words()
    tokens.extend(
        [
            replace(
                w,
                text="1111111111" if w.text == "0000000000" else w.text,
                layout=(w.layout[0], 0.356, w.layout[2], 0.371),
            )
            for w in tokens
            if w.text in {"ИНН", "0000000000"}
        ]
    )
    fields = extract_fields(tokens, build_rows(tokens), "v")
    field = next(f for f in fields.values if f.path == "invoice.supplier_inn")
    assert field.status == "uncertain" and field.alternatives


def test_no_fabricated_checkbox():
    tokens = [w for w in words() if "RUB" not in w.text]
    fields = extract_fields(tokens, build_rows(tokens), "v")
    field = next(f for f in fields.values if f.path == "invoice.currency")
    assert (
        field.status == "missing"
        and not field.evidence
        and field.normalized_value is None
    )


@pytest.mark.parametrize("discount", ["5%", "1,023", "5OO,OO"])
def test_discount_is_never_truncated_to_a_number(discount):
    tokens = words()
    tokens.append(
        replace(
            tokens[-1],
            page_no=2,
            text=f"Скидка: {discount}",
            layout=(0.12, 0.93, 0.62, 0.95),
        )
    )
    fields = extract_fields(tokens, build_rows(tokens), "bill")
    field = next(f for f in fields.values if f.field_type == "discount")
    assert field.raw_text == discount and field.status == "uncertain"
    assert fields.invoice["discount"] is not None


def test_missing_header_and_malformed_cells_are_not_accepted():
    tokens = words()
    rows = build_rows([w for w in tokens if w.text.casefold() != "цена"])
    assert not rows.rows and rows.diagnostics
    prices = build_rows(tokens).rows[0].cells["price"]
    tokens = [replace(w, text="O,00") if w in prices else w for w in tokens]
    fields = extract_fields(tokens, build_rows(tokens), "bill")
    price = next(f for f in fields.values if f.field_type == "price")
    assert (
        price.normalized_value is None
        and price.status == "uncertain"
        and price.evidence
    )
