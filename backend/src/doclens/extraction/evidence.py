from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from doclens.extraction.field_parser import Fields

from doclens.extraction.page_geometry import Box, GeometryError, Polygon, bounds
from doclens.extraction.text_layer import Word


@dataclass(frozen=True)
class EvidenceRef:
    version_id: str
    page_no: int
    bbox: Box
    polygon: Polygon = ()
    engine: str = "text"

    def __post_init__(self) -> None:
        x, y, x1, y1 = self.bbox
        if (
            not self.version_id
            or self.page_no < 1
            or not (0 <= x < x1 <= 1 and 0 <= y < y1 <= 1)
        ):
            raise GeometryError("Некорректная ссылка на оригинал")
        if self.polygon and (
            len(self.polygon) < 3 or bounds(self.polygon) != self.bbox
        ):
            raise GeometryError("Границы фрагмента не совпадают с выделением")


def evidence_for(words: Sequence[Word], version_id: str) -> tuple[EvidenceRef, ...]:
    """Keep distinct page/line fragments instead of spanning unrelated text."""
    groups: list[list[Word]] = []
    for word in words:
        last = groups[-1][-1] if groups else None
        if (
            last is None
            or last.page_no != word.page_no
            or last.engine != word.engine
            or abs(last.y - word.y) > 0.6 * max(last.height, word.height)
            or word.layout[0] - last.layout[2] > 0.055
        ):
            groups.append([])
        groups[-1].append(word)
    refs = []
    for group in groups:
        points = tuple(point for word in group for point in word.polygon)
        box = bounds(points)
        first = group[0]
        if len(group) == 1:
            polygon = first.polygon
        else:
            end = group[-1]
            polygon = (
                first.polygon[0],
                end.polygon[1],
                end.polygon[2],
                first.polygon[3],
            )
            if bounds(polygon) != box:
                from doclens.extraction.page_geometry import corners

                polygon = corners(box)
        refs.append(EvidenceRef(version_id, first.page_no, box, polygon, first.engine))
    return tuple(refs)


def attach_evidence(
    fields: "Fields", pages: set[int]
) -> dict[str, tuple[EvidenceRef, ...]]:
    result = {}
    for field in fields.values:
        for ref in field.evidence:
            if ref.page_no not in pages:
                raise GeometryError("Фрагмент ссылается на отсутствующую страницу")
        result[field.id] = field.evidence
    return result
