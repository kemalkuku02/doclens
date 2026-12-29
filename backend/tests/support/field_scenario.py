"""Replay a recorded recognition error only at the extractor-to-worker boundary."""

from doclens.jobs import handlers
from tests.integration.test_pipeline import linked
from tests.support.case_loader import load_cases

PRICE = "invoice.lines.0.price"


def value(view, path=PRICE):
    return next(f for f in view["fields"] if f["path"] == path)


def scenario(client, monkeypatch, identifier):
    case = next(c for c in load_cases() if c.id == identifier)
    path, view = recorded(client, monkeypatch, case.input)
    return case, path, view


def recorded(client, monkeypatch, source):
    line = source["invoice"]["lines"][0]
    parse = handlers.parse_file

    def replay(*args, **kwargs):
        data = parse(*args, **kwargs)
        assert data["invoice"]["lines"][0]["line_total"] == line["line_total"]
        for path in source["evidence"]["uncertain"]:
            assert path == PRICE
            f = value(data, path)
            data["invoice"]["lines"][0]["price"] = line["price"]
            f.update(
                engine="recorded",
                raw_text=line["price"].replace(".", ","),
                normalized_value=line["price"],
                status="uncertain",
                confidence=0.66,
                reasons=["LOW_CONFIDENCE"],
            )
        return data

    with monkeypatch.context() as patch:
        patch.setattr(handlers, "parse_file", replay)
        path, view = linked(
            client,
            "invoice-a.pdf"
            if source["invoice"]["total"] == source["order"]["total"]
            else "invoice-c.pdf",
        )
    return path, view


def execute_field(client, path, view, step, **kwargs):
    f = value(view, step["path"])
    action = step["op"].removesuffix("_field")
    body = {k: v for k, v in step.items() if k not in ("path", "op")}
    return client.post(
        f"{path}/fields/{f['id']}/{action}",
        version=view["revision"],
        json=body,
        **kwargs,
    )
