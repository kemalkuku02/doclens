"""Explicit, digest-bound price fault for a single synthetic demonstration input."""

import re

from doclens.application.commands import Data


def replay_price(data: Data, profile: str, specification: str) -> None:
    if not specification:
        return
    if profile not in ("demo", "test") or not re.fullmatch(
        r"[a-f0-9]{64}:[0-9]{1,10}\.[0-9]{2}", specification
    ):
        raise ValueError("Invalid teaching replay configuration")
    source, candidate = specification.split(":")
    if data["source_hash"] != source:
        return
    field = next(f for f in data["fields"] if f["path"] == "invoice.lines.0.price")
    data["invoice"]["lines"][0]["price"] = candidate
    field.update(
        normalized_value=candidate,
        raw_text=candidate.replace(".", ","),
        engine="recorded",
        status="uncertain",
        confidence=None,
        reasons=["SIMULATED_READING"],
    )
    data["diagnostics"].append("Симуляция ошибки OCR")
    data["extractor_version"] += "+simulation"
