"""Decoder-based limits. Invoke only in the isolated parser for untrusted input."""

import re
from dataclasses import dataclass
from math import ceil
from pathlib import Path, PurePosixPath
from typing import Any
from zipfile import ZipFile

from doclens.application.errors import Problem

MAX_FILE = 20 * 1024**2
MAX_PIXELS = 25_000_000
MAX_PAGES = 20
MAX_UNPACKED = 100 * 1024**2
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@dataclass(frozen=True)
class DocumentInfo:
    media_type: str
    pages: int


def invalid() -> Problem:
    return Problem(
        415, "INVALID_FILE", "Файл повреждён, защищён или имеет неподдерживаемый формат"
    )


def limit(message: str) -> Problem:
    return Problem(413, "LIMIT_EXCEEDED", message)


def page_size(width: int, height: int) -> None:
    if min(width, height) <= 0:
        raise invalid()
    if width * height > MAX_PIXELS:
        raise limit("Страница превышает 25 мегапикселей")


def _dangerous(value: Any) -> bool:
    from pdfminer.pdftypes import PDFStream
    from pdfminer.psparser import PSLiteral

    if isinstance(value, PDFStream):
        return _dangerous(value.attrs)
    if isinstance(value, dict):
        forbidden = {
            "OpenAction",
            "AA",
            "JS",
            "JavaScript",
            "EmbeddedFiles",
            "RichMediaContent",
            "XFA",
        }
        return bool(forbidden.intersection(value)) or any(
            _dangerous(v) for v in value.values()
        )
    if isinstance(value, (tuple, list)):
        return any(_dangerous(v) for v in value)
    if isinstance(value, PSLiteral):
        return value.name in {
            "Launch",
            "JavaScript",
            "EmbeddedFile",
            "RichMedia",
            "SubmitForm",
            "GoToR",
        }
    return False


def _pdf(path: Path) -> DocumentInfo:
    import pypdfium2 as pdfium
    from pdfminer.pdfdocument import PDFDocument
    from pdfminer.pdfparser import PDFParser

    with pdfium.PdfDocument(path) as pdf:
        count = len(pdf)
        if count > MAX_PAGES:
            raise limit("В PDF больше 20 страниц")
        if not count or pdf.count_attachments():
            raise invalid()
        for i in range(count):
            w, h = pdf.get_page_size(i)
            page_size(ceil(w * 200 / 72), ceil(h * 200 / 72))
            page = pdf[i]
            page.close()
    with path.open("rb") as stream:
        parsed = PDFDocument(PDFParser(stream))
        if parsed.encryption:
            raise invalid()
        for xref in parsed.xrefs:
            for oid in xref.get_objids():
                if _dangerous(parsed.getobj(oid)):
                    raise Problem(
                        415,
                        "ACTIVE_CONTENT",
                        "В PDF есть вложение или активное действие",
                    )
    return DocumentInfo("application/pdf", count)


def _image(path: Path) -> DocumentInfo:
    from PIL import Image

    with Image.open(path, formats=["PNG", "JPEG"]) as image:
        page_size(*image.size)
        if getattr(image, "n_frames", 1) != 1:
            raise invalid()
        mime = Image.MIME[image.format or ""]
        image.verify()
    with Image.open(path, formats=["PNG", "JPEG"]) as decoded:
        decoded.load()
    return DocumentInfo(mime, 1)


def _inspect_xml(name: str, content: bytes) -> None:
    from defusedxml.ElementTree import fromstring

    root = fromstring(content, forbid_dtd=True)
    for node in root.iter():
        kind = node.tag.split("}")[-1]
        if kind == "Relationship" and (
            node.get("TargetMode", "").lower() == "external"
            or re.match(r"^(?:[a-zA-Z]+:|//)", node.get("Target", ""))
        ):
            raise Problem(415, "EXTERNAL_REFERENCE", "Внешние связи Excel запрещены")
        if kind in {
            "externalReferences",
            "oleObjects",
            "controls",
            "ddeLink",
            "definedName",
        }:
            raise invalid()
        if kind == "c" and any(child.tag.split("}")[-1] == "f" for child in node):
            cell = node.get("r", "")
            raise Problem(
                422,
                "FORMULA",
                "Замените формулу на текстовое значение",
                cell=cell if re.fullmatch(r"[A-Z]{1,3}[0-9]{1,7}", cell) else "?",
            )
        if kind == "f" or "macroenabled" in node.get("ContentType", "").lower():
            raise invalid()


def _xlsx(path: Path) -> DocumentInfo:
    with ZipFile(path) as z:
        entries = z.infolist()
        if len(entries) > 2000 or sum(e.file_size for e in entries) > MAX_UNPACKED:
            raise limit("Превышен лимит распаковки XLSX")
        names = set()
        actual = 0
        for entry in entries:
            name = entry.filename.lower()
            if (
                name in names
                or "\\" in name
                or name.startswith("/")
                or ".." in PurePosixPath(name).parts
                or ":" in name
                or entry.flag_bits & 1
                or (entry.external_attr >> 16) & 0o170000 == 0o120000
            ):
                raise invalid()
            names.add(name)
            if entry.is_dir():
                continue
            if not name.endswith((".xml", ".rels")) or name.startswith(
                (
                    "xl/externallinks/",
                    "xl/embeddings/",
                    "xl/activex/",
                    "xl/macrosheets/",
                )
            ):
                raise invalid()
            with z.open(entry) as src:
                content = src.read(MAX_UNPACKED - actual + 1)
            actual += len(content)
            if actual > MAX_UNPACKED or len(content) != entry.file_size:
                raise limit("Превышен размер данных XLSX")
            _inspect_xml(name, content)
        if not {"[content_types].xml", "xl/workbook.xml", "_rels/.rels"} <= names:
            raise invalid()
    return DocumentInfo(XLSX, 0)


def inspect_document(source: Path, kind: str = "invoices") -> DocumentInfo:
    if source.stat().st_size > MAX_FILE:
        raise limit("Файл превышает 20 МиБ")
    with source.open("rb") as stream:
        header = stream.read(8)
    try:
        if kind in ("orders", "receipts") and header.startswith(b"PK\x03\x04"):
            return _xlsx(source)
        if kind == "invoices":
            if header.startswith(b"%PDF-"):
                return _pdf(source)
            if header.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")):
                return _image(source)
    except Problem:
        raise
    except (MemoryError, TimeoutError):
        raise limit("Исчерпан ресурс разбора") from None
    except Exception:  # noqa: BLE001 - decoder exceptions can expose document content
        raise invalid() from None
    raise invalid()
