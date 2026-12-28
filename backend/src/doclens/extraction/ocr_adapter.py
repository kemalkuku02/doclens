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
from doclens.extraction.page_geometry import PageFrame, Transform, bounds
from doclens.extraction.text_layer import Word


class ModelUnavailable(RuntimeError):
    def __init__(self) -> None:
        super().__init__("MODEL_UNAVAILABLE")


@dataclass(frozen=True)
class Region:
    text: str
    confidence: float
    polygon: tuple[tuple[float, float], ...]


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


def regions(image: Image.Image, detector: str = "v6") -> tuple[Region, ...]:
    models = checked_models(detector)
    if models is None:
        raise ModelUnavailable()
    try:
        engine = _load(*models, detector)
    except ImportError as exc:
        raise ModelUnavailable() from exc
    result = engine(image.convert("RGB"))
    if not result.txts:
        return ()
    return tuple(
        Region(
            text,
            float(score),
            tuple(
                (
                    min(1.0, max(0.0, float(x) / image.width)),
                    min(1.0, max(0.0, float(y) / image.height)),
                )
                for x, y in polygon
            ),
        )
        for text, score, polygon in zip(
            result.txts, result.scores, result.boxes, strict=True
        )
    )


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

    for region in found:
        text = region.text.strip()
        if not text:
            continue
        polygon = tuple(
            (clamp(x), clamp(y)) for x, y in map(inverse.apply, region.polygon)
        )
        left, top, right, bottom = bounds(polygon)
        if right <= left or bottom <= top:
            continue
        words.append(
            Word(
                text,
                frame.page_no,
                bounds(region.polygon),
                polygon,
                "ocr",
                clamp(region.confidence),
            )
        )
    detector = DETECTORS[config.detector]
    return words, {
        "source_to_work": mapping.matrix,
        "operations": operations,
        "clockwise": orientation,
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
