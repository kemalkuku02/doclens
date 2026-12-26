"""Only lexical parsing and exact calculations. Quantize only at tax boundaries."""

import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal, localcontext

from doclens.domain.types import VatMode

KOPECK = Decimal("0.01")
MAX_AMOUNT = Decimal("999999999999999999.99")
MAX_QTY = 1_000_000_000
_DOCUMENT = re.compile(
    r"(?:[0-9]{1,18}|[0-9]{1,3}(?: [0-9]{3}){1,5})(?:[.,][0-9]{1,2})?"
)
_JSON = re.compile(r"(?:0|[1-9][0-9]{0,17})\.[0-9]{2}")


def checked(value: Decimal) -> Decimal:
    if not isinstance(value, Decimal):
        raise TypeError("Требуется десятичное значение")
    if not value.is_finite() or value.copy_abs() > MAX_AMOUNT:
        raise ValueError("Сумма вне диапазона")
    with localcontext() as context:
        context.prec = 50
        result = value.quantize(KOPECK)
        if result != value:
            raise ValueError("Доли копейки недопустимы")
    return result if result else Decimal("0.00")


def parse_money(raw: str, *, allow_zero: bool = False) -> Decimal:
    if not isinstance(raw, str):
        raise TypeError("Деньги передаются строкой")
    number = raw.strip().replace("\u00a0", " ").replace("\u202f", " ")
    if not _DOCUMENT.fullmatch(number):
        raise ValueError("Ожидается сумма с точностью до копейки")
    result = checked(Decimal(number.replace(" ", "").replace(",", ".")))
    if not allow_zero and not result:
        raise ValueError("Сумма должна быть положительной")
    return result


def json_money(raw: str, *, allow_zero: bool = False) -> Decimal:
    if not isinstance(raw, str) or not _JSON.fullmatch(raw):
        raise ValueError("Используйте формат 1234.56")
    return parse_money(raw, allow_zero=allow_zero)


def format_money(value: Decimal) -> str:
    return format(checked(value), "f")


def quantity(value: int) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= MAX_QTY
    ):
        raise ValueError("Количество должно быть целым от 1 до 1 000 000 000")
    return value


def line_amount(price: Decimal, qty: int) -> Decimal:
    price = checked(price)
    if price <= 0:
        raise ValueError("Цена должна быть положительной")
    with localcontext() as context:
        context.prec = 50
        return checked(price * quantity(qty))


def parse_rate(raw: str) -> Decimal:
    rate = json_money(raw, allow_zero=True)
    if rate > Decimal("999.99"):
        raise ValueError("Ставка вне диапазона")
    return rate


def included_vat(gross: Decimal, rate: Decimal) -> Decimal:
    gross, rate = checked(gross), checked(rate)
    if gross < 0 or not 0 <= rate <= Decimal("999.99"):
        raise ValueError("Некорректная сумма или ставка")
    with localcontext() as context:
        context.prec = 50
        return (gross * rate / (100 + rate)).quantize(KOPECK, rounding=ROUND_HALF_UP)


def normalize_sku(raw: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Пустой или нестроковый артикул")
    return unicodedata.normalize("NFC", raw.strip())


def normalize_unit(raw: str) -> str:
    unit = raw.strip().casefold()
    return "шт" if unit in {"шт", "шт.", "штука", "штуки", "штук"} else unit


def parse_vat_mode(value: bool | None) -> VatMode:
    if value is True:
        return VatMode.INCLUDED
    if value is False:
        return VatMode.EXEMPT
    return VatMode.UNKNOWN
