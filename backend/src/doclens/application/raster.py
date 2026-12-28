"""Conservative review mode for raster amounts, separate from raw engine output."""

from collections.abc import Mapping
from typing import Any

type Row = Mapping[str, Any]
VERSION = "raster-review-1"
REASON = "RASTER_REVIEW_REQUIRED"
CRITICAL = frozenset({"price", "qty", "line_total", "total", "vat_total", "vat_rate"})


def needs_review(field: Row) -> bool:
    return (
        field.get("field_type") in CRITICAL
        and field.get("verification", "unreviewed") == "unreviewed"
        and (
            field.get("engine") == "ocr"
            or any(r.get("engine") == "ocr" for r in field.get("evidence", ()))
        )
    )


def mark_required(fields: list[dict[str, Any]]) -> bool:
    """Mark working copies. Preserve source, confidence, value, and every previous warning."""
    marked = False
    for f in fields:
        if not needs_review(f):
            continue
        if f["status"] == "parsed":
            f["status"] = "uncertain"
        if REASON not in f["reasons"]:
            f["reasons"] = [*f["reasons"], REASON]
        marked = True
    return marked


def legacy(view: Row) -> bool:
    check = view.get("check")
    return bool(
        check
        and check["decision_status"] == "pending"
        and check["input_versions"].get("raster_review") != VERSION
        and any(needs_review(f) for f in view["fields"])
    )
