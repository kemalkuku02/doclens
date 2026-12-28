"""Dataset membership only. There is no model fit or inference in this module."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256

SEED = 26122026
PARTS = ("development", "validation", "holdout")


@dataclass(frozen=True, slots=True)
class Group:
    document_id: str
    supplier_group: str
    layout: str
    original_id: str
    medium: str
    simulated: bool
    source_hash: str
    similarity_id: str | None = None


def split_groups(groups: Sequence[Group], seed: int = SEED) -> dict[str, str]:
    """Keep transitive vendor, layout, lineage and duplicate components intact."""
    parent: dict[str, str] = {}
    first: dict[tuple[str, str], str] = {}

    def root(k: str) -> str:
        while k != parent[k]:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for item in sorted(groups, key=lambda g: g.document_id):
        doc = item.document_id
        if not doc or doc in parent:
            raise ValueError("Empty or repeated document_id")
        parent[doc] = doc
        for key in (
            "supplier_group",
            "layout",
            "original_id",
            "source_hash",
            "similarity_id",
        ):
            value = getattr(item, key)
            if not value:
                if key == "similarity_id":
                    continue
                raise ValueError(f"Missing {key}")
            previous = first.setdefault((key, value), doc)
            a, b = root(previous), root(doc)
            parent[max(a, b)] = min(a, b)

    components: dict[str, list[str]] = defaultdict(list)
    for doc in parent:
        components[root(doc)].append(doc)

    def shuffle_key(k: str) -> bytes:
        return sha256(f"{seed}/{k}".encode()).digest()

    ordered = sorted(components, key=lambda k: (-len(components[k]), shuffle_key(k)))
    remaining = [len(groups) * p for p in (60, 20, 20)]
    result = {}
    used = set()
    for i, k in enumerate(ordered):
        allowed = [n for n in range(3) if n not in used]
        if len(allowed) < len(ordered) - i:
            allowed = list(range(3))
        part = max(allowed, key=lambda n: remaining[n])
        remaining[part] -= len(components[k]) * 100
        used.add(part)
        for doc in components[k]:
            result[doc] = PARTS[part]
    return result
