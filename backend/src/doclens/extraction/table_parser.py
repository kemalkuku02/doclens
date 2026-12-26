"""Find a table from header words and relative alignment, never from order data."""

import itertools
import re
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median

from doclens.extraction.ingest import limit
from doclens.extraction.text_layer import Word

COLUMNS = {
    "sku": {"артикул", "код", "sku", "арт", "номенклатурныйкод"},
    "name": {
        "товар",
        "товары",
        "наименование",
        "номенклатура",
        "описание",
        "наименованиетовара",
        "позиция",
    },
    "qty": {"колво", "количество", "кол"},
    "unit": {"ед", "едизм", "единица", "единицa", "единицаизмерения"},
    "price": {"цена", "ценазаед", "стоимостьединицы"},
    "line_total": {"сумма", "стоимость", "всего", "суммасндс"},
}
Cell = tuple[Word, ...]


def as_text(words: Sequence[Word]) -> str:
    return " ".join(w.text.strip() for w in words).strip()


def bands(words: Sequence[Word]) -> list[Cell]:
    output = []
    group: list[Word] = []
    for w in sorted(words, key=lambda a: (a.page_no, a.y, a.x)):
        if group and (
            w.page_no != group[0].page_no
            or abs(w.y - group[0].y) > 0.57 * max(w.height, group[0].height)
        ):
            output.append(tuple(sorted(group, key=lambda a: a.x)))
            group = []
        group.append(w)
    if group:
        output.append(tuple(sorted(group, key=lambda a: a.x)))
    return output


def key(text: str) -> str:
    return re.sub("[^а-яa-z0-9]", "", text.casefold().replace("ё", "е"))


@dataclass(frozen=True)
class Column:
    name: str
    left: float
    right: float


@dataclass(frozen=True)
class Row:
    page_no: int
    cells: dict[str, Cell]


@dataclass(frozen=True)
class TableResult:
    rows: tuple[Row, ...]
    diagnostics: tuple[str, ...]
    fragments: tuple[Cell, ...]
    layout: tuple[Column, ...]

    @property
    def complete(self) -> bool:
        return bool(self.rows) and not self.fragments and not self.diagnostics


def header(group: Cell) -> tuple[Column, ...]:
    found: dict[str, Word] = {}
    for w in group:
        for name, labels in COLUMNS.items():
            if key(w.text) in labels:
                if name in found:
                    return ()
                found[name] = w
    if len(found) != len(COLUMNS):
        return ()
    ordered = sorted(found.items(), key=lambda item: item[1].x)
    edges = [0.0]
    for (_, prev), (_, nxt) in itertools.pairwise(ordered):
        edges.append((prev.layout[2] + nxt.layout[0]) / 2)
    edges.append(1.0)
    return tuple(
        Column(label, edges[i], edges[i + 1]) for i, (label, _) in enumerate(ordered)
    )


def split_cells(group: Cell, layout: tuple[Column, ...]) -> dict[str, Cell]:
    return {
        col.name: tuple(w for w in group if col.left <= w.x < col.right)
        for col in layout
    }


def build_rows(words: Sequence[Word], layout: tuple[Column, ...] = ()) -> TableResult:
    rows: list[Row] = []
    issues = []
    fragments = []
    active = bool(layout)
    found = active
    stated = None
    last_y = 0.0
    for group in bands(words):
        label = as_text(group).casefold().replace("ё", "е")
        columns = header(group)
        if columns:
            layout = columns
            found = active = True
            continue
        count = re.search(r"всего\s+(?:наименований|позиций)\s*[:\-]?\s*(\d+)", label)
        if count:
            stated = int(count.group(1))
        if not active:
            continue
        if re.match(
            r"^(?:итого|всего|к оплате|сумма к оплате|скидка|в том числе|ндс|страница|промежуточный итог)\b",
            label,
        ):
            active = False
            continue
        cell = split_cells(group, layout)
        present = {name for name, values in cell.items() if values}
        if (
            present == {"name"}
            and rows
            and rows[-1].page_no == group[0].page_no
            and group[0].y - last_y <= 2.4 * median(w.height for w in group)
        ) and not any(re.fullmatch(r"[0-9.,]+", w.text) for w in group):
            previous = rows.pop()
            rows.append(
                Row(
                    previous.page_no,
                    {**previous.cells, "name": previous.cells["name"] + group},
                )
            )
            last_y = group[0].y
            continue
        if not (present & {"qty", "price", "line_total"}):
            fragments.append(group)
            continue
        if "sku" not in present:
            issues.append("Не установлена граница товарной строки")
        rows.append(Row(group[0].page_no, cell))
        last_y = group[0].y
        if len(rows) > 1000:
            raise limit("Больше 1 000 товарных строк")
    if not found:
        issues.append("Не найдены названия обязательных колонок")
    if not rows:
        issues.append("Нет распознанных позиций")
    if fragments:
        issues.append("Есть неразобранные фрагменты таблицы")
    if stated is not None and stated != len(rows):
        issues.append("Количество строк отличается от напечатанного")
    return TableResult(tuple(rows), tuple(issues), tuple(fragments), layout)
