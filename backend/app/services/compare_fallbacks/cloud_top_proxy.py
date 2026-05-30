from __future__ import annotations

import numpy as np

from app.schemas.source_pages import AvailabilityNote, AvailabilityState, SequenceFrame, ViewerLegendItem, ViewerStat
from app.services.compare_fallbacks.base import (
    CompareFallbackResult,
    encode_png_image,
    generation_backend_provenance_label,
    resize_rgba_image,
)
from app.services.grib_field_renderers import CTH_GRIB_RENDERER


def generate_cloud_top_proxy(
    *,
    proxy: np.ndarray,
    preview_url: str,
    frame: SequenceFrame,
    proxy_basis: str,
    nearest_note: str,
    legend: list[ViewerLegendItem],
    generation_method: str,
    generation_backend: str,
    generation_latency_ms: int,
    model_confidence: float | None = None,
    model_version: str | None = None,
) -> CompareFallbackResult:
    valid = np.isfinite(proxy)
    cth_values = np.where(valid, np.clip(16000.0 * proxy, 0.0, 16000.0), np.nan)
    rgba = CTH_GRIB_RENDERER._colorize(cth_values, None)
    if frame.scope == "germany":
        rgba = resize_rgba_image(rgba, size=(1240, 800))
    valid_cth = cth_values[np.isfinite(cth_values)]
    provenance = (
        "No Cloud Top Height frame was close enough to trust directly, so this panel uses a "
        f"{generation_backend_provenance_label(generation_backend)} from the selected SEVIRI anchor context ({proxy_basis}). {nearest_note}"
    )

    return CompareFallbackResult(
        preview_content=encode_png_image(rgba),
        preview_url=preview_url,
        frame=frame,
        legend=legend,
        stats=[
            ViewerStat(label="Provenance", value="Model fallback"),
            ViewerStat(label="Backend", value=generation_backend.replace("_", " ")),
            ViewerStat(label="Generation", value=generation_method.replace("_", " ")),
            ViewerStat(
                label="Predicted median",
                value=f"{(float(np.median(valid_cth)) / 1000):.1f} km" if valid_cth.size else "n/a",
            ),
            ViewerStat(
                label="Higher-cloud share",
                value=f"{float(np.mean(valid_cth >= 6000)) * 100:.0f}%" if valid_cth.size else "0%",
            ),
            ViewerStat(label="Latency", value=f"{generation_latency_ms} ms"),
            ViewerStat(label="Confidence", value=f"{model_confidence * 100:.0f}%" if model_confidence is not None else "n/a"),
        ],
        summary="Predicted cloud-top-height fallback aligned to the selected SEVIRI anchor.",
        provenance_note=provenance,
        availability=AvailabilityNote(
            state=AvailabilityState.LIMITED,
            title="Predicted cloud-top fallback",
            body="A direct CTH frame was not close enough, so the workbench is showing a clearly labeled SEVIRI fallback prediction instead.",
        ),
        generation_method=generation_method,
        units="m",
        generation_backend=generation_backend,
        generation_latency_ms=generation_latency_ms,
        model_confidence=model_confidence,
        model_version=model_version,
    )
