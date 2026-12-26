import hashlib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from doclens.extraction.evidence import attach_evidence
from doclens.extraction.field_parser import RawField, extract_fields
from doclens.extraction.ingest import inspect_document
from doclens.extraction.page_geometry import render_page
from doclens.extraction.table_parser import build_rows
from doclens.extraction.text_layer import Word, extract_words


@dataclass(frozen=True)
class ExtractionConfig:
    version_id: str
    dpi: int = 200
    enable_ocr: bool = False
    preview_dir: Path | None = None


@dataclass(frozen=True)
class PageRecord:
    page_no: int
    width: int
    height: int
    engine: str
    transforms: dict[str, Any]


@dataclass(frozen=True)
class Extraction:
    source_hash: str
    extractor_version: str
    pages: tuple[PageRecord, ...]
    fields: tuple[RawField, ...]
    invoice: dict[str, Any]
    uncertain: tuple[str, ...]
    diagnostics: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def extract_document(source: Path, config: ExtractionConfig) -> Extraction:
    info = inspect_document(source)
    with source.open("rb") as file:
        sha = hashlib.file_digest(file, "sha256").hexdigest()
    collected: list[Word] = []
    pages = []
    diagnostics = []
    for page_no in range(1, info.pages + 1):
        frame = render_page(source, page_no, config.dpi)
        try:
            if config.preview_dir:
                frame.image.save(
                    config.preview_dir / f"page-{page_no}.png",
                    format="PNG",
                    compress_level=2,
                )
            words = extract_words(frame)
            if not words:
                diagnostics.append(
                    f"Страница {page_no}: требуется распознавание изображения"
                )
            collected.extend(words)
            pages.append(
                PageRecord(
                    page_no,
                    frame.width,
                    frame.height,
                    "text" if words else "unread",
                    {
                        "dpi": frame.dpi,
                        "rotation": frame.rotation,
                        "exif": frame.exif,
                        "cropbox": frame.cropbox,
                    },
                )
            )
        finally:
            frame.image.close()
    table = build_rows(collected)
    diagnostics.extend(table.diagnostics)
    fields = extract_fields(collected, table, config.version_id)
    attach_evidence(fields, {p.page_no for p in pages})
    result = {**fields.invoice, "complete": not diagnostics and table.complete}
    return Extraction(
        sha,
        "text-1",
        tuple(pages),
        fields.values,
        result,
        tuple(f.path for f in fields.values if f.status == "uncertain"),
        tuple(diagnostics),
    )
