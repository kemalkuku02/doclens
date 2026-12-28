"""Explicit, version-bound row associations. A link never acknowledges a price difference."""

from uuid import UUID

from doclens.application.checks import calculate
from doclens.application.commands import Command, Data, change_invoice
from doclens.application.errors import Problem, missing
from doclens.application.fields import reason_required
from doclens.domain.money import normalize_unit
from doclens.storage.db import Database, UnitOfWork


def confirm_source(payload: Data) -> str:
    if payload.get("confirmed") is not True:
        raise Problem(422, "CONFIRM_SOURCE", "Подтвердите проверку по оригиналу")
    return reason_required(payload.get("reason"))


def link_line(
    db: Database, command: Command, invoice_id: UUID, line_id: UUID, payload: Data
) -> Data:
    def apply(u: UnitOfWork, view: Data) -> Data:
        order = view["order"]
        if (
            not order
            or str(payload["order_version_id"]) != order["version_id"]
            or "link_line" not in view["allowed_actions"]
        ):
            raise Problem(409, "STALE_ORDER", "Выберите актуальную версию заказа")
        reason = confirm_source(payload)
        key = str(line_id)
        invoice = view["invoice"]
        source = next(
            (line for line in invoice["lines"] if line["line_id"] == key), None
        )
        if not source:
            raise missing()
        links = view["manual_links"]
        previous = links.get(key)
        dest = str(payload["order_line_id"]) if payload["order_line_id"] else None
        if previous == dest:
            raise Problem(422, "UNCHANGED_LINK", "Укажите другое сопоставление")
        if dest is None:
            del links[key]
        else:
            target = next(
                (line for line in order["lines"] if line["line_id"] == dest), None
            )
            if not target:
                raise missing()
            if (
                any(
                    invoice.get(k) != order.get(k) or invoice.get(k) is None
                    for k in ("supplier_id", "supplier_inn", "currency", "vat_included")
                )
                or invoice["currency"] != "RUB"
            ):
                raise Problem(
                    422,
                    "INCOMPATIBLE_ORDER",
                    "Сначала проверьте поставщика, валюту и условия налога",
                )
            if (
                normalize_unit(source.get("unit") or "") != "шт"
                or normalize_unit(target["unit"]) != "шт"
            ):
                raise Problem(
                    422, "UNIT_MISMATCH", "Можно связать только строки в штуках"
                )
            if source.get("vat_rate") != target.get("vat_rate"):
                raise Problem(422, "VAT_MISMATCH", "Уточните ставки НДС")
            if (
                not source.get("sku")
                or not source.get("name")
                or any(
                    f["verification"] == "unreviewed"
                    and f["status"] != "parsed"
                    and (
                        f["line_id"] == key
                        and f["field_type"] in {"sku", "unit", "name", "vat_rate"}
                        or f["field_type"]
                        in {"supplier_inn", "supplier_name", "currency", "vat_included"}
                    )
                    for f in view["fields"]
                )
            ):
                raise Problem(422, "UNVERIFIED_FIELD", "Сначала проверьте чтение полей")
            if dest in links.values() or any(
                p["order_line_id"] == dest and p["line_id"] != key
                for p in view["check"]["pairs"]
            ):
                raise Problem(
                    409, "LINE_IN_USE", "Строка заказа уже связана с другой позицией"
                )
            if not previous and not any(
                f["line_id"] == key and f["code"] in {"SKU_NOT_FOUND", "SKU_AMBIGUOUS"}
                for f in view["check"]["findings"]
            ):
                raise Problem(
                    422,
                    "LINK_NOT_NEEDED",
                    "Сначала исправьте данные позиции по оригиналу",
                )
            links[key] = dest
        before = view["check"]["id"]
        view["revision"] += 1
        result = calculate(u, view)
        command.audit(
            u,
            "link_line",
            invoice_id,
            before=before,
            after=result["check"]["id"],
            reason=reason,
            document_version_id=view["document_version_id"],
            order_version_id=order["version_id"],
            line_id=key,
            previous_order_line_id=previous,
            order_line_id=dest,
        )
        return result

    return change_invoice(
        db, command, invoice_id, "link_line", {"line_id": line_id, **payload}, apply
    )
