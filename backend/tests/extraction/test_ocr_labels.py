"""OCR-only caption recovery never edits numeric values, identifiers or proof."""

from dataclasses import replace

import pytest

from doclens.extraction.field_parser import header_candidates
from doclens.extraction.page_geometry import corners
from doclens.extraction.table_parser import join_page_rows
from doclens.extraction.text_layer import Word


def line(y, *words, engine="ocr"):
    result = []
    for i, t in enumerate(words):
        left = 0.02 + i * 0.15
        box = (left, y, left + 0.1, y + 0.02)
        result.append(
            Word(t, 1, box, corners(box), engine, 0.97 if engine == "ocr" else None)
        )
    return result


@pytest.mark.parametrize("heading", ["Еd.", "Eд.", "Ed."])
def test_six_distinct_ocr_titles(heading):
    cols = line(0.3, "Код", "Описание", heading, "Кол-во", "Цена", "Сумма")
    row = line(0.4, "Еd.", "Мотор", "шт", "1", "3O,00", "30,00")
    out = join_page_rows([cols + row])
    assert len(out.rows) == 1
    assert out.rows[0].cells["sku"] == (row[0],)
    assert out.rows[0].cells["price"][0].text == "3O,00"
    assert out.rows[0].cells["unit"][0].text == "шт"
    for unknown in ["Еf.", "код", "штук", "d", ""]:
        uncertain = [*cols[:2], replace(cols[2], text=unknown), *cols[3:]]
        assert not join_page_rows([uncertain + row]).rows
    native = [replace(w, engine="text") for w in cols]
    assert not join_page_rows([native + row]).rows


@pytest.mark.parametrize("caption", ["Oт", "OT", "оT"])
def test_mixed_alphabet_ocr_captions_only(caption):
    title = line(0.02, "Счёт № 009501", caption + " 18.01.2026")
    vendor = line(0.1, "Поставщик ООО Линия, ИHН 0045123456")
    buyer = line(0.2, "Покупатель Бюро") + line(0.25, "ИHH 2221212121")
    found = header_candidates(title + vendor + buyer)
    assert found["date"] == [("18.01.2026", (title[1],))]
    assert found["supplier_inn"] == [("0045123456", tuple(vendor))]
    assert found["supplier_name"][0][0] == "ООО Линия"
    assert "supplier_inn" not in header_candidates(line(0.15, "ИHH OO45123456"))
    assert "date" not in header_candidates(line(0.16, "Лот OT 18.01.2026"))
    assert "date" not in header_candidates(line(0.1, "Счёт № 31 OT 18.O1.2026"))
    native = [replace(w, engine="text") for w in title + vendor]
    assert not {"date", "supplier_inn"} & header_candidates(native).keys()
