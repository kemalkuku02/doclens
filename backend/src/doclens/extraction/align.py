"""Conservative page rectification. Keep the full visible image for operator review."""

from math import atan2, degrees
from statistics import median
from typing import Any

from PIL import Image, ImageOps

from doclens.extraction.page_geometry import Transform


def normalized(matrix: Any, width: int, height: int) -> Transform:
    return (
        Transform.scale(width, height)
        .then(Transform(tuple(float(n) for n in matrix.flatten())))
        .then(Transform.scale(1 / width, 1 / height))
    )


def paper(gray: Any) -> Transform | None:
    import cv2
    import numpy as np

    # Only a bright, page-sized, four-sided region on a darker surround is eligible.
    h, w = gray.shape
    if min(w, h) < 200 or float(np.mean(gray[[0, 0, -1, -1], [0, -1, -1, 0]])) > 175:
        return None
    _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    best = max(contours, key=cv2.contourArea)
    if not 0.48 * w * h < cv2.contourArea(best) < 0.97 * w * h:
        return None
    quad = cv2.approxPolyDP(best, 0.016 * cv2.arcLength(best, True), True)
    if len(quad) != 4 or not cv2.isContourConvex(quad):
        return None
    pts = quad.reshape(-1, 2).astype(np.float32) / [w, h]
    ordered = sorted(pts.tolist(), key=lambda p: p[1])
    top = sorted(ordered[:2])
    bottom = sorted(ordered[2:])
    if max(pt[1] for pt in top) > 0.30 or min(pt[1] for pt in bottom) < 0.70:
        return None
    if min(top[1][0], bottom[1][0]) < 0.7 or max(top[0][0], bottom[0][0]) > 0.3:
        return None
    rect = np.asarray([*top, *reversed(bottom)], dtype=np.float32)
    if any(max(point) > 0.997 for point in rect) or float(rect.min()) < 0.003:
        return None
    dest = np.asarray([[0, 0], [1, 0], [1, 1], [0, 1]], dtype=np.float32)
    return Transform(
        tuple(float(n) for n in cv2.getPerspectiveTransform(rect, dest).flatten())
    )


def skew(gray: Any) -> float:
    import cv2

    height, width = gray.shape
    length = max(40, round(min(width, height) * 0.15))
    lines = cv2.HoughLinesP(
        cv2.Canny(gray, 50, 160),
        1,
        0.00174533,
        threshold=max(20, length // 3),
        minLineLength=length,
        maxLineGap=7,
    )
    if lines is None:
        return 0.0
    angles = []
    for x, y, r, b in lines.reshape(-1, 4).tolist():
        theta = (degrees(atan2(b - y, r - x)) + 45) % 90 - 45
        if abs(theta) <= 12:
            angles.append(theta)
    if len(angles) < 3:
        return 0.0
    angle = median(angles)
    if abs(angle) < 0.32 or sum(abs(a - angle) < 0.45 for a in angles) < 0.70 * len(
        angles
    ):
        return 0.0
    return round(angle, 3)


def align(image: Image.Image) -> tuple[Image.Image, list[tuple[str, Transform]], float]:
    import cv2
    import numpy as np

    cv2.setNumThreads(1)
    w, h = image.size
    probe = image.convert("L")
    probe.thumbnail((1400, 1400))
    arr = np.asarray(probe)
    steps = []
    perspective = paper(arr)
    if perspective:
        steps.append(("perspective", perspective))
        # Measure remaining skew only on the corrected view.
        pw, ph = probe.size
        pixels = (
            Transform.scale(1 / pw, 1 / ph)
            .then(perspective)
            .then(Transform.scale(pw, ph))
        )
        arr = cv2.warpPerspective(
            arr, np.asarray(pixels.matrix).reshape(3, 3), (pw, ph), borderValue=255
        )
    angle = skew(arr)
    if angle:
        matrix = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1)
        steps.append(("deskew", normalized(np.vstack([matrix, [0, 0, 1]]), w, h)))
    if steps:
        mapping = Transform.scale(1 / w, 1 / h)
        for _, step in steps:
            mapping = mapping.then(step)
        pixels = mapping.then(Transform.scale(w, h))
        output = cv2.warpPerspective(
            np.asarray(image),
            np.asarray(pixels.matrix).reshape(3, 3),
            (w, h),
            borderValue=(255, 255, 255),
        )
        image = Image.fromarray(output)
    if 15 < float(np.percentile(arr, 95) - float(np.percentile(arr, 1))) < 96:
        image = ImageOps.autocontrast(image, cutoff=0.1)
    return image, steps, angle
