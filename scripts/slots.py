"""Profile-specific volume names. Switching a demo leaves its previous data intact."""

import json
import re
from pathlib import Path


def volumes(project, slot):
    if not re.fullmatch(r"doclens_(local|demo|test_[a-f0-9]{12})", project):
        raise ValueError("Invalid project")
    if slot != "original":
        if project != "doclens_demo" or not re.fullmatch(r"[a-f0-9]{12}", slot):
            raise ValueError("Only a demo may select alternate storage")
        project += "_" + slot
    return project + "_database", project + "_documents"


def active(root: Path):
    marker = root / "var/demo/active"
    slot = marker.read_text(encoding="utf-8").strip() if marker.exists() else "original"
    volumes("doclens_demo", slot)
    if slot == "original":
        return slot, {}
    state = json.loads((marker.parent / (slot + ".json")).read_text(encoding="utf-8"))
    return slot, state
