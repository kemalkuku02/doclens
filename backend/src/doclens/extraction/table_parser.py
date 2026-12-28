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
    page_layouts: tuple[tuple[int, tuple[Column, ...]], ...] = ()
    fragment_reasons: tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        return bool(self.rows) and not self.fragments and not self.diagnostics


def heading_key(word: Word) -> str:
    label = key(word.text)
    if word.engine == "ocr" and label in {"еd", "eд", "ed"}:
        # Only considered in a distinct six-column header, never inside a cell.
        return "ед"
    return label


def header(group: Cell) -> tuple[Column, ...]:
    found: dict[str, Word] = {}
    for w in group:
        for name, labels in COLUMNS.items():
            if heading_key(w) in labels:
                if name in found:
                    return ()
                found[name] = w
    if len(found) != len(COLUMNS):
        return ()
    ordered = sorted(found.items(), key=lambda item: item[1].x)
    if any(
        a.layout[2] > b.layout[0] + 0.005
        for (_, a), (_, b) in itertools.pairwise(ordered)
    ):
        return ()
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


LABELS = set().union(*COLUMNS.values())
HEADER_EXTRA = {
    "номенклатурный",
    "товара",
    "товаров",
    "измерения",
    "изм",
    "во",
    "за",
    "с",
    "ндс",
    "пп",
    "руб",
    "рублей",
    "единицы",
    "наименова",
    "ние",
    "ндсвключен",
}
COUNT = re.compile(r"\bвсего\s+(?:наименований|позиций|строк)\b")
FOOTER = re.compile(r"^(?:страница|стр\.?|лист)\s*\d+")
SUBTOTAL = re.compile(
    r"^(?:итого (?:по |на )?(?:странице|листу|листе)|промежуточный итог|подытог|перенос на |продолжение на )"
)
TOTAL = re.compile(
    r"^(?:итого|всего к оплате|к оплате|сумма к оплате|всего|сумма прописью)\b"
)
TERMS = re.compile(
    r"^(?:в том числе|ндс|без ндс|в т\.ч|скидка|подпись|руководитель|бухгалтер|директор|получил|отпустил|ответственный|м\.п\.)\b"
)


def heading_parts(group: Cell) -> int:
    return len({heading_key(w) for w in group} & LABELS)


def read_header(groups: list[Cell], i: int) -> tuple[tuple[Column, ...], int]:
    group = groups[i]
    first = heading_parts(group)
    direct = header(group) if first >= len(COLUMNS) else ()
    if first < 2 or i + 1 >= len(groups):
        return direct, 1
    below = groups[i + 1]
    if below[0].y - group[0].y > 2.15 * median(w.height for w in group + below) or any(
        heading_key(w) not in LABELS | HEADER_EXTRA | {""} for w in below
    ):
        return direct, 1
    if direct:
        return direct, 2 if all(key(w.text) in HEADER_EXTRA for w in below) else 1
    combined = header(group + below)
    if combined:
        return combined, 2
    return direct, 1


def crosses_columns(cell: dict[str, Cell], columns: tuple[Column, ...]) -> bool:
    for col in columns:
        if col.name not in {"price", "qty", "line_total", "unit"}:
            continue
        for w in cell[col.name]:
            excess = max(w.layout[2] - col.right, col.left - w.layout[0])
            if excess > max(0.009, 0.23 * (w.layout[2] - w.layout[0])):
                return True
    return False


def looks_like_line(group: Cell, layout: tuple[Column, ...]) -> bool:
    cells = split_cells(group, layout)
    return bool(cells.get("sku") and cells.get("unit")) and all(
        any(re.search(r"\d", w.text) for w in cells[k])
        for k in ("qty", "price", "line_total")
    )


def possible_item(group: Cell, layout: tuple[Column, ...]) -> bool:
    label = as_text(group).casefold().replace("ё", "е")
    if re.match(
        r"^(?:счет|заказ|основание|поставщик|покупатель|банк|инн|договор)\b", label
    ) or re.search(r"\b(?:страница|стр\.?|лист)\s*\d+\s*(?:из|/)\s*\d+$", label):
        return False
    if layout:
        cells = split_cells(group, layout)
        if (cells.get("sku") or cells.get("name")) and any(
            re.search(r"\d", w.text)
            for key in ("price", "line_total")
            for w in cells[key]
        ):
            return True
    # A single amount in a caption is insufficient. Preserve rows with two numeric clusters.
    return (
        len(group) >= 3
        and sum(bool(re.fullmatch(r"\d[\d\s.,]*", w.text)) for w in group) >= 2
    )


def continuation(previous: Row, group: Cell, last_y: float, adjacent: bool) -> bool:
    original = previous.cells["name"]
    text = as_text(group)
    if not original or re.search(r"№|#|(?:^|\s)[+-]?\d", text):
        return False
    if group[0].page_no == original[-1].page_no:
        return 0 < group[0].y - last_y <= 2.4 * median(w.height for w in group)
    return (
        adjacent
        and group[0].page_no == original[-1].page_no + 1
        and group[0].y <= 0.22
        and last_y >= 0.70
        and abs(original[0].layout[0] - group[0].layout[0]) < 0.034
        and (text[0].islower() or original[-1].text.endswith(("-", "–")))
    )


class _Table:
    def __init__(self, layout: tuple[Column, ...]):
        self.layout = layout
        self.layouts: list[tuple[int, tuple[Column, ...]]] = []
        self.rows: list[Row] = []
        self.fragments: list[Cell] = []
        self.reasons: list[str] = []
        self.issues: list[str] = []
        self.stated: list[tuple[int, Cell]] = []
        self.last_y = 0.0
        self.open = bool(layout)
        self.ended = False
        self.can_extend = False

    def orphan(self, group: Cell, reason: str) -> None:
        self.fragments.append(group)
        self.reasons.append(reason)
        self.issues.append(f"Страница {group[0].page_no} · {reason}")
        self.can_extend = False
        if len(self.fragments) > 1000:
            raise limit("Больше 1 000 неразобранных фрагментов")

    def item(self, group: Cell, first: bool) -> None:
        cell = split_cells(group, self.layout)
        present = {name for name, values in cell.items() if values}
        if (
            present == {"name"}
            and self.can_extend
            and self.rows
            and continuation(self.rows[-1], group, self.last_y, first)
        ):
            prev = self.rows[-1]
            self.rows[-1] = Row(
                prev.page_no, {**prev.cells, "name": prev.cells["name"] + group}
            )
            self.last_y = group[0].y
            return
        if not (present & {"qty", "price", "line_total"}) or len(present) < 2:
            self.orphan(group, "Нельзя определить границу позиции")
            return
        if crosses_columns(cell, self.layout):
            self.orphan(group, "Значение пересекает границу столбцов")
            return
        if "sku" not in present:
            self.issues.append(
                f"Страница {group[0].page_no} · не установлена граница товарной строки"
            )
        self.rows.append(Row(group[0].page_no, cell))
        self.last_y = group[0].y
        self.can_extend = True
        if len(self.rows) > 1000:
            raise limit("Больше 1 000 товарных строк")

    def page(self, words: Sequence[Word]) -> None:
        groups = bands(words)
        if not groups:
            self.can_extend = False
            return
        page = groups[0][0].page_no
        first = True
        i = 0
        inherited = self.open
        while i < len(groups):
            group = groups[i]
            label = as_text(group).casefold().replace("ё", "е")
            columns, step = read_header(groups, i)
            i += step
            if columns:
                if self.ended:
                    self.orphan(group, "Новая таблица после общего итога")
                self.layout = columns
                self.layouts.append((page, columns))
                self.open = True
                inherited = False
                continue
            if self.open and looks_like_line(group, self.layout):
                self.item(group, first)
                first = False
                continue
            if re.match(r"^(?:доставка|транспортные расходы|доплата|наценка)\b", label):
                self.orphan(group, "Отдельная услуга требует проверки условий")
                continue
            if COUNT.search(label):
                count = re.search(
                    COUNT.pattern + r"\s*[:\-]?\s*([0-9]{1,4})(?!\w|[.,]\d)", label
                )
                if count and not any(w.conflicts for w in group):
                    self.stated.append((int(count.group(1)), group))
                else:
                    self.orphan(group, "Проверьте напечатанное количество позиций")
                self.open = self.can_extend = False
                continue
            if FOOTER.match(label) or SUBTOTAL.match(label):
                continue
            if TOTAL.match(label) and (self.layout or heading_parts(group) < 2):
                self.ended = True
                self.open = self.can_extend = False
                continue
            if TERMS.match(label):
                continue
            if heading_parts(group) >= 3:
                self.orphan(group, "Не удалось восстановить заголовки столбцов")
                self.open = False
                continue
            if not self.open:
                if possible_item(group, self.layout):
                    self.orphan(group, "Возможная позиция вне таблицы")
                continue
            if inherited:
                self.layouts.append((page, self.layout))
                inherited = False
            self.item(group, first)
            first = False

    def result(self) -> TableResult:
        if not self.layout:
            self.issues.append("Не найдены названия обязательных колонок")
        if not self.rows:
            self.issues.append("Нет распознанных позиций")
        for count, group in self.stated:
            if count != len(self.rows):
                self.orphan(group, "Количество строк отличается от напечатанного")
        return TableResult(
            tuple(self.rows),
            tuple(dict.fromkeys(self.issues)),
            tuple(self.fragments),
            self.layout,
            tuple(self.layouts),
            tuple(self.reasons),
        )


def join_page_rows(
    pages: Sequence[Sequence[Word]], layout: tuple[Column, ...] = ()
) -> TableResult:
    """Join in document order, keep individual row identities and original word polygons."""
    table = _Table(layout)
    previous = 0
    for words in pages:
        if words:
            number = words[0].page_no
            if number <= previous or any(w.page_no != number for w in words):
                raise ValueError("Нарушен порядок страниц")
            previous = number
        table.page(words)
    return table.result()


def build_rows(words: Sequence[Word], layout: tuple[Column, ...] = ()) -> TableResult:
    by_page: dict[int, list[Word]] = {}
    for word in words:
        by_page.setdefault(word.page_no, []).append(word)
    return join_page_rows([by_page[n] for n in sorted(by_page)], layout)
