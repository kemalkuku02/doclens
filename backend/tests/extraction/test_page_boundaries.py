"""Check row identity and proof across page boundaries, independent of order values."""

from dataclasses import replace
from uuid import uuid4

import pytest

from doclens.domain.reconcile import reconcile
from doclens.domain.types import Policy, Snapshot
from doclens.extraction import ExtractionConfig, extract_document
from doclens.extraction.field_parser import extract_fields
from doclens.extraction.page_geometry import Transform, corners, map_to_original
from doclens.extraction.table_parser import build_rows, join_page_rows
from doclens.extraction.text_layer import Word
from tests.support.page_cases import pages_pdf


def token(text, x, y, page=1, w=0.064):
    box = (x - w / 2, y - 0.008, x + w / 2, y + 0.008)
    return Word(text, page, box, corners(box))


titles = ("Артикул", "Наименование", "Ед.", "Кол-во", "Цена", "Сумма")
items = ("X-37", "Кабель", "шт.", "2", "15,00", "30,00")


def row(page, y, cells):
    return [
        token(t, x, y, page)
        for t, x in zip(cells, (0.09, 0.28, 0.49, 0.59, 0.73, 0.89), strict=True)
        if t
    ]


def find(fields, key):
    return next(f for f in fields if f.field_type == key)


def test_boundary_rows(tmp_path):
    doc = extract_document(pages_pdf(tmp_path), ExtractionConfig(str(uuid4())))
    assert doc.invoice["complete"], doc.diagnostics
    assert doc.invoice["total"] == "60.00"
    a, b = doc.invoice["lines"]
    assert a["sku"] == b["sku"] == "X-37" and a["line_id"] != b["line_id"]
    assert a["name"] == "Кабель для помещения" and b["name"] == "Кабель"
    assert a["price"] == b["price"] == "15.00" and a["qty"] == b["qty"] == 2
    assert [ref.page_no for ref in find(doc.fields, "name").evidence] == [1, 2]
    assert [ref.page_no for ref in find(doc.fields, "price").evidence] == [1]
    assert find(doc.fields, "total").evidence[0].page_no == 2
    assert not doc.uncertain


def test_split_header_and_last_page_without_header():
    a = row(
        1,
        0.52,
        ("Номенклатурный", "Наименование", "Единица", "Кол-во", "Цена", "Сумма"),
    )
    a += row(1, 0.54, ("код", "товара", "измерения", None, None, None))
    a += row(1, 0.62, items) + [token("Промежуточный итог 30,00", 0.7, 0.88)]
    b = row(2, 0.12, items) + [
        token("Всего позиций 2", 0.3, 0.65, 2),
        token("Итого 60,00", 0.73, 0.78, 2),
    ]
    result = join_page_rows([a, b])
    assert result.complete and len(result.rows) == 2
    assert result.rows[1].cells["sku"][0].text == "X-37"


@pytest.mark.parametrize("orphan", ["Запасная часть", "2", "№ 17", "кабель 15,00"])
def test_fragments_have_a_page_and_block_coincidental_total(orphan):
    a = row(1, 0.68, titles) + row(1, 0.83, items)
    b = row(2, 0.07, titles) + [
        token(orphan, 0.28, 0.12, 2),
        token("Итого 30,00", 0.76, 0.65, 2),
    ]
    table = join_page_rows([a, b])
    assert not table.complete and table.fragments
    assert len(table.rows) == 1 and table.fragments[0][0].text == orphan
    result = extract_fields(a + b, table, "v")
    field = find(result.values, "fragment")
    assert field.raw_text == orphan and field.evidence[0].page_no == 2
    assert field.status == "uncertain" and field.reasons
    payload = {"invoice": result.invoice, "evidence": {"uncertain": [field.path]}}
    check = reconcile(Snapshot.from_input("two_way", payload), Policy()).to_dict()
    assert check["check_status"] == "blocked" and check["amounts"] is None
    assert any(
        f["path"] == field.path and f["code"] == "OCR_UNCERTAIN"
        for f in check["findings"]
    )


def test_overlap_is_not_a_valid_row():
    words = row(1, 0.32, titles) + row(1, 0.42, items)
    words[-2] = token("15,00", 0.798, 0.42, w=0.115)
    table = build_rows(words)
    assert not table.complete and table.fragments


@pytest.mark.parametrize(
    "after",
    [
        "Всего позиций г",
        "Всего наименований 2",
        "Всего позиций 1O",
        "Всего позиций 0000000000001",
    ],
)
def test_suspicious_counts(after):
    table = build_rows(
        row(1, 0.35, titles) + row(1, 0.48, items) + [token(after, 0.23, 0.7)]
    )
    assert not table.complete and table.diagnostics


def test_missing_header_with_later_valid_table_preserves_earlier_row():
    bad = row(1, 0.22, ("Код", "Товар", "Ед.", "Кол-во", "?", "Сумма")) + row(
        1, 0.32, items
    )
    table = join_page_rows([bad, row(2, 0.1, titles) + row(2, 0.19, items)])
    assert not table.complete
    assert any("X-37" in {w.text for w in cell} for cell in table.fragments)


def test_no_gluing_over_a_blank_page_or_after_total():
    for last, page in [("Итого 30,00", 2), ("Страница 1", 3)]:
        a = row(1, 0.65, titles) + row(1, 0.84, items) + [token(last, 0.89, 0.97)]
        b = row(page, 0.09, titles) + [token("для помещения", 0.28, 0.14, page)]
        result = join_page_rows([a, b])
        assert not result.complete and result.fragments
        assert len(result.rows[0].cells["name"]) == 1


def test_money_conflict_not_erased_by_join():
    words = row(1, 0.15, titles) + row(1, 0.22, items)
    words[-2] = replace(words[-2], conflicts=("19,00",))
    field = find(extract_fields(words, join_page_rows([words]), "a").values, "price")
    assert field.status == "uncertain" and "19,00" in field.alternatives


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_inverse_rotation_crop_and_photo_pixels(angle):
    mapping = (
        Transform.rotation(angle)
        .then(Transform((0.91, 0.017, 0.011, -0.01, 0.92, 0.035, 0.03, 0.044, 1)))
        .then(Transform.scale(1200, 1540))
    )
    for point in [(0, 0), (0.72, 0.21), (0.21, 0.98), (1, 1)]:
        current = tuple(round(n) for n in mapping.apply(point))
        x, y = map_to_original(current, mapping)
        assert abs(x - point[0]) * 1654 <= 2 and abs(y - point[1]) * 2000 <= 2


@pytest.mark.parametrize("sku", ["Итого", "НДС", "Подпись", "Кабель"])
def test_label_which_has_item_geometry_does_not_hide_item(sku):
    tokens = (
        row(1, 0.15, titles) + row(1, 0.22, items) + row(1, 0.27, (sku, *items[1:]))
    )
    result = build_rows(tokens)
    assert len(result.rows) == 2 or (result.fragments and not result.complete)


def test_unknown_fee_cannot_be_ignored():
    result = build_rows(
        row(1, 0.15, titles)
        + row(1, 0.22, items)
        + [
            token("Доставка", 0.2, 0.27),
            token("100,00", 0.89, 0.27),
            token("Итого 30,00", 0.78, 0.41),
        ]
    )
    assert not result.complete and result.fragments


def test_second_line_of_header_must_not_consume_a_position():
    result = build_rows(
        row(1, 0.15, titles) + [token("Товар", 0.27, 0.175)] + row(1, 0.21, items)
    )
    assert not result.complete and result.fragments


def test_orphan_numeric_row_below_final_count():
    result = build_rows(
        row(1, 0.15, titles)
        + row(1, 0.22, items)
        + [
            token("Всего позиций 1", 0.2, 0.27),
            token("X-54", 0.09, 0.29),
            token("32,00", 0.89, 0.29),
            token("Итого 30,00", 0.76, 0.41),
        ]
    )
    assert not result.complete and result.fragments
