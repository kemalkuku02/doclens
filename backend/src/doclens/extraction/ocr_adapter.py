"""Offline CPU inference, never given a file name or a URL."""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image

from doclens.extraction.models import checked_models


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
    from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR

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
