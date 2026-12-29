import json
from collections import Counter
from datetime import date
from hashlib import sha256
from itertools import pairwise
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image

from doclens.ml.dataset import Group, split_groups
from tests.support.evaluation_set import build_demo


def test_independent_inputs_and_truth(tmp_path: Path):
    path = tmp_path / "a"
    build_demo(path)
    truth = json.loads((path / "truth.json").read_text(encoding="utf-8"))
    data = [
        Group(**g)
        for g in json.loads((path / "groups.json").read_text(encoding="utf-8"))
    ]
    assert len(truth) == len(data) == 90
    assert len({g.original_id for g in data}) == 30
    assert len({g.layout for g in data}) == len({g.supplier_group for g in data}) == 3
    assert all(g.simulated for g in data)
    parts = split_groups(data)
    assert Counter(parts.values()) == {
        "development": 54,
        "validation": 18,
        "holdout": 18,
    }
    assert sorted(p.suffix for p in (path / "inputs").iterdir()) == sorted(
        [".pdf", ".png", ".jpg"] * 30
    )
    assert len({g.source_hash for g in data}) == 90
    for g in data:
        doc = truth[g.document_id]
        p = path / "inputs" / doc["file"]
        assert sha256(p.read_bytes()).hexdigest() == g.source_hash
        assert {
            parts[d.document_id] for d in data if d.original_id == g.original_id
        } == {parts[g.document_id]}
        fields = {f["path"]: f for f in doc["fields"]}
        assert len(fields) == len(doc["fields"])
        n = len(doc["order"]["lines"])
        assert len(fields) == 7 + 6 * n
        assert all(
            0 <= a < b <= 1 and 0 <= c < d <= 1
            for f in fields.values()
            for a, c, b, d in [f["boxes"][0]["bbox"]]
        )
        price = fields["invoice.lines.0.price"]
        original = truth[g.original_id + "-text"]
        base = next(
            f["value"]
            for f in original["fields"]
            if f["path"] == "invoice.lines.0.price"
        )
        assert (doc["order"]["lines"][0]["price"] != base) == bool(doc["changes"])
        assert price["value"] == (base if price["readable"] else None)
        if not price["readable"]:
            assert g.medium == "photo" and doc["variant"]["occluded"]
        if g.medium == "text":
            # Use a second PDF reader to verify the independently defined printed amounts.
            with pdfium.PdfDocument(p) as pdf:
                assert len(pdf) == 1
                page = pdf[0]
                w, h = page.get_size()
                text = page.get_textpage()
                for key, f in fields.items():
                    x, y, a, b = f["boxes"][0]["bbox"]
                    name = key.split(".")[-1]
                    # Two-line names are drawn in paint order. Read the top half first.
                    lines = (
                        (y, (y + b) / 2, b)
                        if name == "name" and b - y > 0.04
                        else (y, b)
                    )
                    content = " ".join(
                        text.get_text_bounded(
                            x * w, (1 - bottom) * h, a * w, (1 - top) * h
                        )
                        for top, bottom in pairwise(lines)
                    )
                    value = str(f["value"])
                    if name in {"price", "total", "line_total"}:
                        value = value.replace(".", ",")
                    if name == "unit":
                        value = "шт."
                    if name == "date":
                        value = date.fromisoformat(value).strftime("%d.%m.%Y")
                    if name == "vat_included":
                        value = "Без НДС"
                    assert " ".join(content.split()) == value, (
                        g.document_id,
                        key,
                        content,
                        value,
                    )
        else:
            with Image.open(p) as img:
                assert img.format in {"JPEG", "PNG"}
                assert img.width > 1400
                assert not img.getexif()
                # Independently inspect the final encoded raster after distortion.
                # A nonempty reference must include actual ink. Masked prices must not.
                with img.convert("L") as raster:
                    for key, f in fields.items():
                        x, y, a, b = f["boxes"][0]["bbox"]
                        region = (
                            round(x * img.width),
                            round(y * img.height),
                            round(a * img.width),
                            round(b * img.height),
                        )
                        with raster.crop(region) as patch:
                            assert (
                                bool(sum(patch.histogram()[:140])) == f["readable"]
                            ), (g.document_id, key)
    assert sum(not f["readable"] for d in truth.values() for f in d["fields"]) == 3
    build_demo(tmp_path / "b")
    assert (path / "truth.json").read_bytes() == (
        tmp_path / "b/truth.json"
    ).read_bytes()
    assert (path / "groups.json").read_bytes() == (
        tmp_path / "b/groups.json"
    ).read_bytes()
