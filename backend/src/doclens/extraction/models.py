"""Pinned PaddleOCR ONNX models. No downloads or implicit home-directory cache."""

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Model:
    route: str
    sha256: str

    @property
    def name(self) -> str:
        return self.route.rsplit("/", 1)[-1]

    @property
    def url(self) -> str:
        return (
            "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/"
            + self.route
        )

    def valid(self, path: Path) -> bool:
        try:
            if (
                path.is_symlink()
                or not path.is_file()
                or path.stat().st_size > 64 * 1024**2
            ):
                return False
            with path.open("rb") as stream:
                return hashlib.file_digest(stream, "sha256").hexdigest() == self.sha256
        except OSError:
            return False


DETECTORS = {
    "v6": Model(
        "PP-OCRv6/det/PP-OCRv6_det_small.onnx",
        "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
    ),
    "v5": Model(
        "PP-OCRv5/det/ch_PP-OCRv5_det_mobile.onnx",
        "4d97c44a20d30a81aad087d6a396b08f786c4635742afc391f6621f5c6ae78ae",
    ),
}
RECOGNIZER = Model(
    "PP-OCRv5/rec/cyrillic_PP-OCRv5_rec_mobile.onnx",
    "90f761b4bfcce0c8c561c0cb5c887b0971d3ec01c32164bdf7374a35b0982711",
)


def directory() -> Path:
    return Path(
        os.getenv(
            "DOCLENS_WEIGHTS", str(Path(__file__).resolve().parents[4] / "var/weights")
        )
    )


def checked_models(detector: str = "v6") -> tuple[Path, Path] | None:
    root = directory()
    det = DETECTORS[detector]
    a, b = root / det.name, root / RECOGNIZER.name
    if not RECOGNIZER.valid(b) or not det.valid(a):
        return None
    return a, b
