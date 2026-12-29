import ast
import json
import tomllib
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from doclens import __version__
from doclens.application.errors import Problem
from doclens.extraction.ingest import inspect_document

ROOT = Path(__file__).resolve().parents[3]


def test_release_versions_agree():
    versions = {
        json.loads((ROOT / path).read_text(encoding="utf-8"))["version"]
        for path in ("frontend/package.json", "frontend/package-lock.json")
    }
    versions.add(
        tomllib.loads((ROOT / "backend/pyproject.toml").read_text(encoding="utf-8"))[
            "project"
        ]["version"]
    )
    versions.add(
        json.loads((ROOT / "docs/api/openapi.json").read_text(encoding="utf-8"))[
            "info"
        ]["version"]
    )
    assert versions == {__version__}
    assert int(__version__.split(".")[0]) >= 1


def test_reject_other_raster_formats_before_decode(tmp_path):
    source = tmp_path / "renamed.png"
    Image.new("RGB", (8, 8)).save(source, format="TIFF")
    with patch.object(Image, "open") as decoder, pytest.raises(Problem):
        inspect_document(source)
    decoder.assert_not_called()


def test_extraction_does_not_depend_on_image_math():
    for path in (ROOT / "backend/src/doclens").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [n.name for n in node.names] + [
                    getattr(node, "module", "") or ""
                ]
                assert all("ImageMath" not in name.split(".") for name in names), path
            if isinstance(node, ast.Attribute):
                assert node.attr != "ImageMath", path
