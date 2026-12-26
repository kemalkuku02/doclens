"""Value types, independent of IO, time, persistence and extraction engines."""

from dataclasses import dataclass
from enum import StrEnum


class Mode(StrEnum):
    TWO_WAY = "two_way"
    THREE_WAY = "three_way"


class VatMode(StrEnum):
    INCLUDED = "included"
    EXEMPT = "exempt"
    UNKNOWN = "unknown"


class VatMethod(StrEnum):
    DOCUMENT = "document"
    LINE = "line"
    UNKNOWN = "unknown"


class CheckStatus(StrEnum):
    NOT_RUN = "not_run"
    BLOCKED = "blocked"
    DIFFERENCES = "differences"
    MATCHED = "matched"


class DecisionStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    DISPUTED = "disputed"


class Verification(StrEnum):
    UNREVIEWED = "unreviewed"
    CONFIRMED = "confirmed"
    CORRECTED = "corrected"


@dataclass(frozen=True, slots=True)
class Policy:
    version: str = "1.0"
    normalization_version: str = "nfc-1"
    vat_method: VatMethod = VatMethod.DOCUMENT
