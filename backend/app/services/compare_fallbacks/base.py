from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

import numpy as np

try:
    import cv2  # type: ignore[import-not-found]
except Exception:  # pragma: no cover - optional acceleration path
    cv2 = None
    from PIL import Image

from app.schemas.source_pages import AvailabilityNote, SarahTimeseriesPoint, SequenceFrame, ViewerLegendItem, ViewerStat


@dataclass(frozen=True)
class CompareFallbackResult:
    preview_content: bytes
    preview_url: str
    frame: SequenceFrame
    legend: list[ViewerLegendItem]
    stats: list[ViewerStat]
    summary: str
    provenance_note: str
    availability: AvailabilityNote
    generation_method: str
    site_series: list[SarahTimeseriesPoint] = field(default_factory=list)
    selected_series_timestamp_utc: datetime | None = None
    nearest_series_timestamp_utc: datetime | None = None
    units: str | None = None
    generation_backend: str | None = None
    generation_latency_ms: int | None = None
    model_confidence: float | None = None
    model_version: str | None = None


def generation_backend_provenance_label(generation_backend: str | None) -> str:
    if generation_backend == "onnx_model":
        return "a learned ONNX fallback prediction"
    if generation_backend == "fast_proxy":
        return "a heuristic fast-proxy fallback"
    return "a generated fallback"


def encode_png_image(image: np.ndarray) -> bytes:
    rgba = np.asarray(image, dtype=np.uint8)
    if rgba.ndim != 3 or rgba.shape[-1] != 4:
        raise ValueError("Expected an RGBA image array for PNG encoding.")

    if cv2 is not None:
        bgra = cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGRA)
        ok, encoded = cv2.imencode(".png", bgra, [cv2.IMWRITE_PNG_COMPRESSION, 1])
        if ok:
            return encoded.tobytes()

    pil_image = Image.fromarray(rgba, mode="RGBA")
    import io

    output = io.BytesIO()
    pil_image.save(output, format="PNG", optimize=True)
    return output.getvalue()


def resize_rgba_image(image: np.ndarray, *, size: tuple[int, int], discrete: bool = False) -> np.ndarray:
    rgba = np.asarray(image, dtype=np.uint8)
    width, height = size

    if cv2 is not None:
        interpolation = cv2.INTER_NEAREST if discrete else cv2.INTER_LINEAR
        return cv2.resize(rgba, (width, height), interpolation=interpolation)

    pil_image = Image.fromarray(rgba, mode="RGBA")
    resized = pil_image.resize(
        (width, height),
        Image.Resampling.NEAREST if discrete else Image.Resampling.BILINEAR,
    )
    return np.asarray(resized, dtype=np.uint8)
