from __future__ import annotations

import numpy as np

from app.schemas.source_pages import AvailabilityNote, AvailabilityState, SequenceFrame, ViewerLegendItem, ViewerStat
from app.services.compare_fallbacks.base import (
    CompareFallbackResult,
    encode_png_image,
    generation_backend_provenance_label,
    resize_rgba_image,
)


def generate_cloud_mask_proxy(
    *,
    proxy: np.ndarray,
    preview_url: str,
    frame: SequenceFrame,
    proxy_basis: str,
    nearest_note: str,
    generation_method: str,
    generation_backend: str,
    generation_latency_ms: int,
    model_confidence: float | None = None,
    model_version: str | None = None,
) -> CompareFallbackResult:
    valid = np.isfinite(proxy)
    classes = np.full(proxy.shape, 255, dtype=np.uint8)
    classes[valid] = np.where(proxy[valid] >= 0.42, 2, 0)

    rgba = np.zeros((classes.shape[0], classes.shape[1], 4), dtype=np.uint8)
    rgba[classes == 0] = (32, 72, 110, 255)
    rgba[classes == 2] = (230, 241, 248, 255)
    rgba[classes == 255] = (0, 0, 0, 0)
    if frame.scope == "germany":
        rgba = resize_rgba_image(rgba, size=(1240, 800), discrete=True)

    cloud_fraction = float(np.mean(classes[valid] == 2)) if np.any(valid) else 0.0
    clear_fraction = float(np.mean(classes[valid] == 0)) if np.any(valid) else 0.0
    provenance = (
        "No Cloud Mask frame was close enough to trust directly, so this panel uses a "
        f"{generation_backend_provenance_label(generation_backend)} from the selected SEVIRI anchor context ({proxy_basis}). {nearest_note}"
    )

    return CompareFallbackResult(
        preview_content=encode_png_image(rgba),
        preview_url=preview_url,
        frame=frame,
        legend=[
            ViewerLegendItem(label="Predicted clearer scene", color="#20486e", description="Lower model cloud score from the SEVIRI fallback context."),
            ViewerLegendItem(label="Predicted cloud field", color="#e6f1f8", description="Higher model cloud score inferred from the SEVIRI fallback context."),
        ],
        stats=[
            ViewerStat(label="Provenance", value="Model fallback"),
            ViewerStat(label="Backend", value=generation_backend.replace("_", " ")),
            ViewerStat(label="Generation", value=generation_method.replace("_", " ")),
            ViewerStat(label="Derived cloud share", value=f"{cloud_fraction * 100:.0f}%"),
            ViewerStat(label="Derived clearer share", value=f"{clear_fraction * 100:.0f}%"),
            ViewerStat(label="Latency", value=f"{generation_latency_ms} ms"),
            ViewerStat(label="Confidence", value=f"{model_confidence * 100:.0f}%" if model_confidence is not None else "n/a"),
        ],
        summary="Predicted cloud-structure fallback aligned to the selected SEVIRI anchor.",
        provenance_note=provenance,
        availability=AvailabilityNote(
            state=AvailabilityState.LIMITED,
            title="Predicted Cloud Mask fallback",
            body="A direct Cloud Mask frame was not close enough, so the workbench is showing a clearly labeled SEVIRI fallback prediction instead.",
        ),
        generation_method=generation_method,
        generation_backend=generation_backend,
        generation_latency_ms=generation_latency_ms,
        model_confidence=model_confidence,
        model_version=model_version,
    )
