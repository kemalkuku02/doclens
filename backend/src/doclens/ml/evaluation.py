"""Score immutable first-pass predictions against an independent reference.

The alignment sees only page indices, box heights, centres and row order.
Fields missing from a prediction are counted even when an entire page failed.
"""

import itertools
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field, fields
from math import ceil, isfinite
from statistics import median
from typing import Any

from doclens.ml.dataset import Group, split_groups

type Item = Mapping[str, Any]
type Rows = dict[int, list[Item]]
type Mark = tuple[int, float, float]
type Box = tuple[float, float, float, float]
BUDGETS = (10, 20, 30)
CRITICAL = {"qty", "price", "line_total", "total"}


def percentile(values: Sequence[float], p: float) -> float | None:
    """Nearest rank, without interpolating between observed latencies."""
    if not 0 < p <= 1:
        raise ValueError("Invalid percentile")
    if not values:
        return None
    return sorted(values)[ceil(len(values) * p) - 1]


def ratio(n: float, d: int) -> float | None:
    return n / d if d else None


@dataclass(slots=True)
class FieldScore:
    readable: int = 0
    correct: int = 0
    missing: int = 0
    extra: int = 0
    unreadable: int = 0
    unsafe: int = 0

    @property
    def rate(self) -> float | None:
        return ratio(self.correct, self.readable)


@dataclass(slots=True)
class Geometry:
    annotated: int = 0
    page_hits: int = 0
    hits: int = 0
    composite_hits: int = 0
    composite_iou: float = 0.0
    iou_sum: float = 0
    parsed: int = 0
    parsed_without_source: int = 0

    @property
    def mean_iou(self) -> float | None:
        return ratio(self.iou_sum, self.annotated)


@dataclass(slots=True)
class QueueScore:
    mandatory: int = 0
    additional: int = 0
    presented: int = 0
    flagged: int = 0
    critical: int = 0
    missed: int = 0

    @property
    def precision(self) -> float | None:
        return ratio(self.flagged, self.presented)


@dataclass(slots=True)
class Slice:
    documents: int = 0
    pages: int = 0
    missing_pages: int = 0
    missing_documents: int = 0
    rows: int = 0
    rows_readable: int = 0
    rows_correct: int = 0
    rows_missing: int = 0
    rows_extra: int = 0
    rows_repeated: int = 0
    hidden_findings: int = 0
    blocked: int = 0
    changes: int = 0
    changes_found: int = 0
    changes_blocked: int = 0
    changes_silent: int = 0
    unreadable_unprotected: int = 0
    geometry: Geometry = field(default_factory=Geometry)
    fields: dict[str, FieldScore] = field(default_factory=dict)
    queue: dict[int, QueueScore] = field(
        default_factory=lambda: {k: QueueScore() for k in BUDGETS}
    )

    def add(self, other: "Slice") -> None:
        def combine(a: Any, b: Any) -> None:
            for attr in fields(b):
                v = getattr(b, attr.name)
                if isinstance(v, (int, float)):
                    setattr(a, attr.name, getattr(a, attr.name) + v)

        combine(self, other)
        combine(self.geometry, other.geometry)
        for key, score in other.fields.items():
            combine(self.fields.setdefault(key, FieldScore()), score)
        for k, value in other.queue.items():
            combine(self.queue[k], value)

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["row_rate"] = ratio(self.rows_correct, self.rows_readable)
        result["geometry"]["mean_iou"] = self.geometry.mean_iou
        result["geometry"]["composite_mean"] = ratio(
            self.geometry.composite_iou, self.geometry.annotated
        )
        for key, score in self.fields.items():
            result["fields"][key]["rate"] = score.rate
        for k, value in self.queue.items():
            result["queue"][k]["precision"] = value.precision
            result["queue"][k]["miss_rate"] = ratio(value.missed, value.critical)
        return result


@dataclass(slots=True)
class Metrics:
    overall: Slice
    by_medium: dict[str, Slice]
    by_layout: dict[str, Slice]
    holdout: dict[str, Slice]
    by_document: dict[str, Slice]
    issues: list[dict[str, Any]]
    simulated: bool


def _rect(ref: Item) -> Box | None:
    xy = ref.get("bbox")
    if not xy or len(xy) != 4:
        return None
    x, y, a, b = map(float, xy)
    if not (0 <= x < a <= 1 and 0 <= y < b <= 1 and all(map(isfinite, (x, y, a, b)))):
        return None
    return x, y, a, b


def iou(left: Box, right: Box) -> float:
    x, y, a, b = left
    u, v, c, d = right
    intersection = max(0.0, min(a, c) - max(x, u)) * max(0.0, min(b, d) - max(y, v))
    return intersection / ((a - x) * (b - y) + (c - u) * (d - v) - intersection)


def _line(path: str) -> int | None:
    parts = path.split(".")
    return (
        int(parts[2])
        if len(parts) == 4
        and parts[:2] == ["invoice", "lines"]
        and parts[2].isdecimal()
        else None
    )


def _rows(items: Sequence[Item]) -> Rows:
    by_index: Rows = defaultdict(list)
    for f in items:
        index = _line(f["path"])
        if index is not None:
            by_index[index].append(f)
    return dict(sorted(by_index.items()))


def _position(items: Sequence[Item]) -> Mark | None:
    pages: dict[int, list[Box]] = defaultdict(list)
    for f in items:
        if f["path"].endswith(".vat_rate"):
            continue  # may be printed once in the header
        refs = f.get("boxes") or f.get("evidence")
        if refs and (box := _rect(refs[0])):
            pages[refs[0]["page_no"]].append(box)
    if not pages:
        return None
    page = max(pages, key=lambda n: len(pages[n]))
    cells = pages[page]
    return (
        page,
        median((b[1] + b[3]) / 2 for b in cells),
        median((b[3] - b[1]) for b in cells),
    )


def _overlap(a: Mark, b: Mark) -> float:
    if a[0] != b[0]:
        return 0.0
    return max(0.0, 1 - abs(a[1] - b[1]) / max(a[2], b[2]))


def _align(expected: Rows, actual: Rows) -> tuple[dict[int, int], int]:
    """Monotone assignment. Prefer more rows, then smaller vertical displacement."""
    xs = list(expected)
    ys = list(actual)
    targets = [_position(row) for row in expected.values()]
    sources = [_position(row) for row in actual.values()]
    # Only two score rows and a byte per traceback cell are needed.
    trace = [bytearray(len(ys) + 1) for _ in range(len(xs) + 1)]
    prev = [(0, 0.0)] * (len(ys) + 1)
    for i, a in enumerate(targets, 1):
        curr = [(0, 0.0)]
        for j, b in enumerate(sources, 1):
            similarity = _overlap(a, b) if a and b else float(xs[i - 1] == ys[j - 1])
            match = (prev[j - 1][0] + 1, prev[j - 1][1] + similarity)
            best = max(prev[j], curr[-1])
            if similarity and match > best:
                trace[i][j] = 1
                curr.append(match)
            else:
                trace[i][j] = 2 if best == prev[j] else 3
                curr.append(best)
        prev = curr
    matches = {}
    i, j = len(xs), len(ys)
    while i and j:
        if trace[i][j] == 1:
            matches[xs[i - 1]] = ys[j - 1]
            i -= 1
            j -= 1
        elif trace[i][j] == 2:
            i -= 1
        else:
            j -= 1
    drawn = set(matches.values())
    repeated = sum(
        1
        for k, b in zip(ys, sources, strict=True)
        if k not in drawn and b and any(a and _overlap(a, b) > 0.5 for a in targets)
    )
    return matches, repeated


def _remap(path: str, mapping: dict[int, int]) -> str | None:
    row = _line(path)
    if row is None:
        return path
    if row not in mapping:
        return None
    return f"invoice.lines.{mapping[row]}." + path.rsplit(".", 1)[-1]


def _area(boxes: Sequence[Box]) -> float:
    """Area of a union of reference rectangles, counting overlaps once."""
    xs = sorted({x for box in boxes for x in (box[0], box[2])})
    total = 0.0
    for left, right in itertools.pairwise(xs):
        spans = sorted((y, b) for x, y, a, b in boxes if x < right and a > left)
        bottom = 0.0
        for top, end in spans:
            total += max(0.0, end - max(top, bottom)) * (right - left)
            bottom = max(bottom, end)
    return total


def _composite(labels: Sequence[Item], refs: Sequence[Item]) -> float:
    """IoU of all highlighted fragments, keeping distinct pages separate."""
    pages = {r["page_no"] for r in (*labels, *refs)}
    intersection = union = 0.0
    for n in pages:
        left = [xy for b in labels if b["page_no"] == n and (xy := _rect(b))]
        right = [xy for b in refs if b["page_no"] == n and (xy := _rect(b))]
        covered = _area(left + right)
        union += covered
        intersection += _area(left) + _area(right) - covered
    return max(0.0, min(1.0, intersection / union)) if union else 0.0


def _source(geometry: Geometry, boxes: Sequence[Item], refs: Sequence[Item]) -> float:
    """Score the UI's first link. Missing references contribute a zero."""
    geometry.annotated += 1
    composite = _composite(boxes, refs)
    geometry.composite_hits += int(composite >= 0.5)
    geometry.composite_iou += composite
    if not refs or not (observed := _rect(refs[0])):
        return 0.0
    candidates = [
        label for label in boxes if label["page_no"] == refs[0].get("page_no")
    ]
    geometry.page_hits += int(bool(candidates))
    best = max(
        (iou(observed, box) for ref in candidates if (box := _rect(ref))), default=0.0
    )
    geometry.hits += int(best >= 0.5)
    geometry.iou_sum += best
    return best


def _document(doc: str, truth: Item, pred: Item, issues: list[dict[str, Any]]) -> Slice:
    expected = truth["fields"]
    observed = pred.get("fields", [])
    required_pages = set(range(1, truth["pages"] + 1))
    seen = {p["page_no"] for p in pred.get("pages", ())}
    s = Slice(
        documents=1,
        pages=len(required_pages),
        missing_documents=int(not pred),
        missing_pages=len(required_pages - seen),
    )
    s.hidden_findings = pred.get("hidden_findings", 0)
    s.blocked = int(pred.get("check_status") == "blocked")
    exp_rows = _rows(expected)
    got_rows = _rows(observed)
    matches, s.rows_repeated = _align(exp_rows, got_rows)
    s.rows = len(exp_rows)
    s.rows_missing = s.rows - len(matches)
    s.rows_extra = len(got_rows) - len(matches)
    mistakes = set()
    critical = set()
    by_path = {f["path"]: f for f in observed}
    if len(by_path) != len(observed) or len({f["path"] for f in expected}) != len(
        expected
    ):
        raise ValueError("Repeated field path")
    for f in observed:
        if f.get("status") == "parsed":
            s.geometry.parsed += 1
            if not any(
                r.get("page_no") in seen and _rect(r) for r in f.get("evidence", ())
            ):
                s.geometry.parsed_without_source += 1
    unreadable_rows = set()
    faulty_rows = set()
    changes = set(truth.get("changes", []))
    blocking = not pred.get("accept_allowed", False)
    for label in expected:
        path = label["path"]
        actual_path = _remap(path, matches)
        name = path.rsplit(".", 1)[-1]
        idx = _line(path)
        got = by_path.pop(actual_path, {}) if actual_path else {}
        score = s.fields.setdefault(name, FieldScore())
        value = got.get("normalized_value")
        if path in changes:
            s.changes += 1
            if actual_path and actual_path in pred.get("price_findings", []):
                s.changes_found += 1
            elif blocking:
                s.changes_blocked += 1
            else:
                s.changes_silent += 1
                issues.append(
                    {"document": doc, "path": path, "kind": "silent_price_change"}
                )
        if not label["readable"]:
            score.unreadable += 1
            if idx is not None:
                unreadable_rows.add(idx)
            if got.get("status") == "parsed":
                score.unsafe += 1
                issues.append(
                    {"document": doc, "path": path, "kind": "unreadable_parsed"}
                )
            if not blocking:
                s.unreadable_unprotected += 1
            continue
        score.readable += 1
        if label.get("boxes"):
            overlap = _source(s.geometry, label["boxes"], got.get("evidence", ()))
            if overlap < 0.5:
                issues.append(
                    {
                        "document": doc,
                        "path": path,
                        "kind": "reference",
                        "iou": round(overlap, 5),
                    }
                )
        if (
            value is not None
            and type(value) is type(label["value"])
            and value == label["value"]
        ):
            score.correct += 1
            continue
        score.missing += int(value is None)
        if idx is not None:
            faulty_rows.add(idx)
        target = actual_path if actual_path is not None else "absent/" + path
        mistakes.add(target)
        if name in CRITICAL:
            critical.add(target)
        issues.append(
            {
                "document": doc,
                "path": path,
                "kind": "missing" if value is None else "wrong",
            }
        )
    for key, extra in by_path.items():
        name = (
            key.rsplit(".", 1)[-1]
            if _line(key) is not None
            else extra.get("field_type", key.rsplit(".", 1)[-1])
        )
        if extra.get("normalized_value") is None and not extra.get("raw_text"):
            continue
        s.fields.setdefault(name, FieldScore()).extra += 1
        mistakes.add(key)
        if name in CRITICAL:
            critical.add(key)
        if (row := _line(key)) is not None:
            faulty_rows.update(i for i, j in matches.items() if j == row)
        issues.append({"document": doc, "path": key, "kind": "extra"})
    s.rows_readable = s.rows - len(unreadable_rows)
    s.rows_correct = len(set(matches) - faulty_rows - unreadable_rows)
    for k, q in s.queue.items():
        data = pred.get("queues", {}).get(str(k), {})
        mandatory = data.get("mandatory", [])
        additional = data.get("additional", [])
        presented = set(mandatory) | set(additional)
        q.mandatory = len(mandatory)
        q.additional = len(additional)
        q.presented = len(presented)
        q.flagged = len(presented & mistakes)
        q.critical = len(critical)
        q.missed = len(critical - presented)
    return s


def evaluate(
    predictions: Mapping[str, Item], truth: Mapping[str, Item], groups: Sequence[Group]
) -> Metrics:
    """One labelled cohort only. Missing results count, stray predictions fail."""
    sources = {x.simulated for x in groups}
    if len(sources) != 1:
        raise ValueError("Separate real and synthetic cohorts")
    parts = split_groups(groups)
    if set(parts) != set(truth) or set(predictions) - set(truth):
        raise ValueError("Input and manifest do not match")
    metrics = Metrics(Slice(), {}, {}, {}, {}, [], sources.pop())
    for g in sorted(groups, key=lambda g: g.document_id):
        doc = g.document_id
        pred = predictions.get(doc, {})
        if pred.get("source_hash", g.source_hash) != g.source_hash:
            raise ValueError("Source hash mismatch")
        sample = _document(doc, truth[doc], pred, metrics.issues)
        metrics.by_document[doc] = sample
        metrics.overall.add(sample)
        metrics.by_medium.setdefault(g.medium, Slice()).add(sample)
        metrics.by_layout.setdefault(g.layout, Slice()).add(sample)
        if parts[doc] == "holdout":
            metrics.holdout.setdefault(g.medium, Slice()).add(sample)
    return metrics


def with_review(
    extracted: Item, order: Item, *, require_raster: bool = True
) -> dict[str, Any]:
    """Only after OCR, compare the pinned ledger order and compute the real rule queues.

    Emulate the single registered supplier lookup with an exact name and tax ID.
    No expected invoice fields enter this step.
    """
    from doclens.application.raster import mark_required
    from doclens.domain.reconcile import reconcile
    from doclens.domain.types import Policy, Snapshot
    from doclens.ml.risk_queue import queue_for

    invoice = dict(extracted["invoice"])
    if all(
        invoice.get(k) and invoice[k] == order.get(k)
        for k in ("supplier_name", "supplier_inn")
    ):
        invoice["supplier_id"] = order.get("supplier_id")
    working = [dict(f) for f in extracted["fields"]]
    if require_raster:
        mark_required(working)
    uncertain = set(extracted["uncertain"]) | {
        f["path"] for f in working if f["status"] == "uncertain"
    }
    snapshot = Snapshot.from_input(
        "two_way",
        {
            "invoice": invoice,
            "order": order,
            "evidence": {"uncertain": uncertain},
        },
    )
    check = reconcile(snapshot, Policy()).to_dict()
    view = {**extracted, "fields": working, "check": check}
    queues = {}
    hidden = 0
    for budget in BUDGETS:
        q = queue_for(view, budget)
        kept = {row.finding_id for row in q.mandatory}
        hidden = max(hidden, sum(f["id"] not in kept for f in check["findings"]))
        queues[str(budget)] = {
            "mandatory": [x.path for x in q.mandatory],
            "additional": [x.path for x in q.additional],
        }
    return {
        **extracted,
        "price_findings": [
            f["path"] for f in check["findings"] if f["code"] == "PRICE_MISMATCH"
        ],
        "queues": queues,
        "accept_allowed": check["accept_allowed"],
        "hidden_findings": hidden,
        "check_status": check["check_status"],
    }
