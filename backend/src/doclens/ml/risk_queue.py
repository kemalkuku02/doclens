"""Deterministic review queue. Never change a field, finding, amount or decision."""

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

type Record = Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class ReviewItem:
    field_id: str | None
    finding_id: str | None
    path: str
    page_no: int | None
    reason: str
    confidence: float | None
    total_delta: str | None = None


@dataclass(frozen=True, slots=True)
class ReviewQueue:
    mandatory: tuple[ReviewItem, ...]
    additional: tuple[ReviewItem, ...]
    eligible: int
    budget: int
    policy: str = "rules-1"


def _page(row: Record) -> int | None:
    return min((int(e["page_no"]) for e in row.get("evidence", ())), default=None)


def _position(item: ReviewItem) -> tuple[int, int, str, str]:
    parts = item.path.split(".")
    line = int(parts[2]) if len(parts) > 2 and parts[2].isdecimal() else -1
    return (
        item.page_no or 10**6,
        line,
        item.path,
        item.finding_id or item.field_id or "",
    )


def rank_fields(
    fields: Sequence[Record],
    findings: Sequence[Record],
    budget: int = 20,
    model: object = None,
) -> ReviewQueue:
    """Budget is a percentage of eligible fields. The optional argument is reserved; rules always apply."""
    if type(budget) is not int or not 0 <= budget <= 100:
        raise ValueError("budget must be an integer percentage")
    by_path = {row["path"]: row for row in fields}
    required = []
    used = set()
    for issue in findings:
        row = by_path.get(issue["path"], {})
        identifier = issue.get("field_id") or row.get("id")
        used.add(identifier)
        required.append(
            (
                not issue.get("blocking", True),
                ReviewItem(
                    identifier,
                    issue["id"],
                    issue["path"],
                    _page(row),
                    issue["explanation"],
                    row.get("confidence"),
                    issue.get("total_delta"),
                ),
            )
        )

    extras = []
    for field in fields:
        if (
            field["id"] in used
            or field.get("verification", "unreviewed") != "unreviewed"
        ):
            continue
        page = _page(field)
        score = field.get("confidence")
        status = field["status"]
        if (
            status != "parsed"
            or not page
            or "SOURCE_CONFLICT" in field.get("reasons", ())
        ):
            reason = (
                "Заполните поле по оригиналу"
                if status == "missing"
                else "Проверьте источник и прочтение"
            )
            required.append(
                (
                    False,
                    ReviewItem(field["id"], None, field["path"], page, reason, score),
                )
            )
            continue
        small = bool(field.get("small_print"))
        if small:
            reason = "Мелкий текст на изображении"
        elif score is not None:
            reason = "Проверьте чтение OCR"
        else:
            reason = "Выборочная проверка без оценки OCR"
        candidate = ReviewItem(field["id"], None, field["path"], page, reason, score)
        extras.append(
            ((not small, score is None, score or 0, _position(candidate)), candidate)
        )

    required.sort(key=lambda pair: (pair[0], _position(pair[1])))
    extras.sort(key=lambda pair: pair[0])
    count = (budget * len(extras) + 99) // 100
    return ReviewQueue(
        tuple(q for _, q in required),
        tuple(q for _, q in extras[:count]),
        len(extras),
        budget,
    )


def queue_for(view: Record, budget: int = 20) -> ReviewQueue:
    """Use exactly the same signal for small print during review and evaluation."""
    heights = {page["page_no"]: page["height"] for page in view["pages"]}
    rows = []
    for field in view["fields"]:
        small = any(
            ref.get("engine") == "ocr"
            and ref.get("bbox")
            and 0
            < (ref["bbox"][3] - ref["bbox"][1]) * heights.get(ref["page_no"], 0)
            < 14
            for ref in field.get("evidence", ())
        )
        rows.append({**field, "small_print": small})
    return rank_fields(rows, view["check"]["findings"], budget)


def pin_queue(view: dict[str, Any]) -> None:
    """Persist the baseline ordering with the immutable check, before human review."""
    view["review_queue"] = asdict(queue_for(view))
