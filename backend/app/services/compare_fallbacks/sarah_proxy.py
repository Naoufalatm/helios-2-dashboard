from __future__ import annotations

import numpy as np
from app.schemas.source_pages import AvailabilityNote, AvailabilityState, SarahTimeseriesPoint, SequenceFrame, ViewerLegendItem, ViewerStat
from app.services.compare_fallbacks.base import (
    CompareFallbackResult,
    encode_png_image,
    generation_backend_provenance_label,
    resize_rgba_image,
)


def generate_sarah_proxy(
    *,
    proxy: np.ndarray,
    preview_url: str,
    frame: SequenceFrame,
    proxy_basis: str,
    nearest_note: str,
    legend: list[ViewerLegendItem],
    solar_factor: float,
    site_series: list[SarahTimeseriesPoint],
    selected_series_timestamp_utc,
    nearest_series_timestamp_utc,
    generation_method: str,
    generation_backend: str,
    generation_latency_ms: int,
    model_confidence: float | None = None,
    model_version: str | None = None,
) -> CompareFallbackResult:
    valid = np.isfinite(proxy)
    sis_values = np.where(valid, np.clip(900.0 * solar_factor * (1.0 - 0.82 * proxy), 0.0, 900.0), np.nan)
    rgba = _colorize_sis(sis_values)
    if frame.scope == "germany":
        rgba = resize_rgba_image(rgba, size=(1240, 800))
    inferred_site_value = float(np.nanmean(sis_values)) if np.any(np.isfinite(sis_values)) else 0.0
    provenance = (
        "No SARAH map frame was close enough to trust directly, so this panel uses a "
        f"{generation_backend_provenance_label(generation_backend)} tied to the selected SEVIRI anchor context ({proxy_basis}). {nearest_note}"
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
            ViewerStat(label="Predicted site SIS", value=f"{inferred_site_value:.0f} W m-2"),
            ViewerStat(label="Solar weighting", value=f"{solar_factor * 100:.0f}%"),
            ViewerStat(label="Latency", value=f"{generation_latency_ms} ms"),
            ViewerStat(label="Confidence", value=f"{model_confidence * 100:.0f}%" if model_confidence is not None else "n/a"),
        ],
        summary="Predicted radiation-side nowcast aligned to the selected SEVIRI anchor.",
        provenance_note=provenance,
        availability=AvailabilityNote(
            state=AvailabilityState.LIMITED,
            title="Predicted SARAH nowcast",
            body="A direct SARAH map was not close enough, so the workbench is showing a clearly labeled SEVIRI fallback nowcast instead.",
        ),
        generation_method=generation_method,
        site_series=site_series,
        selected_series_timestamp_utc=selected_series_timestamp_utc,
        nearest_series_timestamp_utc=nearest_series_timestamp_utc,
        units="W m-2",
        generation_backend=generation_backend,
        generation_latency_ms=generation_latency_ms,
        model_confidence=model_confidence,
        model_version=model_version,
    )


def _colorize_sis(values: np.ndarray) -> np.ndarray:
    clean = np.where(np.isfinite(values), values, np.nan)
    normalized = np.clip(clean / 900.0, 0.0, 1.0)
    stops = np.array(
        [
            [31, 68, 104],
            [49, 103, 149],
            [68, 141, 181],
            [97, 182, 189],
            [212, 193, 101],
            [246, 238, 196],
        ],
        dtype=float,
    )
    positions = np.linspace(0.0, 1.0, len(stops))
    channels = [np.interp(np.nan_to_num(normalized, nan=0.0), positions, stops[:, index]) for index in range(3)]
    rgb = np.stack(channels, axis=-1).astype(np.uint8)
    alpha = np.where(np.isfinite(clean), 255, 0).astype(np.uint8)
    return np.dstack([rgb, alpha])
