"""Offline CPU inference, never given a file name or a URL."""

import re
from dataclasses import dataclass
from functools import lru_cache
from importlib.metadata import version as package_version
from math import isfinite
from pathlib import Path
from typing import Any

from PIL import Image

from doclens.extraction.align import align
from doclens.extraction.models import DETECTORS, RECOGNIZER, checked_models
from doclens.extraction.page_geometry import PageFrame, Polygon, Transform, bounds
from doclens.extraction.text_layer import Word


class ModelUnavailable(RuntimeError):
    def __init__(self) -> None:
        super().__init__("MODEL_UNAVAILABLE")


@dataclass(frozen=True)
class Region:
    text: str
    confidence: float
    polygon: Polygon
    parts: tuple["Region", ...] = ()


@lru_cache(maxsize=2)
def _load(det: Path, rec: Path, version: str) -> Any:
    import cv2
    import onnxruntime
    from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR

    onnxruntime.disable_telemetry_events()
    cv2.setNumThreads(1)
    cfg: dict[str, Any] = {
        "Global.use_cls": False,
        "Global.log_level": "error",
        "Global.text_score": 0.1,
        "Global.model_root_dir": str(det.parent),
        "Det.model_path": str(det),
        "Rec.model_path": str(rec),
        "Rec.lang_type": LangRec.CYRILLIC,
        "Rec.model_type": ModelType.MOBILE,
        "Rec.ocr_version": OCRVersion.PPOCRV5,
        "EngineConfig.onnxruntime.intra_op_num_threads": 2,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
    }
    if version == "v5":
        cfg.update(
            {"Det.ocr_version": OCRVersion.PPOCRV5, "Det.model_type": ModelType.MOBILE}
        )
    return RapidOCR(params=cfg)


def _polygon(raw: Any, image: Image.Image) -> Polygon:
    def scale(value: float, limit: int) -> float:
        if not isfinite(value):
            raise ValueError("Invalid OCR coordinate")
        return min(1.0, max(0.0, value / limit))

    return tuple(
        (scale(float(x), image.width), scale(float(y), image.height)) for x, y in raw
    )


def _word_regions(
    text: str, parent: Polygon, raw: Any, image: Image.Image
) -> tuple[Region, ...]:
    """Accept only a complete sequence of matching, ordered detections inside this line."""
    tokens = text.split()
    if not isinstance(raw, (tuple, list)) or not 1 < len(tokens) == len(raw):
        return ()
    left, top, right, bottom = bounds(parent)
    margin = (bottom - top) * 0.25
    previous = left - margin
    parts: list[Region] = []
    try:
        for expected, (token, score, points) in zip(tokens, raw, strict=True):
            if token != expected:
                return ()
            polygon = _polygon(points, image)
            x, y, a, b = bounds(polygon)
            if (
                len(polygon) != 4
                or not (previous <= x < a <= right + margin)
                or not (top - margin <= y < b <= bottom + margin)
                or b - y < (bottom - top) * 0.45
            ):
                return ()
            parts.append(Region(token, float(score), polygon))
            previous = a
    except (ValueError, TypeError, OverflowError):
        return ()
    return tuple(parts)


def regions(image: Image.Image, detector: str = "v6") -> tuple[Region, ...]:
    models = checked_models(detector)
    if models is None:
        raise ModelUnavailable()
    try:
        engine = _load(*models, detector)
    except ImportError as exc:
        raise ModelUnavailable() from exc
    with image.convert("RGB") as rgb:
        try:
            result = engine(rgb, return_word_box=True)
        except (IndexError, ValueError, ZeroDivisionError, TypeError):
            # Some recognizer lines lack alignments. Retry once with the
            # original line coordinates, within the same page deadline.
            result = engine(rgb, return_word_box=False)
    if not result.txts:
        return ()
    raw_parts = getattr(result, "word_results", None)
    if not isinstance(raw_parts, (list, tuple)) or len(raw_parts) != len(result.txts):
        raw_parts = ()
    output = []
    for i, (text, score, points) in enumerate(
        zip(result.txts, result.scores, result.boxes, strict=True)
    ):
        polygon = _polygon(points, image)
        parts = _word_regions(text, polygon, raw_parts[i], image) if raw_parts else ()
        output.append(Region(text, float(score), polygon, parts))
    return tuple(output)


@dataclass(frozen=True)
class OCRConfig:
    detector: str = "v6"
    straighten: bool = True
    orient: bool = True


def quality(found: tuple[Region, ...]) -> tuple[int, float]:
    text = " ".join(r.text for r in found).casefold().replace("ё", "е")
    anchors = re.findall(
        r"счет|товар|итого|поставщик|артикул|кол-во|наименован|сумма|цена|валюта|покупатель|ндс|инн|страниц",
        text,
    )
    return len(anchors), sum(r.confidence for r in found if r.confidence >= 0.78)


def read_page(frame: PageFrame, config: OCRConfig) -> tuple[list[Word], dict[str, Any]]:
    if not checked_models(config.detector):
        raise ModelUnavailable()
    try:
        # PageFrame has already applied EXIF. Undo PDF rotation only for layout analysis.
        work = (
            frame.image.rotate(frame.rotation, expand=True)
            if frame.rotation
            else frame.image
        )
        mapping = Transform.rotation(-frame.rotation)
        operations = [{"name": "pdf_layout", "matrix": mapping.matrix}]
        angle = 0.0
        if config.straighten:
            work, steps, angle = align(work)
            for name, step in steps:
                mapping = mapping.then(step)
                operations.append({"name": name, "matrix": step.matrix})
        found = regions(work, config.detector)
        best = quality(found)
        orientation = 0
        if config.orient and best[0] < 2 and (best[1] < 10 or not best[0]):
            for correction in (
                (90, 270, 180) if work.width > work.height else (180, 90, 270)
            ):
                trial = regions(work.rotate(-correction, expand=True), config.detector)
                rating = quality(trial)
                if rating > best:
                    best, found, orientation = rating, trial, correction
                if best[0] >= 4:
                    break
        if orientation:
            rotate = Transform.rotation(orientation)
            mapping = mapping.then(rotate)
            operations.append({"name": "orientation", "matrix": rotate.matrix})
    except ImportError as exc:
        raise ModelUnavailable() from exc
    inverse = mapping.inverse()
    words = []

    def clamp(v: float) -> float:
        if not isfinite(v):
            raise ValueError("Invalid OCR coordinate")
        return max(0.0, min(1.0, v))

    def mapped(region: Region, confidence: float) -> Word | None:
        polygon = tuple(
            (clamp(x), clamp(y)) for x, y in map(inverse.apply, region.polygon)
        )
        left, top, right, bottom = bounds(polygon)
        if right <= left or bottom <= top:
            return None
        # Word coordinates only narrow a header reference. Never upgrade the
        # confidence, alter a value or feed extra tokens to the table parser.
        parts = tuple(w for part in region.parts if (w := mapped(part, confidence)))
        return Word(
            region.text.strip(),
            frame.page_no,
            bounds(region.polygon),
            polygon,
            "ocr",
            confidence,
            parts=parts if len(parts) == len(region.parts) else (),
        )

    for region in found:
        if region.text.strip() and (word := mapped(region, clamp(region.confidence))):
            words.append(word)
    detector = DETECTORS[config.detector]
    return words, {
        "source_to_work": mapping.matrix,
        "operations": operations,
        "clockwise": orientation,
        "word_boxes": sum(len(w.parts) for w in words),
        "deskew_degrees": angle,
        "detector": detector.name,
        "detector_sha256": detector.sha256,
        "recognizer": RECOGNIZER.name,
        "recognizer_sha256": RECOGNIZER.sha256,
        "rapidocr": package_version("rapidocr"),
        "onnxruntime": package_version("onnxruntime"),
    }


def recognize(frame: PageFrame, config: OCRConfig) -> list[Word]:
    return read_page(frame, config)[0]
