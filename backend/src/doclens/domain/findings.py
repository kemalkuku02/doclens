from dataclasses import dataclass
from enum import StrEnum
from uuid import NAMESPACE_URL, uuid5


class Code(StrEnum):
    FIELD_MISSING = "FIELD_MISSING"
    OCR_UNCERTAIN = "OCR_UNCERTAIN"
    LINE_TOTAL_MISMATCH = "LINE_TOTAL_MISMATCH"
    DOCUMENT_TOTAL_MISMATCH = "DOCUMENT_TOTAL_MISMATCH"
    VAT_MISMATCH = "VAT_MISMATCH"
    UNSUPPORTED_TERMS = "UNSUPPORTED_TERMS"
    POSSIBLE_DUPLICATE = "POSSIBLE_DUPLICATE"
    ORDER_NOT_SELECTED = "ORDER_NOT_SELECTED"
    SUPPLIER_MISMATCH = "SUPPLIER_MISMATCH"
    CURRENCY_MISMATCH = "CURRENCY_MISMATCH"
    UNIT_MISMATCH = "UNIT_MISMATCH"
    SKU_NOT_FOUND = "SKU_NOT_FOUND"
    SKU_AMBIGUOUS = "SKU_AMBIGUOUS"
    PRICE_MISMATCH = "PRICE_MISMATCH"
    ORDER_QTY_MISMATCH = "ORDER_QTY_MISMATCH"
    ORDER_LINE_MISSING = "ORDER_LINE_MISSING"
    RECEIPT_MISSING = "RECEIPT_MISSING"
    RECEIPT_QTY_SHORT = "RECEIPT_QTY_SHORT"
    ORDER_QTY_EXCEEDED = "ORDER_QTY_EXCEEDED"
    RETURN_CONFLICT = "RETURN_CONFLICT"
    ALLOCATION_CONFLICT = "ALLOCATION_CONFLICT"
    STALE_ALLOCATION = "STALE_ALLOCATION"

    @property
    def blocking(self) -> bool:
        return self != Code.ORDER_NOT_SELECTED and self not in DIFFERENCES


QUANTITY_BLOCKS = frozenset({Code.RECEIPT_QTY_SHORT, Code.ORDER_QTY_EXCEEDED})
DIFFERENCES = frozenset(
    {
        Code.PRICE_MISMATCH,
        Code.ORDER_QTY_MISMATCH,
        Code.ORDER_LINE_MISSING,
        *QUANTITY_BLOCKS,
    }
)

MESSAGES = {
    Code.FIELD_MISSING: "Не хватает обязательного значения",
    Code.OCR_UNCERTAIN: "Сверьте значение с оригиналом",
    Code.LINE_TOTAL_MISMATCH: "Количество × цена не совпадает с суммой строки",
    Code.DOCUMENT_TOTAL_MISMATCH: "Сумма напечатанных строк не совпадает с итогом",
    Code.VAT_MISMATCH: "Проверьте условия и сумму НДС",
    Code.UNSUPPORTED_TERMS: "Условия требуют ручной проверки",
    Code.POSSIBLE_DUPLICATE: "Возможно, этот счёт уже зарегистрирован",
    Code.ORDER_NOT_SELECTED: "Сверка с заказом не выполнена",
    Code.SUPPLIER_MISMATCH: "Поставщики не совпадают",
    Code.CURRENCY_MISMATCH: "Валюты различаются",
    Code.UNIT_MISMATCH: "Разные единицы измерения",
    Code.SKU_NOT_FOUND: "Артикул не найден в заказе",
    Code.SKU_AMBIGUOUS: "Нельзя однозначно связать позиции",
    Code.PRICE_MISMATCH: "Цена отличается от заказа",
    Code.ORDER_QTY_MISMATCH: "Количество отличается от заказа",
    Code.ORDER_LINE_MISSING: "Позиция заказа отсутствует в счёте",
    Code.RECEIPT_MISSING: "Нет данных о приёмке",
    Code.RECEIPT_QTY_SHORT: "Не хватает принятого количества",
    Code.ORDER_QTY_EXCEEDED: "Превышен остаток заказа",
    Code.RETURN_CONFLICT: "Возврат затрагивает использованную партию",
    Code.ALLOCATION_CONFLICT: "Действующие распределения превышают подтверждённое количество",
    Code.STALE_ALLOCATION: "Остатки изменились. Обновите проверку",
}


@dataclass(frozen=True, slots=True)
class Finding:
    code: Code
    path: str
    line_id: str | None = None
    order_line_id: str | None = None
    expected: str | None = None
    observed: str | None = None
    message: str | None = None
    related: tuple[str, ...] = ()

    @property
    def blocking(self) -> bool:
        return self.code.blocking

    @property
    def explanation(self) -> str:
        return self.message or MESSAGES[self.code]

    @property
    def key(self) -> str:
        return str(
            uuid5(
                NAMESPACE_URL,
                f"doclens/{self.code}/{self.path}/{self.line_id}/{self.order_line_id}",
            )
        )

    @property
    def sort_key(self) -> tuple[str, int, str, str]:
        parts = self.path.split(".")
        index = (
            int(parts[2])
            if len(parts) >= 3 and parts[1] == "lines" and parts[2].isdecimal()
            else -1
        )
        return parts[0], index, parts[-1], self.code
