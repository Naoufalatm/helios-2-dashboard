from __future__ import annotations

import io
import logging
import math
import shutil
import warnings
import zipfile
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from threading import Lock
from time import perf_counter
from typing import Any, Callable
from urllib.parse import parse_qs, quote, urlencode, urlparse

import numpy as np
warnings.filterwarnings(
    "ignore",
    message=r"Engine 'cfgrib' loading failed:.*",
    category=RuntimeWarning,
)
import xarray as xr
from PIL import Image, ImageDraw

from app.core.config import settings
from app.core.spatial import (
    BROADER_GERMANY_CONTEXT_BBOX,
    EUROPE_CONTEXT_BBOX,
    GermanyCoordinate,
    VALIDATED_GERMANY_RENDER_BBOX,
    VALIDATED_GERMANY_RENDER_BBOX_LABEL,
    coordinate_site_context_bbox,
    germany_point_view_bbox,
)
from app.data.helios_workbench import WORKBENCH
from app.data.live_family_registry import LIVE_FAMILY_REGISTRY, LiveCollectionSource
from app.data.site_presets import SITE_PRESET_MAP, SITE_PRESETS
from app.schemas.catalog import DataFamily, FrameMetric, PayloadAccessStatus
from app.schemas.geo import SelectedCoordinate
from app.schemas.source_pages import (
    AvailabilityNote,
    AvailabilityState,
    SarahMapResponse,
    SarahTimeOption,
    SarahTimeseriesPoint,
    SarahTimeseriesResponse,
    SequenceFrame,
    SitePreset,
    SourceInterpretation,
    SourceSequenceResponse,
    ViewerLegendItem,
    ViewerStat,
    WorkbenchCompareResponse,
    WorkbenchInterpretationCard,
)
from app.services.cache_recovery import ManagedArtifactCache, register_cache_invalidator
from app.services.compare_fallbacks import (
    CompareFallbackResult,
    generate_cloud_mask_proxy,
    generate_cloud_top_proxy,
    generate_sarah_proxy,
)
from app.services.eumetsat_client import eumetsat_client
from app.services.grib_field_renderers import CLOUD_MASK_GRIB_RENDERER, CTH_GRIB_RENDERER, CloudMaskSummary, CthSummary
from app.services.live_catalog_service import LiveProductRecord, live_catalog_service
from app.services.seviri_renderers import SEVIRI_RENDERERS, load_seviri_dataset
from app.services.workbench_model_runtime import workbench_model_runtime

SEVIRI_FULL_DISK_SOURCE = LIVE_FAMILY_REGISTRY[DataFamily.SEVIRI].search_sources[0]
SEVIRI_RSS_SOURCE = LIVE_FAMILY_REGISTRY[DataFamily.SEVIRI].search_sources[1]
CLOUD_MASK_SOURCE = LIVE_FAMILY_REGISTRY[DataFamily.CLOUD_MASK].search_sources[0]
CLOUD_TYPE_SOURCE = LIVE_FAMILY_REGISTRY[DataFamily.CLOUD_MASK].search_sources[1]
CTH_SOURCE = LIVE_FAMILY_REGISTRY[DataFamily.CLOUD_TOP].search_sources[0]
CTH_ALT_SOURCE = LIVE_FAMILY_REGISTRY[DataFamily.CLOUD_TOP].search_sources[1]
SARAH_SOURCE = LIVE_FAMILY_REGISTRY[DataFamily.SARAH3].search_sources[0]
_GB = 1024 * 1024 * 1024
_CLOUD_TYPE_QUICKLOOK_CROP_FRACTIONS = (0.06, 0.065, 0.71, 0.93)

logger = logging.getLogger(__name__)

SARAH_DATASET_CACHE = ManagedArtifactCache(
    root_getter=lambda: settings.artifact_root / "sarah-cache",
    min_free_bytes=1 * _GB,
    min_valid_files=7,
    namespace="sarah",
    max_cached_files=7,
)


@dataclass(frozen=True)
class _ResolvedWindow:
    start: datetime
    end: datetime
    latest: bool
    sampling_note: str | None = None
    exact_timestamp: datetime | None = None


@dataclass(frozen=True)
class _AlignedRecord:
    record: LiveProductRecord
    timestamp: datetime
    match_type: str
    match_offset_minutes: int
    nearest_match_reason: str | None = None


_InferredCompareContext = CompareFallbackResult


@dataclass(frozen=True)
class _SarahQueryContext:
    site_id: str
    site_label: str
    site_latitude: float
    site_longitude: float
    map_mode: str
    map_bbox: tuple[float, float, float, float] | None
    scope: str
    window: str
    resolved_window: _ResolvedWindow
    start: datetime
    end: datetime
    selected_timestamp: datetime | None
    latest_mode: bool
    variable: str
    selected_coordinate: GermanyCoordinate | None = None


@dataclass(frozen=True)
class _SeviriModelContext:
    proxy: np.ndarray
    proxy_basis: str
    confidence: float
    version: str


class LowConfidencePredictionError(RuntimeError):
    pass


class SourcePageService:
    _sarah_min_free_bytes = 1 * 1024 * 1024 * 1024
    _sarah_min_valid_cache_files = 7
    _sarah_max_cached_files = 7

    def __init__(self) -> None:
        self._lock = Lock()
        self._binary_cache: dict[str, tuple[bytes, str, datetime]] = {}
        self._sarah_site_series_cache: dict[str, tuple[list[SarahTimeseriesPoint], datetime]] = {}
        self._sarah_window_series_cache: dict[str, tuple[list[SarahTimeseriesPoint], datetime]] = {}

    def get_seviri_sequence(
        self,
        *,
        view_type: str,
        scope: str,
        count: int,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        time_of_day: str | None = None,
        latest: bool = True,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> SourceSequenceResponse:
        normalized_view = self._normalized_choice(view_type, {"natural", "ir", "wv", "hrv"}, "natural")
        normalized_scope = self._normalized_choice(scope, {"germany", "globe"}, "germany")
        if settings.catalog_mode != "live":
            return self._demo_seviri_sequence(normalized_view, normalized_scope, selected_coordinate=selected_coordinate)

        source = SEVIRI_RSS_SOURCE if normalized_scope == "germany" else SEVIRI_FULL_DISK_SOURCE
        cadence_minutes = 5 if normalized_scope == "germany" else 15
        window = self._resolve_window(
            date_from=date_from,
            date_to=date_to,
            latest=latest,
            default_lookback=timedelta(hours=18),
        )
        records, sampling_note = self._sequence_records(
            source=source,
            start=window.start,
            end=window.end,
            count=count,
            cadence_minutes=cadence_minutes,
            latest=window.latest,
            time_of_day=time_of_day,
        )
        if normalized_scope == "germany" and not records:
            fallback_records, fallback_note = self._sequence_records(
                source=SEVIRI_FULL_DISK_SOURCE,
                start=window.start,
                end=window.end,
                count=count,
                cadence_minutes=15,
                latest=window.latest,
                time_of_day=time_of_day,
            )
            if fallback_records:
                source = SEVIRI_FULL_DISK_SOURCE
                cadence_minutes = 15
                records = fallback_records
                sampling_note = self._compose_notes(
                    "MSG15-RSS did not return fresh rapid-scan imagery, so the Germany viewer is temporarily using the freshest full-disc SEVIRI frames cropped to the validated Germany box.",
                    fallback_note,
                )
        interpretation = self._seviri_interpretation(normalized_view)
        renderer = SEVIRI_RENDERERS[normalized_view]

        if not records:
            return SourceSequenceResponse(
                page_id="seviri",
                title="SEVIRI viewer",
                summary="Image-first MSG/SEVIRI viewing with timeline playback for Germany and full-disc context.",
                source_name="MSG/SEVIRI",
                source_mode=normalized_view,
                mode_requested=normalized_view,
                mode_resolved=normalized_view,
                scope=normalized_scope,
                cadence_label="15-minute live sequence",
                coverage_label="Germany preset" if normalized_scope == "germany" else "Full-disc Meteosat view",
                default_frame_index=0,
                timestamps=[],
                selected_timestamp_utc=window.end,
                product_timestamp_utc=window.end,
                label_timestamp_utc=window.end,
                is_exact_match=True,
                nearest_match_reason=None,
                availability=AvailabilityNote(
                    state=AvailabilityState.UNAVAILABLE,
                    title="No live SEVIRI frames returned",
                    body="The backend could not find recent SEVIRI products for the selected scope. The page stays available so the supervisor flow does not break.",
                ),
                availability_state=AvailabilityState.UNAVAILABLE,
                availability_reason="No live SEVIRI products were returned for the requested window.",
                interpretation=interpretation,
                support_note=None,
                quiet_note=sampling_note,
                stats=[
                    ViewerStat(label="Scope", value=normalized_scope.title()),
                    ViewerStat(label="View", value=normalized_view.upper() if normalized_view != "natural" else "Natural Colour"),
                ],
                legend=self._seviri_legend(normalized_view),
                frames=[],
                selected_coordinate=self._selected_coordinate_model(selected_coordinate),
                **self._frame_viewer_metadata(scope=normalized_scope, selected_coordinate=selected_coordinate),
            )

        frames = [
            self._build_sequence_frame(
                index=index,
                record=record,
                preview_url=self._seviri_frame_path(record.product_id, normalized_view, normalized_scope),
                interpretation=interpretation,
                source_collection_id=source.collection_id,
                render_pipeline_id=renderer.pipeline_id_for_scope(normalized_scope),
                view_type=normalized_view,
                scope=normalized_scope,
                selected_coordinate=selected_coordinate,
            )
            for index, record in enumerate(records)
        ]
        default_frame_index = max(len(frames) - 1, 0)
        active_frame = frames[default_frame_index]
        active_timestamp = active_frame.frame_timestamp_utc or active_frame.timestamp
        availability = self._seviri_sequence_availability(
            view_type=normalized_view,
            timestamp=active_timestamp,
            scope=normalized_scope,
            source_collection_id=source.collection_id,
        )
        support_note = self._seviri_support_note(
            normalized_view,
            normalized_scope,
            source_collection_id=source.collection_id,
        )
        quiet_note = self._compose_notes(
            sampling_note,
            self._time_of_day_note(time_of_day),
            self._seviri_quiet_note(
                normalized_view,
                active_timestamp,
            ),
        )

        cadence_label = "Rapid-scan Germany playback" if normalized_scope == "germany" else "Full-disc playback"
        if normalized_scope == "germany" and source.collection_id == SEVIRI_FULL_DISK_SOURCE.collection_id:
            cadence_label = "Germany playback via full-disc fallback"
        elif normalized_scope == "germany" and normalized_view != "natural":
            cadence_label = "Germany-focused playback"

        return SourceSequenceResponse(
            page_id="seviri",
            title="SEVIRI viewer",
            summary="Raw cloud evolution from MSG/SEVIRI, with Germany and full-disc views kept close to the imagery-first workflow validated in the rebuild notes.",
            source_name="MSG/SEVIRI Level 1.5 imagery",
            source_mode=normalized_view,
            mode_requested=normalized_view,
            mode_resolved=normalized_view,
            scope=normalized_scope,
            cadence_label=cadence_label,
            coverage_label=(
                "Germany crop from Meteosat full-disc view"
                if normalized_scope == "germany" and source.collection_id == SEVIRI_FULL_DISK_SOURCE.collection_id
                else "Germany preset"
                if normalized_scope == "germany"
                else "Meteosat full-disc context"
            ),
            default_frame_index=default_frame_index,
            timestamps=[frame.frame_timestamp_utc or frame.timestamp for frame in frames],
            selected_timestamp_utc=active_frame.selected_timestamp_utc,
            product_timestamp_utc=active_frame.product_timestamp_utc,
            label_timestamp_utc=active_frame.label_timestamp_utc,
            is_exact_match=active_frame.is_exact_match,
            nearest_match_reason=active_frame.nearest_match_reason,
            availability=availability,
            availability_state=availability.state,
            availability_reason=availability.body,
            interpretation=interpretation,
            support_note=support_note,
            quiet_note=quiet_note,
            stats=[
                ViewerStat(label="Scope", value="Germany" if normalized_scope == "germany" else "Globe"),
                ViewerStat(
                    label="View",
                    value="Natural Colour" if normalized_view == "natural" else normalized_view.upper(),
                ),
                ViewerStat(label="Frames", value=str(len(frames))),
                ViewerStat(label="Collection", value=source.collection_id),
                ViewerStat(
                    label="Footprint",
                    value=VALIDATED_GERMANY_RENDER_BBOX_LABEL if normalized_scope == "germany" else "Full Meteosat disc",
                    help=(
                        "Validated Germany framing rendered from the freshest available full-disc SEVIRI scene."
                        if normalized_scope == "germany" and source.collection_id == SEVIRI_FULL_DISK_SOURCE.collection_id
                        else "Validated Germany RSS crop used in the notebook workflow."
                        if normalized_scope == "germany"
                        else "Rendered from the full-disc HRSEVIRI path."
                    ),
                ),
            ],
            legend=self._seviri_legend(normalized_view),
            frames=frames,
            selected_coordinate=self._selected_coordinate_model(selected_coordinate),
            **self._frame_viewer_metadata(
                scope=normalized_scope,
                preview_bbox=active_frame.preview_bbox if active_frame else None,
                selected_coordinate=selected_coordinate,
            ),
        )

    def get_seviri_frame(self, *, product_id: str, view_type: str, scope: str) -> tuple[bytes, str]:
        normalized_view = self._normalized_choice(view_type, {"natural", "ir", "wv", "hrv"}, "natural")
        normalized_scope = self._normalized_choice(scope, {"germany", "globe"}, "germany")
        if settings.catalog_mode != "live":
            return live_catalog_service.get_preview(product_id, family=DataFamily.SEVIRI)

        cache_key = f"seviri:{product_id}:{normalized_view}:{normalized_scope}"
        cached = self._cached_binary(cache_key)
        if cached:
            return cached

        renderer = SEVIRI_RENDERERS[normalized_view]
        try:
            record = live_catalog_service._resolve_product(product_id)
        except Exception:
            try:
                content = renderer.render_cached_product(product_id, scope=normalized_scope)
                return self._store_binary(cache_key, content, "image/png")
            except Exception:
                content = self._placeholder_svg(
                    title="Live SEVIRI frame unavailable",
                    subtitle="The native SEVIRI render path did not produce a usable frame for this request. Metadata and timeline alignment are still available.",
                    accent="#7dd7e4",
                ).encode("utf-8")
                return self._store_binary(cache_key, content, "image/svg+xml")

        try:
            content = renderer.render(record, scope=normalized_scope)
            return self._store_binary(cache_key, content, "image/png")
        except Exception:
            layer = self._seviri_layer(normalized_view, normalized_scope)
            if layer is not None:
                bbox = self._bbox_for_scope(normalized_scope)
                if normalized_scope == "globe":
                    bbox = record.bbox or EUROPE_BBOX
                try:
                    content = eumetsat_client.fetch_wms_preview(
                        layer=layer,
                        time_value=self._wms_preview_time(
                            record.sensing_start,
                            scope=normalized_scope,
                            family=DataFamily.SEVIRI,
                        ),
                        bbox=bbox,
                    )
                    return self._store_binary(cache_key, content, "image/png")
                except Exception:
                    pass
            content = self._placeholder_svg(
                title="Live SEVIRI frame unavailable",
                subtitle="The native SEVIRI render path did not produce a usable frame for this request. Metadata and timeline alignment are still available.",
                accent="#7dd7e4",
            ).encode("utf-8")
            return self._store_binary(cache_key, content, "image/svg+xml")

    def get_cloud_mask_type_sequence(
        self,
        *,
        product_mode: str,
        scope: str,
        count: int,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        latest: bool = True,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> SourceSequenceResponse:
        normalized_mode = self._normalized_choice(
            product_mode,
            {"mask", "type", "cloud-mask", "cloud-type"},
            "mask",
        )
        normalized_mode = "mask" if "mask" in normalized_mode else "type"
        normalized_scope = self._normalized_choice(scope, {"germany", "globe"}, "germany")
        if settings.catalog_mode != "live":
            return self._demo_cloud_sequence(normalized_mode, normalized_scope, selected_coordinate=selected_coordinate)

        window = self._resolve_window(
            date_from=date_from,
            date_to=date_to,
            latest=latest,
            default_lookback=timedelta(hours=18),
        )
        interpretation = self._cloud_interpretation(normalized_mode)
        if normalized_mode == "type":
            records, sampling_note = self._sequence_records(
                source=CLOUD_TYPE_SOURCE,
                start=window.start,
                end=window.end,
                count=count,
                cadence_minutes=10,
                latest=window.latest,
            )
            frames = [
                self._build_sequence_frame(
                    index=index,
                    record=record,
                    preview_url=self._cloud_frame_path(record.product_id, normalized_mode, normalized_scope),
                    interpretation=interpretation,
                    source_collection_id=CLOUD_TYPE_SOURCE.collection_id,
                    render_pipeline_id="cloud-type-mtg-quicklook",
                    scope=normalized_scope,
                    field_name="cloud_type",
                    render_type="categorical_quicklook",
                    color_scale_name="cloud-type-classes",
                    selected_coordinate=selected_coordinate,
                )
                for index, record in enumerate(records)
            ]
            default_frame_index = max(len(frames) - 1, 0) if frames else 0
            active_frame = frames[default_frame_index] if frames else None
            availability = AvailabilityNote(
                state=AvailabilityState.READY if frames else AvailabilityState.UNAVAILABLE,
                title="Cloud Type live path ready" if frames else "Cloud Type live equivalent unavailable",
                body=(
                    "Cloud Type is served from the current live MTG FCI cloud-type collection, with browser-safe quicklook rendering and Germany-aware cropping."
                    if frames
                    else "No live cloud-type equivalent products were returned for the selected window."
                ),
            )
            return SourceSequenceResponse(
                page_id="cloud-mask-type",
                title="Cloud Mask / Type",
                summary="Scene-structure viewing for cloud classes and cloud/no-cloud interpretation.",
                source_name="Cloud Type live equivalent",
                source_mode=normalized_mode,
                mode_requested="cloud_type",
                mode_resolved="cloud_type_mtg_fci",
                scope=normalized_scope,
                cadence_label="10-minute cloud-type playback",
                coverage_label=(
                    "Germany crop from full-disc cloud-type quicklook"
                    if normalized_scope == "germany"
                    else "Full-disc cloud-type quicklook"
                ),
                default_frame_index=default_frame_index,
                timestamps=[frame.frame_timestamp_utc or frame.timestamp for frame in frames],
                selected_timestamp_utc=active_frame.selected_timestamp_utc if active_frame else window.end,
                product_timestamp_utc=active_frame.product_timestamp_utc if active_frame else window.end,
                label_timestamp_utc=active_frame.label_timestamp_utc if active_frame else window.end,
                is_exact_match=active_frame.is_exact_match if active_frame else True,
                nearest_match_reason=active_frame.nearest_match_reason if active_frame else None,
                availability=availability,
                availability_state=availability.state,
                availability_reason=availability.body,
                interpretation=interpretation,
                support_note=(
                    "The original MSG cloud-type notebook path remained unstable, so the live page now uses the current EUMETSAT cloud-type equivalent from EO:EUM:DAT:0680 and labels it explicitly. "
                    "The grey annulus seen in the raw quicklook is treated as non-scene plotting background rather than a cloud class, while high-view-angle and low-light limitations remain scientifically relevant."
                ),
                quiet_note=self._compose_notes(
                    self._window_note(window, count),
                    sampling_note,
                    "Cloud Type RGB guidance is daytime-leaning and less reliable at high satellite viewing angles or very low solar angles; those limitations remain valid even after the quicklook background is cleaned.",
                    (
                        "Germany mode crops the live full-disc cloud-type quicklook around the validated Germany ROI."
                        if normalized_scope == "germany"
                        else None
                    ),
                ),
                stats=[
                    ViewerStat(label="Mode", value="Cloud Type"),
                    ViewerStat(label="Scope", value=normalized_scope.title()),
                    ViewerStat(label="Frames", value=str(len(frames))),
                    ViewerStat(label="Collection", value=CLOUD_TYPE_SOURCE.collection_id),
                    ViewerStat(
                        label="Validation",
                        value="Quicklook-cleaned live equivalent",
                        help="Neutral grey plotting background in the source quicklook is removed from the globe viewer and is not treated as a cloud class.",
                    ),
                ],
                legend=self._cloud_legend(normalized_mode),
                frames=frames,
                selected_coordinate=self._selected_coordinate_model(selected_coordinate),
                **self._frame_viewer_metadata(
                    scope=normalized_scope,
                    preview_bbox=active_frame.preview_bbox if active_frame else None,
                    selected_coordinate=selected_coordinate,
                ),
            )

        records, sampling_note = self._sequence_records(
            source=CLOUD_MASK_SOURCE,
            start=window.start,
            end=window.end,
            count=count,
            cadence_minutes=15,
            latest=window.latest,
        )
        frames = [
            self._build_sequence_frame(
                index=index,
                record=record,
                preview_url=self._cloud_frame_path(record.product_id, normalized_mode, normalized_scope),
                interpretation=interpretation,
                source_collection_id=CLOUD_MASK_SOURCE.collection_id,
                render_pipeline_id="cloud-mask-discrete-live",
                scope=normalized_scope,
                field_name="cloud_mask",
                render_type="class_grid",
                color_scale_name="cloud-mask-discrete",
                selected_coordinate=selected_coordinate,
            )
            for index, record in enumerate(records)
        ]
        default_frame_index = max(len(frames) - 1, 0) if frames else 0
        active_frame = frames[default_frame_index] if frames else None
        active_summary, summary_error = (
            self._safe_cloud_mask_summary(records[default_frame_index], normalized_scope)
            if frames
            else (None, None)
        )
        availability = AvailabilityNote(
            state=(
                AvailabilityState.READY
                if frames and summary_error is None
                else (AvailabilityState.LIMITED if frames else AvailabilityState.UNAVAILABLE)
            ),
            title=(
                "Cloud Mask ready"
                if frames and summary_error is None
                else ("Cloud Mask partially available" if frames else "Cloud Mask frames unavailable")
            ),
            body=(
                "Discrete cloud-structure rendering is decoded directly from the MSG Cloud Mask payload and synchronized for smooth playback."
                if frames and summary_error is None
                else (
                    "Cloud Mask frames are available, but the active-frame summary decode failed. Playback stays available with reduced stats while the backend falls back to image-first rendering."
                    if frames
                    else "No Cloud Mask frames were returned for the active time window."
                )
            ),
        )
        return SourceSequenceResponse(
            page_id="cloud-mask-type",
            title="Cloud Mask / Type",
            summary="Discrete cloud-structure viewing that complements SEVIRI by turning texture into explicit cloud/no-cloud structure.",
            source_name="MSG Cloud Mask",
            source_mode=normalized_mode,
            mode_requested="cloud_mask",
            mode_resolved="cloud_mask",
            scope=normalized_scope,
            cadence_label="15-minute structure playback",
            coverage_label="Germany preset" if normalized_scope == "germany" else "Full-disc structure context",
            default_frame_index=default_frame_index,
            timestamps=[frame.frame_timestamp_utc or frame.timestamp for frame in frames],
            selected_timestamp_utc=active_frame.selected_timestamp_utc if active_frame else window.end,
            product_timestamp_utc=active_frame.product_timestamp_utc if active_frame else window.end,
            label_timestamp_utc=active_frame.label_timestamp_utc if active_frame else window.end,
            is_exact_match=active_frame.is_exact_match if active_frame else True,
            nearest_match_reason=active_frame.nearest_match_reason if active_frame else None,
            availability=availability,
            availability_state=availability.state,
            availability_reason=availability.body,
            interpretation=interpretation,
            support_note="Cloud Mask remains the validated MSG structure layer and now renders from the GRIB class payload itself instead of a quick preview proxy.",
            quiet_note=self._compose_notes(
                self._window_note(window, count),
                sampling_note,
                "Classes are decoded as clear-water, clear-land, cloud, and no-data states so playback stays categorical and readable.",
                (
                    "The active Cloud Mask summary could not be decoded for this request, so the viewer remains available with reduced stats."
                    if summary_error
                    else None
                ),
            ),
            stats=[
                ViewerStat(label="Mode", value="Cloud Mask"),
                *self._cloud_mask_stats(normalized_scope, active_summary),
                ViewerStat(label="Collection", value=CLOUD_MASK_SOURCE.collection_id),
            ],
            legend=self._cloud_legend(normalized_mode),
            frames=frames,
            selected_coordinate=self._selected_coordinate_model(selected_coordinate),
            **self._frame_viewer_metadata(
                scope=normalized_scope,
                preview_bbox=active_frame.preview_bbox if active_frame else None,
                selected_coordinate=selected_coordinate,
            ),
        )

    def get_cloud_mask_type_frame(self, *, product_id: str, product_mode: str, scope: str) -> tuple[bytes, str]:
        normalized_mode = self._normalized_choice(
            product_mode,
            {"mask", "type", "cloud-mask", "cloud-type"},
            "mask",
        )
        normalized_mode = "mask" if "mask" in normalized_mode else "type"
        normalized_scope = self._normalized_choice(scope, {"germany", "globe"}, "germany")
        if settings.catalog_mode != "live":
            return live_catalog_service.get_preview(product_id, family=DataFamily.CLOUD_MASK)

        cache_key = f"cloud:{product_id}:{normalized_mode}:{normalized_scope}"
        cached = self._cached_binary(cache_key)
        if cached:
            return cached

        if normalized_mode == "type":
            try:
                record = live_catalog_service._resolve_product(product_id)
                content = self._render_cloud_type_frame(record, normalized_scope)
                return self._store_binary(cache_key, content, "image/png")
            except Exception:
                content = self._placeholder_svg(
                    title="Cloud Type quicklook unavailable",
                    subtitle="The live cloud-type equivalent was discovered in the catalog, but its quicklook could not be prepared for this request.",
                    accent="#8ac27c",
                ).encode("utf-8")
                return self._store_binary(cache_key, content, "image/svg+xml")

        try:
            record = live_catalog_service._resolve_product(product_id)
            content = self._render_cloud_mask_frame(record, normalized_scope)
            return self._store_binary(cache_key, content, "image/png")
        except Exception:
            try:
                content = self._encode_png_image(
                    CLOUD_MASK_GRIB_RENDERER.render_cached_product(product_id, scope=normalized_scope)
                )
                return self._store_binary(cache_key, content, "image/png")
            except Exception:
                pass
            content = self._placeholder_svg(
                title="Cloud Mask preview unavailable",
                subtitle="Metadata and playback remain available even though the gridded preview could not be rendered for this frame.",
                accent="#9add73",
            ).encode("utf-8")
            return self._store_binary(cache_key, content, "image/svg+xml")

    def get_cth_sequence(
        self,
        *,
        scope: str,
        count: int,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        latest: bool = True,
        aggregation: str = "raw_frame",
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> SourceSequenceResponse:
        normalized_scope = self._normalized_choice(scope, {"germany", "globe"}, "germany")
        if settings.catalog_mode != "live":
            return self._demo_cth_sequence(normalized_scope, selected_coordinate=selected_coordinate)

        window = self._resolve_window(
            date_from=date_from,
            date_to=date_to,
            latest=latest,
            default_lookback=timedelta(hours=18),
        )
        records, sampling_note = self._sequence_records(
            source=CTH_SOURCE,
            start=window.start,
            end=window.end,
            count=count,
            cadence_minutes=15,
            latest=window.latest,
        )
        interpretation = self._cth_interpretation()
        frames = [
            self._build_sequence_frame(
                index=index,
                record=record,
                preview_url=self._cth_frame_path(record.product_id, normalized_scope),
                interpretation=interpretation,
                source_collection_id=CTH_SOURCE.collection_id,
                render_pipeline_id="cth-physical-field-live",
                scope=normalized_scope,
                field_name="cloud_top_height",
                units="m",
                render_type="physical_field_visual",
                color_scale_name="cth-height-ramp",
                selected_coordinate=selected_coordinate,
            )
            for index, record in enumerate(records)
        ]
        default_frame_index = max(len(frames) - 1, 0) if frames else 0
        active_frame = frames[default_frame_index] if frames else None
        active_summary, summary_error = (
            self._safe_cth_summary(records[default_frame_index], normalized_scope)
            if frames
            else (None, None)
        )
        availability = AvailabilityNote(
            state=(
                AvailabilityState.READY
                if frames and summary_error is None
                else (AvailabilityState.LIMITED if frames else AvailabilityState.UNAVAILABLE)
            ),
            title=(
                "CTH ready"
                if frames and summary_error is None
                else ("CTH partially available" if frames else "CTH frames unavailable")
            ),
            body=(
                "Cloud-top height playback is decoded from the native MSG CTH payload and suitable for side-by-side interpretation."
                if frames and summary_error is None
                else (
                    "CTH frames are available, but the active-frame summary decode failed. Playback stays available with reduced stats while the backend falls back to image-first rendering."
                    if frames
                    else "No recent CTH products were returned for the active selection."
                )
            ),
        )
        return SourceSequenceResponse(
            page_id="cth",
            title="Cloud Top Height",
            summary="Physical cloud-state context from MSG Cloud Top Height, rendered as a gridded companion to the imagery-driven views.",
            source_name="MSG Cloud Top Height",
            source_mode="cth",
            mode_requested="cth",
            mode_resolved="cth",
            scope=normalized_scope,
            cadence_label="15-minute cloud-top playback",
            coverage_label="Germany preset" if normalized_scope == "germany" else "Full-disc cloud-top context",
            default_frame_index=default_frame_index,
            timestamps=[frame.frame_timestamp_utc or frame.timestamp for frame in frames],
            selected_timestamp_utc=active_frame.selected_timestamp_utc if active_frame else window.end,
            product_timestamp_utc=active_frame.product_timestamp_utc if active_frame else window.end,
            label_timestamp_utc=active_frame.label_timestamp_utc if active_frame else window.end,
            is_exact_match=active_frame.is_exact_match if active_frame else True,
            nearest_match_reason=active_frame.nearest_match_reason if active_frame else None,
            availability=availability,
            availability_state=availability.state,
            availability_reason=availability.body,
            interpretation=interpretation,
            support_note="The live viewer keeps the validated MSG CTH source and now renders the GRIB cloud-top-height field directly with fixed low-to-high height guidance.",
            quiet_note=self._compose_notes(
                self._window_note(window, count),
                sampling_note,
                "Broad CTH windows can be sampled or capped to keep playback responsive."
                if aggregation == "sampled"
                else None,
                "Low, mid, and high cloud-top zones are summarized from the active frame so the page reads like a physical field instead of a pseudo-image.",
                (
                    "The active CTH summary could not be decoded for this request, so the viewer remains available with reduced stats."
                    if summary_error
                    else None
                ),
            ),
            stats=[
                *self._cth_stats(normalized_scope, active_summary),
                ViewerStat(label="Frames", value=str(len(frames))),
                ViewerStat(label="Collection", value=CTH_SOURCE.collection_id),
                ViewerStat(label="Format", value="GRIB-2 decoded server-side"),
            ],
            legend=self._cth_legend(),
            frames=frames,
            selected_coordinate=self._selected_coordinate_model(selected_coordinate),
            **self._frame_viewer_metadata(
                scope=normalized_scope,
                preview_bbox=active_frame.preview_bbox if active_frame else None,
                selected_coordinate=selected_coordinate,
            ),
        )

    def get_cth_frame(self, *, product_id: str, scope: str) -> tuple[bytes, str]:
        normalized_scope = self._normalized_choice(scope, {"germany", "globe"}, "germany")
        if settings.catalog_mode != "live":
            return live_catalog_service.get_preview(product_id, family=DataFamily.CLOUD_TOP)

        cache_key = f"cth:v2:{product_id}:{normalized_scope}"
        cached = self._cached_binary(cache_key)
        if cached:
            return cached

        try:
            record = live_catalog_service._resolve_product(product_id)
            content = self._render_cth_frame(record, normalized_scope)
            return self._store_binary(cache_key, content, "image/png")
        except Exception:
            try:
                content = self._encode_png_image(CTH_GRIB_RENDERER.render_cached_product(product_id, scope=normalized_scope))
                return self._store_binary(cache_key, content, "image/png")
            except Exception:
                pass
            content = self._placeholder_svg(
                title="CTH preview unavailable",
                subtitle="The live metadata is still available, but the gridded cloud-top preview did not render for this request.",
                accent="#f0aa73",
            ).encode("utf-8")
            return self._store_binary(cache_key, content, "image/svg+xml")

    def get_sarah_map(
        self,
        *,
        site_id: str,
        spatial_mode: str,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        latest: bool = True,
        frame_timestamp: datetime | None = None,
        variable: str = "sis",
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> SarahMapResponse:
        query_context = self._sarah_query_context(
            site_id=site_id,
            spatial_mode=spatial_mode,
            date_from=date_from,
            date_to=date_to,
            latest=latest,
            selected_timestamp=frame_timestamp,
            variable=variable,
            default_lookback=timedelta(days=7),
            selected_coordinate=selected_coordinate,
        )
        if settings.catalog_mode != "live":
            return self._demo_sarah_map(
                query_context.site_id,
                query_context.map_mode,
                selected_coordinate=query_context.selected_coordinate,
            )

        desired_time = query_context.selected_timestamp if query_context.selected_timestamp else (None if query_context.latest_mode else query_context.end)
        records = self._search_sarah_records(query_context.start, query_context.end)
        record = (
            records[-1]
            if records and desired_time is None
            else (min(records, key=lambda item: abs((item.sensing_start - desired_time).total_seconds())) if records else None)
        )
        interpretation = self._sarah_map_interpretation()
        if record is None:
            return SarahMapResponse(
                page_id="sarah",
                title="SARAH-3 radiation map",
                summary="Surface incoming shortwave radiation map view with synchronized site context.",
                site_presets=self._sarah_site_presets(query_context.selected_coordinate),
                selected_site=query_context.site_id,
                region_mode=query_context.map_mode,
                spatial_mode=query_context.map_mode,
                variable="sis",
                units="W m-2",
                available_timestamps=[],
                selected_time=None,
                selected_timestamp_utc=query_context.selected_timestamp or query_context.end,
                product_timestamp_utc=query_context.selected_timestamp or query_context.end,
                label_timestamp_utc=query_context.selected_timestamp or query_context.end,
                is_exact_match=True,
                nearest_match_reason=None,
                selected_product_id=None,
                product_id=None,
                preview_url=None,
                map_frame_url=None,
                availability=AvailabilityNote(
                    state=AvailabilityState.UNAVAILABLE,
                    title="No SARAH-3 SIS product available",
                    body="The backend could not find a nearby SARAH-3 SIS product for the requested time window.",
                ),
                interpretation=interpretation,
                support_note=None,
                quiet_note=self._window_note(query_context.resolved_window, 12),
                stats=[
                    ViewerStat(label="Site", value=query_context.site_label),
                    ViewerStat(label="Mode", value=query_context.map_mode.title()),
                ],
                legend=self._sarah_legend(),
                time_options=[],
                selected_coordinate=self._selected_coordinate_model(query_context.selected_coordinate),
                **self._sarah_map_viewer_metadata(
                    query_context.map_mode,
                    map_bbox=query_context.map_bbox,
                    selected_coordinate=query_context.selected_coordinate,
                ),
            )

        fallback_timestamp = desired_time or record.sensing_start.astimezone(UTC)
        try:
            with self._open_sarah_dataset(record) as dataset:
                variable_name, lat_name, lon_name = self._sarah_layout(dataset)
                data_array = dataset[variable_name]
                default_time_note = None
                if "time" in data_array.dims:
                    available_timestamps = self._dataset_times(data_array["time"].values)
                    if desired_time is not None:
                        product_timestamp = self._nearest_dataset_time(data_array["time"].values, desired_time)
                        selected_timestamp = desired_time
                    elif (query_context.resolved_window.end - query_context.resolved_window.start) >= timedelta(hours=12):
                        product_timestamp = self._default_sarah_time(data_array)
                        selected_timestamp = product_timestamp
                        default_time_note = "The default map frame is anchored to the strongest daylight SIS timestep in the selected SARAH product."
                    else:
                        product_timestamp = available_timestamps[-1]
                        selected_timestamp = product_timestamp
                    time_options = [
                        SarahTimeOption(label=option.strftime("%d %b %Y %H:%M UTC"), timestamp=option)
                        for option in available_timestamps
                    ]
                else:
                    available_timestamps = [record.sensing_start]
                    product_timestamp = record.sensing_start
                    selected_timestamp = desired_time or product_timestamp
                    time_options = [
                        SarahTimeOption(
                            label=product_timestamp.strftime("%d %b %Y %H:%M UTC"),
                            timestamp=product_timestamp,
                        )
                    ]

                frame_slice = (
                    data_array.sel(time=np.datetime64(product_timestamp.replace(tzinfo=None)), method="nearest")
                    if "time" in data_array.dims
                    else data_array
                )
                site_slice = frame_slice.sel(
                    {lat_name: query_context.site_latitude, lon_name: query_context.site_longitude},
                    method="nearest",
                )
                site_value = float(np.asarray(site_slice.values).reshape(-1)[0])
                finite_values = np.asarray(frame_slice.values, dtype=float)
                finite_values = finite_values[np.isfinite(finite_values)]
                map_mean = float(np.nanmean(finite_values)) if finite_values.size else None
                map_max = float(np.nanmax(finite_values)) if finite_values.size else None
                preview_bbox = query_context.map_bbox or self._bbox_from_coordinate_values(
                    np.asarray(dataset[lat_name].values, dtype=float),
                    np.asarray(dataset[lon_name].values, dtype=float),
                )
        except Exception as exc:
            logger.warning(
                "sarah_map_dataset_failed product_id=%s mode=%s error=%s",
                record.product_id,
                query_context.map_mode,
                exc,
            )
            return self._limited_sarah_map_response(
                query_context=query_context,
                record=record,
                interpretation=interpretation,
                preview_timestamp=fallback_timestamp,
                reason=str(exc),
            )

        is_exact_match = abs((product_timestamp - selected_timestamp).total_seconds()) < 1 if selected_timestamp else True
        nearest_match_reason = None
        if not is_exact_match:
            nearest_match_reason = "Nearest available SIS timestep in the selected SARAH product."

        preview_url = self._sarah_map_preview_path(
            record.product_id,
            query_context.map_mode,
            query_context.site_id,
            product_timestamp,
            selected_coordinate=query_context.selected_coordinate,
        )
        variable_note = None
        if query_context.variable != "sis":
            variable_note = "SIS is the currently stabilized live SARAH variable. Other variables remain future-safe but are not active yet."

        return SarahMapResponse(
            page_id="sarah",
            title="SARAH-3 SIS viewer",
            summary="Surface incoming shortwave radiation map with synchronized site extraction and scope-aware coverage.",
            site_presets=self._sarah_site_presets(query_context.selected_coordinate),
            selected_site=query_context.site_id,
            region_mode=query_context.map_mode,
            spatial_mode=query_context.map_mode,
            variable="sis",
            units="W m-2",
            available_timestamps=available_timestamps,
            selected_time=selected_timestamp,
            selected_timestamp_utc=selected_timestamp,
            product_timestamp_utc=product_timestamp,
            label_timestamp_utc=product_timestamp,
            is_exact_match=is_exact_match,
            nearest_match_reason=nearest_match_reason,
            selected_product_id=record.product_id,
            product_id=record.product_id,
            preview_url=preview_url,
            map_frame_url=preview_url,
            availability=AvailabilityNote(
                state=AvailabilityState.READY,
                title="SARAH-3 map ready",
                body="The selected map comes from a live SIS product and stays synchronized with the site time-series workflow.",
            ),
            interpretation=interpretation,
            support_note="The live SARAH page currently focuses on SIS, which was the validated Source 4 target in the workflow analysis.",
            quiet_note=self._compose_notes(
                self._window_note(query_context.resolved_window, 12),
                variable_note,
                default_time_note,
                None if is_exact_match else nearest_match_reason,
                "SARAH is a satellite-derived grid truth. It is excellent for radiation context, but it is not identical to a local pyranometer trace.",
            ),
            stats=[
                ViewerStat(label="Site preset", value=query_context.site_label),
                ViewerStat(label="Map mode", value=query_context.map_mode.title()),
                ViewerStat(label="Site SIS", value=f"{site_value:.0f} W m-2"),
                ViewerStat(label="Map mean", value=f"{map_mean:.0f} W m-2" if map_mean is not None else "n/a"),
                ViewerStat(label="Map max", value=f"{map_max:.0f} W m-2" if map_max is not None else "n/a"),
                ViewerStat(label="Collection", value=SARAH_SOURCE.collection_id),
            ],
            legend=self._sarah_legend(),
            time_options=time_options,
            selected_coordinate=self._selected_coordinate_model(query_context.selected_coordinate),
            **self._sarah_map_viewer_metadata(
                query_context.map_mode,
                map_bbox=query_context.map_bbox,
                preview_bbox=preview_bbox,
                selected_coordinate=query_context.selected_coordinate,
            ),
        )

    def get_sarah_map_preview(
        self,
        *,
        product_id: str,
        spatial_mode: str,
        site_id: str,
        timestamp: datetime,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> tuple[bytes, str]:
        normalized_mode = self._normalized_choice(spatial_mode, {"site", "germany", "broader", "globe"}, "site")
        normalized_site = self._site_for_request(site_id, selected_coordinate)
        if settings.catalog_mode != "live":
            return live_catalog_service.get_preview(product_id, family=DataFamily.SARAH3)

        cache_key = f"sarah-map:{product_id}:{normalized_mode}:{normalized_site.id}:{timestamp.isoformat()}"
        cached = self._cached_binary(cache_key)
        if cached:
            return cached

        try:
            record = self._resolve_sarah_record(product_id)
            content = self._render_sarah_map(
                record,
                normalized_mode,
                normalized_site.id,
                timestamp,
                selected_coordinate=selected_coordinate,
            )
            return self._store_binary(cache_key, content, "image/png")
        except Exception as exc:
            logger.warning(
                "sarah_map_preview_failed product_id=%s mode=%s error=%s",
                product_id,
                normalized_mode,
                exc,
            )
            self._invalidate_sarah_runtime_caches(product_id=product_id)
            content = self._placeholder_svg(
                title="SARAH map unavailable",
                subtitle="The live dataset could not be rendered into a map for this request. The page remains usable in map-only fallback mode.",
                accent="#f4ce6f",
            ).encode("utf-8")
            return content, "image/svg+xml"

    def get_sarah_timeseries(
        self,
        *,
        site_id: str,
        start: datetime | None = None,
        end: datetime | None = None,
        variable: str = "sis",
        selected_timestamp: datetime | None = None,
        spatial_mode: str | None = None,
        latest_mode: bool | None = None,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> SarahTimeseriesResponse:
        end_time = (end or datetime.now(UTC)).astimezone(UTC)
        start_time = (start or (end_time - timedelta(days=3))).astimezone(UTC)
        if start_time >= end_time:
            start_time = end_time - timedelta(days=1)
        query_context = self._sarah_query_context(
            site_id=site_id,
            spatial_mode=spatial_mode or "site",
            date_from=start_time,
            date_to=end_time,
            latest=bool(latest_mode) if latest_mode is not None else False,
            selected_timestamp=selected_timestamp,
            variable=variable,
            default_lookback=end_time - start_time,
            selected_coordinate=selected_coordinate,
        )
        selected_time = query_context.selected_timestamp

        if settings.catalog_mode != "live":
            return self._demo_sarah_timeseries(
                query_context.site_id,
                query_context.start,
                query_context.end,
                selected_coordinate=query_context.selected_coordinate,
            )

        interpretation = self._sarah_timeseries_interpretation()
        series_cache_key = self._sarah_window_series_cache_key(
            site_id=query_context.site_id,
            spatial_mode=query_context.map_mode,
            start=query_context.start,
            end=query_context.end,
            variable=query_context.variable,
        )
        cached_points = self._cached_sarah_window_series(series_cache_key)
        if cached_points is not None:
            points = cached_points
        else:
            records = self._search_sarah_records(query_context.start, query_context.end)
            points = self._extract_sarah_site_series(
                records,
                query_context.site_id,
                query_context.start,
                query_context.end,
                selected_coordinate=query_context.selected_coordinate,
            )
            self._store_sarah_window_series(series_cache_key, points)

        if not points:
            return SarahTimeseriesResponse(
                page_id="sarah",
                title="SARAH-3 SIS timeseries",
                summary="Nearest-grid-cell site extraction over the requested time window.",
                units="W m-2",
                selected_site=query_context.site_id,
                site_id=query_context.site_id,
                site_presets=self._sarah_site_presets(query_context.selected_coordinate),
                start_time=query_context.start,
                end_time=query_context.end,
                variable="sis",
                timestamps=[],
                nearest_map_timestamps=[],
                selected_timestamp_utc=selected_time or query_context.end,
                product_timestamp_utc=selected_time or query_context.end,
                label_timestamp_utc=selected_time or query_context.end,
                is_exact_match=True,
                nearest_match_reason=None,
                availability=AvailabilityNote(
                    state=AvailabilityState.UNAVAILABLE,
                    title="No SARAH-3 site series available",
                    body="The backend did not find a SARAH-3 SIS file that overlaps the requested site window.",
                ),
                interpretation=interpretation,
                support_note=f"The site series stays pinned to {query_context.site_label} while the map mode remains {query_context.map_mode.title()}.",
                stats=[
                    ViewerStat(label="Site", value=query_context.site_label),
                    ViewerStat(label="Map mode", value=query_context.map_mode.title()),
                    ViewerStat(label="Samples", value="0"),
                ],
                points=[],
                series=[],
                values=[],
                series_values=[],
                series_start_utc=query_context.start,
                series_end_utc=query_context.end,
                available_timestamps=[],
                nearest_map_timestamp_utc=None,
                selected_series_timestamp_utc=None,
                match_type="exact",
                match_offset_minutes=0,
                selected_coordinate=self._selected_coordinate_model(query_context.selected_coordinate),
            )

        fallback_selected_time = selected_time or (points[-1].timestamp if points else query_context.end)
        selected_point = self._nearest_series_point(points, fallback_selected_time) if points else None
        label_time = selected_point.timestamp if selected_point else fallback_selected_time
        match_type, match_offset_minutes, sync_reason = self._match_metadata(
            fallback_selected_time,
            label_time,
            kind="SARAH site-series sample",
        )
        availability = AvailabilityNote(
            state=AvailabilityState.READY if points else AvailabilityState.LIMITED,
            title="Site series ready" if points else "Map-only fallback",
            body=(
                "The chart is built from the nearest SARAH-3 SIS grid cell across multiple instantaneous files."
                if points
                else "A site series could not be extracted for the requested window, so the page should fall back to the synchronized map view."
            ),
        )
        peak_value = max((point.value for point in points), default=0.0)
        mean_value = sum(point.value for point in points) / len(points) if points else 0.0

        return SarahTimeseriesResponse(
            page_id="sarah",
            title="SARAH-3 SIS timeseries",
            summary="Nearest-grid-cell site extraction over the requested time window, driven by the same query context as the active SARAH map.",
            units="W m-2",
            selected_site=query_context.site_id,
            site_id=query_context.site_id,
            site_presets=self._sarah_site_presets(query_context.selected_coordinate),
            start_time=query_context.start,
            end_time=query_context.end,
            variable="sis",
            timestamps=[point.timestamp for point in points],
            nearest_map_timestamps=[point.nearest_map_timestamp_utc or point.timestamp for point in points],
            selected_timestamp_utc=fallback_selected_time,
            product_timestamp_utc=label_time,
            label_timestamp_utc=label_time,
            is_exact_match=match_type == "exact",
            nearest_match_reason=(
                self._compose_notes(
                    sync_reason,
                    (
                        "SIS is the currently stabilized live SARAH variable. Other variables remain future-safe but are not active yet."
                        if query_context.variable not in {"", "sis"}
                        else None
                    ),
                )
            ),
            availability=availability,
            interpretation=interpretation,
            support_note=(
                f"Daily humps track the solar cycle, while depressed or irregular peaks usually indicate stronger cloud impact. "
                f"The chart stays synchronized to the active {query_context.map_mode.title()} map context."
            ),
            stats=[
                ViewerStat(label="Site", value=query_context.site_label),
                ViewerStat(label="Map mode", value=query_context.map_mode.title()),
                ViewerStat(label="Samples", value=str(len(points))),
                ViewerStat(label="Peak SIS", value=f"{peak_value:.0f} W m-2"),
                ViewerStat(label="Mean SIS", value=f"{mean_value:.0f} W m-2"),
            ],
            points=points,
            series=points,
            values=[point.value for point in points],
            series_values=[point.value for point in points],
            series_start_utc=query_context.start,
            series_end_utc=query_context.end,
            available_timestamps=[point.timestamp for point in points],
            nearest_map_timestamp_utc=selected_point.timestamp if selected_point else None,
            selected_series_timestamp_utc=selected_point.timestamp if selected_point else None,
            match_type=match_type,
            match_offset_minutes=match_offset_minutes,
            selected_coordinate=self._selected_coordinate_model(query_context.selected_coordinate),
        )

    def get_workbench_compare(
        self,
        *,
        compare_mode: str,
        scope: str,
        raw_view_type: str,
        anchor_timestamp: datetime,
        anchor_product_id: str | None = None,
        site_id: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        series_date_from: datetime | None = None,
        series_date_to: datetime | None = None,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> WorkbenchCompareResponse:
        request_started = perf_counter()
        normalized_mode = self._normalized_choice(compare_mode, {"cloud_mask", "cloud_top", "sarah3"}, "cloud_mask")
        normalized_scope = self._normalized_choice(scope, {"germany", "globe"}, "germany")
        normalized_view = self._normalized_choice(raw_view_type, {"natural", "ir", "wv", "hrv"}, "natural")
        normalized_site = self._site_for_request(site_id or "buttenwiesen", selected_coordinate)
        anchor_time = anchor_timestamp.astimezone(UTC)

        anchor_record = self._resolve_anchor_seviri_record(
            product_id=anchor_product_id,
            timestamp=anchor_time,
            scope=normalized_scope,
        )
        anchor_interpretation = self._seviri_interpretation(normalized_view)
        anchor_timestamp_actual = anchor_record.sensing_time.astimezone(UTC)
        anchor_match_type, anchor_offset_minutes, anchor_reason = self._match_metadata(
            anchor_time,
            anchor_timestamp_actual,
            kind="SEVIRI anchor frame",
        )
        anchor_frame = self._aligned_sequence_frame(
            record=anchor_record,
            preview_url=self._seviri_frame_path(anchor_record.product_id, normalized_view, normalized_scope),
            interpretation=anchor_interpretation,
            source_collection_id=anchor_record.source.collection_id,
            render_pipeline_id=SEVIRI_RENDERERS[normalized_view].pipeline_id_for_scope(normalized_scope),
            selected_timestamp=anchor_time,
            matched_timestamp=anchor_timestamp_actual,
            match_type=anchor_match_type,
            match_offset_minutes=anchor_offset_minutes,
            nearest_match_reason=anchor_reason,
            view_type=normalized_view,
            scope=normalized_scope,
            selected_coordinate=selected_coordinate,
        )

        if normalized_mode == "cloud_mask":
            compared = self._resolve_aligned_record(
                source=CLOUD_MASK_SOURCE,
                target_time=anchor_time,
                tolerance=timedelta(hours=3),
            )
            use_real_compare = self._should_use_real_compare(compared, compare_mode=normalized_mode)
            if use_real_compare and compared and not self._real_compare_preview_ready(
                compare_mode=normalized_mode,
                product_id=compared.record.product_id,
                scope=normalized_scope,
            ):
                use_real_compare = False
            inferred = None
            inferred_error = None
            try:
                inferred = self._generate_workbench_prediction(
                    compare_mode=normalized_mode,
                    anchor_record=anchor_record,
                    anchor_timestamp=anchor_time,
                    scope=normalized_scope,
                    raw_view_type=normalized_view,
                    site=normalized_site,
                    nearest_candidate=compared,
                    selected_coordinate=selected_coordinate,
                )
            except Exception as exc:
                inferred_error = exc
                logger.warning(
                    "workbench_prediction_failed compare_mode=%s anchor_product_id=%s scope=%s error=%s",
                    normalized_mode,
                    anchor_record.product_id,
                    normalized_scope,
                    exc,
                )
            if not use_real_compare and inferred is None:
                return self._workbench_unavailable_response(
                    compare_mode=normalized_mode,
                    anchor_time=anchor_time,
                    anchor_frame=anchor_frame,
                    scope=normalized_scope,
                    raw_view_type=normalized_view,
                    site_label=normalized_site.label,
                    body=f"Cloud Mask was unavailable near the selected anchor frame and the generated fallback could not be produced: {inferred_error}",
                    selected_coordinate=selected_coordinate,
                )
            interpretation = self._cloud_interpretation("mask")
            summary, _summary_error = (
                self._safe_cloud_mask_summary(compared.record, normalized_scope)
                if compared and use_real_compare
                else (None, None)
            )
            official_frame = (
                self._aligned_sequence_frame(
                    record=compared.record,
                    preview_url=self._cloud_frame_path(compared.record.product_id, "mask", normalized_scope),
                    interpretation=interpretation,
                    source_collection_id=CLOUD_MASK_SOURCE.collection_id,
                    render_pipeline_id="cloud-mask-discrete-live",
                    selected_timestamp=anchor_time,
                    matched_timestamp=compared.timestamp,
                    match_type=compared.match_type,
                    match_offset_minutes=compared.match_offset_minutes,
                    nearest_match_reason=compared.nearest_match_reason,
                    scope=normalized_scope,
                    field_name="cloud_mask",
                    render_type="class_grid",
                    color_scale_name="cloud-mask-discrete",
                    selected_coordinate=selected_coordinate,
                )
                if compared and use_real_compare
                else None
            )
            response = self._build_workbench_dual_response(
                compare_mode=normalized_mode,
                source_name="Cloud Mask",
                anchor_time=anchor_time,
                anchor_frame=anchor_frame,
                scope=normalized_scope,
                raw_view_type=normalized_view,
                site_label=normalized_site.label,
                compared=compared if use_real_compare else None,
                official_frame=official_frame,
                inferred=inferred,
                official_legend=self._cloud_legend("mask"),
                official_stats=[
                    ViewerStat(label="Compared layer", value="Cloud Mask"),
                    ViewerStat(
                        label="Provenance",
                        value=(
                            "Real source"
                            if compared and compared.match_type == "exact"
                            else ("Nearest real source" if compared else "Unavailable")
                        ),
                    ),
                    ViewerStat(
                        label="Match",
                        value=(
                            "Exact"
                            if compared and compared.match_type == "exact"
                            else ("Nearest" if compared else "Unavailable")
                        ),
                    ),
                    ViewerStat(
                        label="Offset",
                        value=f"{compared.match_offset_minutes} min" if compared else "n/a",
                        help="Difference between the selected raw SEVIRI time and the aligned comparison frame.",
                    ),
                    *self._cloud_mask_stats(normalized_scope, summary),
                ],
                official_summary="Cloud Mask is aligned against the selected SEVIRI frame so the raw texture can be read against a discrete cloud/no-cloud structure layer.",
                unavailable_summary="No Cloud Mask product was found near the selected SEVIRI anchor frame.",
                units=None,
                prediction_failure_reason=(
                    f"The generated Cloud Mask panel could not be produced for this anchor: {inferred_error}"
                    if inferred is None and inferred_error is not None
                    else None
                ),
                request_started=request_started,
                selected_coordinate=selected_coordinate,
            )
            return response

        if normalized_mode == "cloud_top":
            compared = self._resolve_aligned_record(
                source=CTH_SOURCE,
                target_time=anchor_time,
                tolerance=timedelta(hours=3),
            )
            use_real_compare = self._should_use_real_compare(compared, compare_mode=normalized_mode)
            if use_real_compare and compared and not self._real_compare_preview_ready(
                compare_mode=normalized_mode,
                product_id=compared.record.product_id,
                scope=normalized_scope,
            ):
                use_real_compare = False
            inferred = None
            inferred_error = None
            try:
                inferred = self._generate_workbench_prediction(
                    compare_mode=normalized_mode,
                    anchor_record=anchor_record,
                    anchor_timestamp=anchor_time,
                    scope=normalized_scope,
                    raw_view_type=normalized_view,
                    site=normalized_site,
                    nearest_candidate=compared,
                    selected_coordinate=selected_coordinate,
                )
            except Exception as exc:
                inferred_error = exc
                logger.warning(
                    "workbench_prediction_failed compare_mode=%s anchor_product_id=%s scope=%s error=%s",
                    normalized_mode,
                    anchor_record.product_id,
                    normalized_scope,
                    exc,
                )
            if not use_real_compare and inferred is None:
                return self._workbench_unavailable_response(
                    compare_mode=normalized_mode,
                    anchor_time=anchor_time,
                    anchor_frame=anchor_frame,
                    scope=normalized_scope,
                    raw_view_type=normalized_view,
                    site_label=normalized_site.label,
                    body=f"Cloud Top Height was unavailable near the selected anchor frame and the generated fallback could not be produced: {inferred_error}",
                    selected_coordinate=selected_coordinate,
                )
            interpretation = self._cth_interpretation()
            summary, _summary_error = (
                self._safe_cth_summary(compared.record, normalized_scope)
                if compared and use_real_compare
                else (None, None)
            )
            official_frame = (
                self._aligned_sequence_frame(
                    record=compared.record,
                    preview_url=self._cth_frame_path(compared.record.product_id, normalized_scope),
                    interpretation=interpretation,
                    source_collection_id=CTH_SOURCE.collection_id,
                    render_pipeline_id="cth-physical-field-live",
                    selected_timestamp=anchor_time,
                    matched_timestamp=compared.timestamp,
                    match_type=compared.match_type,
                    match_offset_minutes=compared.match_offset_minutes,
                    nearest_match_reason=compared.nearest_match_reason,
                    scope=normalized_scope,
                    field_name="cloud_top_height",
                    units="m",
                    render_type="physical_field_visual",
                    color_scale_name="cth-height-ramp",
                    selected_coordinate=selected_coordinate,
                )
                if compared and use_real_compare
                else None
            )
            response = self._build_workbench_dual_response(
                compare_mode=normalized_mode,
                source_name="Cloud Top Height",
                anchor_time=anchor_time,
                anchor_frame=anchor_frame,
                scope=normalized_scope,
                raw_view_type=normalized_view,
                site_label=normalized_site.label,
                compared=compared if use_real_compare else None,
                official_frame=official_frame,
                inferred=inferred,
                official_legend=self._cth_legend(),
                official_stats=[
                    ViewerStat(label="Compared layer", value="Cloud Top Height"),
                    ViewerStat(
                        label="Provenance",
                        value=(
                            "Real source"
                            if compared and compared.match_type == "exact"
                            else ("Nearest real source" if compared else "Unavailable")
                        ),
                    ),
                    ViewerStat(
                        label="Match",
                        value=(
                            "Exact"
                            if compared and compared.match_type == "exact"
                            else ("Nearest" if compared else "Unavailable")
                        ),
                    ),
                    ViewerStat(
                        label="Offset",
                        value=f"{compared.match_offset_minutes} min" if compared else "n/a",
                        help="Difference between the selected raw SEVIRI time and the aligned comparison frame.",
                    ),
                    *self._cth_stats(normalized_scope, summary),
                ],
                official_summary="Cloud Top Height is aligned against the selected SEVIRI frame so the cloud scene can be read as a physical low-to-high field instead of texture alone.",
                unavailable_summary="No CTH product was found near the selected SEVIRI anchor frame.",
                units="m",
                prediction_failure_reason=(
                    f"The generated Cloud Top Height panel could not be produced for this anchor: {inferred_error}"
                    if inferred is None and inferred_error is not None
                    else None
                ),
                request_started=request_started,
                selected_coordinate=selected_coordinate,
            )
            return response

        series_start = (series_date_from or date_from or (anchor_time - timedelta(days=7))).astimezone(UTC)
        series_end = (series_date_to or date_to or anchor_time).astimezone(UTC)
        if series_end <= series_start:
            series_end = series_start + timedelta(days=1)
        try:
            _, inferred = self._infer_compare_artifacts(
                compare_mode=normalized_mode,
                anchor_record=anchor_record,
                anchor_timestamp=anchor_time,
                scope=normalized_scope,
                raw_view_type=normalized_view,
                site=normalized_site,
                nearest_candidate=None,
                series_start=series_start,
                series_end=series_end,
                selected_coordinate=selected_coordinate,
            )
        except Exception as exc:
            return self._workbench_unavailable_response(
                compare_mode=normalized_mode,
                anchor_time=anchor_time,
                anchor_frame=anchor_frame,
                scope=normalized_scope,
                raw_view_type=normalized_view,
                site_label=normalized_site.label,
                body=f"SARAH context was unavailable near the selected anchor frame and the fast fallback could not be produced: {exc}",
                selected_coordinate=selected_coordinate,
            )

        self._store_binary(
            self._workbench_generated_preview_cache_key(
                compare_mode=normalized_mode,
                anchor_product_id=anchor_record.product_id,
                anchor_timestamp=anchor_time,
                scope=normalized_scope,
                raw_view_type=normalized_view,
                site_id=normalized_site.id,
            ),
            inferred.preview_content,
            "image/png",
        )
        response = WorkbenchCompareResponse(
            anchor_source="MSG/SEVIRI",
            anchor_timestamp_utc=anchor_time,
            anchor_scope=normalized_scope,
            anchor_region=normalized_scope.title(),
            anchor_view_type=normalized_view,
            compared_source="SARAH-3 SIS",
            compared_timestamp_utc=anchor_time,
            official_timestamp_utc=None,
            predicted_timestamp_utc=anchor_time,
            resolution_mode="generated",
            provenance_mode="generated_proxy",
            match_type="generated",
            match_offset_minutes=0,
            source_lag_minutes=0,
            benchmark_lag_minutes=None,
            generation_method=inferred.generation_method,
            generation_backend=inferred.generation_backend,
            generation_latency_ms=inferred.generation_latency_ms,
            official_status="pending",
            model_confidence=inferred.model_confidence,
            model_version=inferred.model_version,
            anchor_frame_url=anchor_frame.preview_url,
            compared_frame_url=inferred.frame.preview_url,
            predicted_frame_url=inferred.frame.preview_url,
            anchor_frame=anchor_frame,
            compared_frame=inferred.frame,
            official_frame=None,
            predicted_frame=inferred.frame,
            compare_summary="The workbench is showing a fast SARAH nowcast immediately. The official SARAH benchmark is loaded separately so the predicted panel does not wait on delayed NetCDF retrieval.",
            interpretation_cards=self._workbench_interpretation_cards(
                compare_mode=normalized_mode,
                raw_view_type=normalized_view,
                scope=normalized_scope,
                match_type="generated",
                nearest_match_reason=inferred.provenance_note,
                site_label=normalized_site.label,
            ),
            provenance_note=inferred.provenance_note,
            official_provenance_note=None,
            predicted_provenance_note=inferred.provenance_note,
            availability=AvailabilityNote(
                state=AvailabilityState.READY,
                title="Predicted nowcast ready",
                body="The fast SARAH comparison is ready. The official benchmark can load independently without blocking the predicted panel.",
            ),
            legend=inferred.legend,
            predicted_legend=inferred.legend,
            stats=[
                ViewerStat(label="Compared layer", value="SARAH-3 SIS"),
                ViewerStat(label="Reference site", value=normalized_site.label),
                ViewerStat(label="Primary panel", value="Predicted nowcast"),
                ViewerStat(label="Official benchmark", value="Pending"),
                *inferred.stats[:4],
            ],
            site_presets=self._sarah_site_presets(selected_coordinate),
            site_series=inferred.site_series,
            official_site_series=[],
            predicted_site_series=inferred.site_series,
            selected_series_timestamp_utc=inferred.selected_series_timestamp_utc,
            nearest_series_timestamp_utc=inferred.nearest_series_timestamp_utc,
            official_selected_series_timestamp_utc=None,
            official_nearest_series_timestamp_utc=None,
            predicted_selected_series_timestamp_utc=inferred.selected_series_timestamp_utc,
            predicted_nearest_series_timestamp_utc=inferred.nearest_series_timestamp_utc,
            units=inferred.units,
            selected_coordinate=self._selected_coordinate_model(selected_coordinate),
        )
        logger.info(
            "workbench_compare_decision compare_mode=%s anchor_product_id=%s match_type=%s generation_backend=%s official_ready=%s predicted_ready=%s latency_ms=%d",
            normalized_mode,
            response.anchor_frame.product_id,
            response.match_type,
            response.generation_backend or "generated_unavailable",
            False,
            bool(response.predicted_frame_url),
            int(round((perf_counter() - request_started) * 1000)),
        )
        return response

    def get_workbench_compare_benchmark(
        self,
        *,
        compare_mode: str,
        scope: str,
        raw_view_type: str,
        anchor_timestamp: datetime,
        anchor_product_id: str | None = None,
        site_id: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        series_date_from: datetime | None = None,
        series_date_to: datetime | None = None,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> WorkbenchCompareResponse:
        normalized_mode = self._normalized_choice(compare_mode, {"cloud_mask", "cloud_top", "sarah3"}, "cloud_mask")
        if normalized_mode != "sarah3":
            return self.get_workbench_compare(
                compare_mode=compare_mode,
                scope=scope,
                raw_view_type=raw_view_type,
                anchor_timestamp=anchor_timestamp,
                anchor_product_id=anchor_product_id,
                site_id=site_id,
                date_from=date_from,
                date_to=date_to,
                series_date_from=series_date_from,
                series_date_to=series_date_to,
                selected_coordinate=selected_coordinate,
            )

        normalized_scope = self._normalized_choice(scope, {"germany", "globe"}, "germany")
        normalized_view = self._normalized_choice(raw_view_type, {"natural", "ir", "wv", "hrv"}, "natural")
        normalized_site = self._site_for_request(site_id or "buttenwiesen", selected_coordinate)
        anchor_time = anchor_timestamp.astimezone(UTC)

        anchor_record = self._resolve_anchor_seviri_record(
            product_id=anchor_product_id,
            timestamp=anchor_time,
            scope=normalized_scope,
        )
        anchor_interpretation = self._seviri_interpretation(normalized_view)
        anchor_timestamp_actual = anchor_record.sensing_time.astimezone(UTC)
        anchor_match_type, anchor_offset_minutes, anchor_reason = self._match_metadata(
            anchor_time,
            anchor_timestamp_actual,
            kind="SEVIRI anchor frame",
        )
        anchor_frame = self._aligned_sequence_frame(
            record=anchor_record,
            preview_url=self._seviri_frame_path(anchor_record.product_id, normalized_view, normalized_scope),
            interpretation=anchor_interpretation,
            source_collection_id=anchor_record.source.collection_id,
            render_pipeline_id=SEVIRI_RENDERERS[normalized_view].pipeline_id_for_scope(normalized_scope),
            selected_timestamp=anchor_time,
            matched_timestamp=anchor_timestamp_actual,
            match_type=anchor_match_type,
            match_offset_minutes=anchor_offset_minutes,
            nearest_match_reason=anchor_reason,
            view_type=normalized_view,
            scope=normalized_scope,
            selected_coordinate=selected_coordinate,
        )

        sarah_mode = "globe" if normalized_scope == "globe" else "germany"
        map_date_from = date_from or (anchor_time - timedelta(days=1))
        map_date_to = date_to or (anchor_time + timedelta(days=1))
        map_response = self.get_sarah_map(
            site_id=normalized_site.id,
            spatial_mode=sarah_mode,
            date_from=map_date_from,
            date_to=map_date_to,
            latest=False,
            frame_timestamp=anchor_time,
            variable="sis",
            selected_coordinate=selected_coordinate,
        )
        series_start = (series_date_from or date_from or (anchor_time - timedelta(days=7))).astimezone(UTC)
        series_end = (series_date_to or date_to or anchor_time).astimezone(UTC)
        if series_end <= series_start:
            series_end = series_start + timedelta(days=1)
        series_response = self.get_sarah_timeseries(
            site_id=normalized_site.id,
            start=series_start,
            end=series_end,
            variable="sis",
            selected_timestamp=map_response.product_timestamp_utc or anchor_time,
            selected_coordinate=selected_coordinate,
        )
        map_offset = self._minutes_between(anchor_time, map_response.product_timestamp_utc) or 0
        official_candidate = (
            _AlignedRecord(
                record=live_catalog_service._resolve_product(map_response.product_id),
                timestamp=map_response.product_timestamp_utc,
                match_type="exact" if map_response.is_exact_match else "nearest",
                match_offset_minutes=map_offset,
                nearest_match_reason=map_response.nearest_match_reason,
            )
            if map_response.product_id and map_response.product_timestamp_utc
            else None
        )
        official_frame = (
            SequenceFrame(
                index=0,
                product_id=map_response.product_id,
                timestamp=map_response.product_timestamp_utc or anchor_time,
                label=(map_response.product_timestamp_utc or anchor_time).strftime("%H:%M UTC"),
                frame_timestamp_utc=map_response.product_timestamp_utc or anchor_time,
                selected_timestamp_utc=anchor_time,
                product_timestamp_utc=map_response.product_timestamp_utc or anchor_time,
                label_timestamp_utc=map_response.label_timestamp_utc or map_response.product_timestamp_utc or anchor_time,
                is_exact_match=map_response.is_exact_match,
                nearest_match_reason=map_response.nearest_match_reason,
                source_collection_id=SARAH_SOURCE.collection_id,
                render_pipeline_id="sarah-sis-map-live",
                scope=sarah_mode,
                field_name="sis",
                units="W m-2",
                render_type="physical_field_visual",
                color_scale_name="sarah-sis-ramp",
                preview_url=map_response.map_frame_url,
                access_status=self._access_status(official_candidate.record),
                detail_href=f"/products/{quote(map_response.product_id, safe='')}",
                note=map_response.quiet_note,
                metrics=FrameMetric(
                    radiation_wm2=self._first_stat_value_as_float(map_response.stats, "Site SIS"),
                    scene_note=map_response.summary,
                ),
                selected_coordinate=self._selected_coordinate_model(selected_coordinate),
                **self._sarah_map_viewer_metadata(
                    sarah_mode,
                    preview_bbox=map_response.preview_bbox,
                    selected_coordinate=selected_coordinate,
                ),
            )
            if official_candidate and map_response.map_frame_url
            else None
        )

        if official_candidate is None or official_frame is None:
            return WorkbenchCompareResponse(
                anchor_source="MSG/SEVIRI",
                anchor_timestamp_utc=anchor_time,
                anchor_scope=normalized_scope,
                anchor_region=normalized_scope.title(),
                anchor_view_type=normalized_view,
                compared_source="SARAH-3 SIS",
                compared_timestamp_utc=None,
                official_timestamp_utc=None,
                predicted_timestamp_utc=None,
                resolution_mode="unavailable",
                provenance_mode="unavailable",
                match_type="unavailable",
                match_offset_minutes=None,
                source_lag_minutes=None,
                benchmark_lag_minutes=None,
                generation_method=None,
                generation_backend="official",
                generation_latency_ms=None,
                official_status="unavailable",
                model_confidence=None,
                model_version=None,
                anchor_frame_url=anchor_frame.preview_url,
                compared_frame_url=None,
                official_frame_url=None,
                predicted_frame_url=None,
                anchor_frame=anchor_frame,
                compared_frame=None,
                official_frame=None,
                predicted_frame=None,
                compare_summary="No official SARAH benchmark frame could be aligned for the selected SEVIRI anchor.",
                interpretation_cards=self._workbench_interpretation_cards(
                    compare_mode=normalized_mode,
                    raw_view_type=normalized_view,
                    scope=normalized_scope,
                    match_type="unavailable",
                    nearest_match_reason=map_response.nearest_match_reason or "No official SARAH benchmark was available for this anchor.",
                    site_label=normalized_site.label,
                ),
                provenance_note=map_response.nearest_match_reason,
                official_provenance_note=None,
                predicted_provenance_note=None,
                availability=AvailabilityNote(
                    state=AvailabilityState.UNAVAILABLE,
                    title="Official benchmark unavailable",
                    body="The official SARAH benchmark could not be aligned for the selected anchor time.",
                ),
                legend=map_response.legend,
                stats=[
                    ViewerStat(label="Compared layer", value="SARAH-3 SIS"),
                    ViewerStat(label="Reference site", value=normalized_site.label),
                    ViewerStat(label="Official benchmark", value="Unavailable"),
                ],
                site_presets=self._sarah_site_presets(selected_coordinate),
                site_series=series_response.series,
                official_site_series=series_response.series,
                predicted_site_series=[],
                selected_series_timestamp_utc=series_response.selected_series_timestamp_utc,
                nearest_series_timestamp_utc=series_response.product_timestamp_utc,
                official_selected_series_timestamp_utc=series_response.selected_series_timestamp_utc,
                official_nearest_series_timestamp_utc=series_response.product_timestamp_utc,
                predicted_selected_series_timestamp_utc=None,
                predicted_nearest_series_timestamp_utc=None,
                units=series_response.units,
                selected_coordinate=self._selected_coordinate_model(selected_coordinate),
            )

        match_type = "exact" if map_response.is_exact_match else "nearest"
        provenance_note = (
            "Official SARAH-3 SIS benchmark aligned exactly to the selected SEVIRI anchor."
            if map_response.is_exact_match
            else (map_response.nearest_match_reason or "Nearest official SARAH benchmark aligned to the selected SEVIRI anchor.")
        )
        return WorkbenchCompareResponse(
            anchor_source="MSG/SEVIRI",
            anchor_timestamp_utc=anchor_time,
            anchor_scope=normalized_scope,
            anchor_region=normalized_scope.title(),
            anchor_view_type=normalized_view,
            compared_source="SARAH-3 SIS",
            compared_timestamp_utc=map_response.product_timestamp_utc,
            official_timestamp_utc=map_response.product_timestamp_utc,
            predicted_timestamp_utc=None,
            resolution_mode=match_type,
            provenance_mode=self._provenance_mode(match_type),
            match_type=match_type,
            match_offset_minutes=map_offset,
            source_lag_minutes=map_offset,
            benchmark_lag_minutes=map_offset,
            generation_method=None,
            generation_backend="official",
            generation_latency_ms=None,
            official_status="ready",
            model_confidence=None,
            model_version=None,
            anchor_frame_url=anchor_frame.preview_url,
            compared_frame_url=official_frame.preview_url,
            official_frame_url=official_frame.preview_url,
            predicted_frame_url=None,
            anchor_frame=anchor_frame,
            compared_frame=official_frame,
            official_frame=official_frame,
            predicted_frame=None,
            compare_summary="The official SARAH benchmark stays separate from the fast predicted panel so benchmark lag remains visible and does not block the workbench comparison.",
            interpretation_cards=self._workbench_interpretation_cards(
                compare_mode=normalized_mode,
                raw_view_type=normalized_view,
                scope=normalized_scope,
                match_type=match_type,
                nearest_match_reason=map_response.nearest_match_reason,
                site_label=normalized_site.label,
            ),
            provenance_note=provenance_note,
            official_provenance_note=provenance_note,
            predicted_provenance_note=None,
            availability=AvailabilityNote(
                state=AvailabilityState.READY,
                title="Official benchmark ready",
                body="The official SARAH benchmark is ready and stays decoupled from the fast predicted compare panel.",
            ),
            legend=map_response.legend,
            stats=[
                ViewerStat(label="Compared layer", value="SARAH-3 SIS"),
                ViewerStat(label="Reference site", value=normalized_site.label),
                ViewerStat(label="Official benchmark", value="Official exact" if map_offset == 0 else "Official nearest"),
                ViewerStat(
                    label="Benchmark lag",
                    value=f"{map_offset} min",
                    help="Difference between the selected SEVIRI anchor time and the official SARAH benchmark timestamp.",
                ),
                *map_response.stats[:2],
            ],
            site_presets=self._sarah_site_presets(selected_coordinate),
            site_series=series_response.series,
            official_site_series=series_response.series,
            predicted_site_series=[],
            selected_series_timestamp_utc=series_response.selected_series_timestamp_utc,
            nearest_series_timestamp_utc=series_response.product_timestamp_utc,
            official_selected_series_timestamp_utc=series_response.selected_series_timestamp_utc,
            official_nearest_series_timestamp_utc=series_response.product_timestamp_utc,
            predicted_selected_series_timestamp_utc=None,
            predicted_nearest_series_timestamp_utc=None,
            units=series_response.units,
            selected_coordinate=self._selected_coordinate_model(selected_coordinate),
        )

    def _demo_seviri_sequence(
        self,
        view_type: str,
        scope: str,
        *,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> SourceSequenceResponse:
        interpretation = self._seviri_interpretation(view_type)
        frames = self._demo_frames(DataFamily.SEVIRI, scope, selected_coordinate=selected_coordinate)
        return SourceSequenceResponse(
            page_id="seviri",
            title="SEVIRI viewer",
            summary="Demo-backed SEVIRI playback preserving the same image-first interaction pattern used in live mode.",
            source_name="MSG/SEVIRI Level 1.5 imagery",
            source_mode=view_type,
            scope=scope,
            cadence_label="Demo timeline",
            coverage_label="Germany preset",
            default_frame_index=max(len(frames) - 1, 0),
            availability=AvailabilityNote(
                state=AvailabilityState.READY,
                title="Demo sequence ready",
                body="This route is running in demo mode but keeps the same source-page contract as the live build.",
            ),
            interpretation=interpretation,
            support_note="Live WMS rendering becomes active when CATALOG_MODE=live.",
            quiet_note=self._seviri_quiet_note(view_type, WORKBENCH.frames[-1].timestamp),
            stats=[
                ViewerStat(label="Scope", value=scope.title()),
                ViewerStat(label="View", value=view_type.upper() if view_type != "natural" else "Natural Colour"),
                ViewerStat(label="Frames", value=str(len(frames))),
            ],
            legend=self._seviri_legend(view_type),
            frames=frames,
            selected_coordinate=self._selected_coordinate_model(selected_coordinate),
            **self._frame_viewer_metadata(
                scope=scope,
                preview_bbox=frames[-1].preview_bbox if frames else None,
                selected_coordinate=selected_coordinate,
            ),
        )

    def _demo_cloud_sequence(
        self,
        product_mode: str,
        scope: str,
        *,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> SourceSequenceResponse:
        interpretation = self._cloud_interpretation(product_mode)
        if product_mode == "type":
            frames: list[SequenceFrame] = []
            availability = AvailabilityNote(
                state=AvailabilityState.UNAVAILABLE,
                title="Cloud Type not yet active",
                body="The page architecture is present in demo mode, but the stable path still centers on Cloud Mask.",
            )
        else:
            frames = self._demo_frames(DataFamily.CLOUD_MASK, scope, selected_coordinate=selected_coordinate)
            availability = AvailabilityNote(
                state=AvailabilityState.READY,
                title="Demo Cloud Mask ready",
                body="The page keeps the same timing and layout conventions used by the live page.",
            )
        return SourceSequenceResponse(
            page_id="cloud-mask-type",
            title="Cloud Mask / Type",
            summary="Scene-structure page centered on cloud/no-cloud interpretation.",
            source_name="MSG Cloud Mask",
            source_mode=product_mode,
            scope=scope,
            cadence_label="Demo structure playback",
            coverage_label="Germany preset",
            default_frame_index=max(len(frames) - 1, 0) if frames else 0,
            availability=availability,
            interpretation=interpretation,
            support_note="Cloud Type remains an honest placeholder until the live retrieval path is stable.",
            quiet_note=None,
            stats=[
                ViewerStat(label="Mode", value="Cloud Type" if product_mode == "type" else "Cloud Mask"),
                ViewerStat(label="Scope", value=scope.title()),
            ],
            legend=self._cloud_legend(product_mode),
            frames=frames,
            selected_coordinate=self._selected_coordinate_model(selected_coordinate),
            **self._frame_viewer_metadata(
                scope=scope,
                preview_bbox=frames[-1].preview_bbox if frames else None,
                selected_coordinate=selected_coordinate,
            ),
        )

    def _demo_cth_sequence(
        self,
        scope: str,
        *,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> SourceSequenceResponse:
        interpretation = self._cth_interpretation()
        frames = self._demo_frames(DataFamily.CLOUD_TOP, scope, selected_coordinate=selected_coordinate)
        return SourceSequenceResponse(
            page_id="cth",
            title="Cloud Top Height",
            summary="Cloud-top structure page with demo-backed playback.",
            source_name="MSG Cloud Top Height",
            source_mode="cth",
            scope=scope,
            cadence_label="Demo playback",
            coverage_label="Germany preset",
            default_frame_index=max(len(frames) - 1, 0),
            availability=AvailabilityNote(
                state=AvailabilityState.READY,
                title="Demo CTH ready",
                body="The layout and interpretation are wired to the same contract as the live page.",
            ),
            interpretation=interpretation,
            support_note="Live mode replaces the demo preview with EUMETView-backed CTH rendering.",
            quiet_note=None,
            stats=[
                ViewerStat(label="Scope", value=scope.title()),
                ViewerStat(label="Frames", value=str(len(frames))),
            ],
            legend=self._cth_legend(),
            frames=frames,
            selected_coordinate=self._selected_coordinate_model(selected_coordinate),
            **self._frame_viewer_metadata(
                scope=scope,
                preview_bbox=frames[-1].preview_bbox if frames else None,
                selected_coordinate=selected_coordinate,
            ),
        )

    def _demo_sarah_map(
        self,
        site_id: str,
        spatial_mode: str,
        *,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> SarahMapResponse:
        family_frame = WORKBENCH.frames[-1].families[DataFamily.SARAH3]
        interpretation = self._sarah_map_interpretation()
        time_options = [SarahTimeOption(label=frame.label, timestamp=frame.timestamp) for frame in WORKBENCH.frames]
        site = self._site_for_request(site_id, selected_coordinate)
        return SarahMapResponse(
            page_id="sarah",
            title="SARAH-3 SIS viewer",
            summary="Surface incoming shortwave radiation map with synchronized site context.",
            site_presets=self._sarah_site_presets(selected_coordinate),
            selected_site=site.id,
            region_mode=spatial_mode,
            spatial_mode=spatial_mode,
            selected_time=WORKBENCH.frames[-1].timestamp,
            selected_product_id=family_frame.product_id,
            preview_url=family_frame.preview_url,
            availability=AvailabilityNote(
                state=AvailabilityState.READY,
                title="Demo SARAH map ready",
                body="The live page swaps this preview for a rendered SIS map while preserving the same frontend contract.",
            ),
            interpretation=interpretation,
            support_note="Live mode enables NetCDF-backed map rendering and site extraction.",
            quiet_note="SARAH remains a gridded satellite-derived field rather than a local sensor stream.",
            stats=[
                ViewerStat(label="Site preset", value=site.label),
                ViewerStat(label="Map mode", value=spatial_mode.title()),
                ViewerStat(label="Frames", value=str(len(time_options))),
            ],
            legend=self._sarah_legend(),
            time_options=time_options,
            selected_coordinate=self._selected_coordinate_model(selected_coordinate),
            **self._sarah_map_viewer_metadata(
                spatial_mode,
                map_bbox=(
                    coordinate_site_context_bbox(selected_coordinate)
                    if selected_coordinate is not None and spatial_mode == "site"
                    else self._sarah_bbox(spatial_mode, site)
                ),
                selected_coordinate=selected_coordinate,
            ),
        )

    def _demo_sarah_timeseries(
        self,
        site_id: str,
        start: datetime,
        end: datetime,
        *,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> SarahTimeseriesResponse:
        interpretation = self._sarah_timeseries_interpretation()
        site = self._site_for_request(site_id, selected_coordinate)
        points = [
            SarahTimeseriesPoint(timestamp=frame.timestamp, value=float(frame.metrics.radiation_wm2 or 0.0))
            for frame in WORKBENCH.frames
        ]
        return SarahTimeseriesResponse(
            page_id="sarah",
            title="SARAH-3 SIS timeseries",
            summary="Nearest-grid-cell site extraction over the requested time window.",
            units="W m-2",
            selected_site=site.id,
            site_presets=self._sarah_site_presets(selected_coordinate),
            start_time=start,
            end_time=end,
            availability=AvailabilityNote(
                state=AvailabilityState.READY,
                title="Demo site series ready",
                body="Live mode replaces this synthetic series with multi-file SIS extraction.",
            ),
            interpretation=interpretation,
            support_note="Buttenwiesen is the first validated site preset from the Source 4 workflow.",
            stats=[
                ViewerStat(label="Site", value=site.label),
                ViewerStat(label="Samples", value=str(len(points))),
                ViewerStat(label="Peak SIS", value=f"{max(point.value for point in points):.0f} W m-2"),
            ],
            points=points,
            selected_coordinate=self._selected_coordinate_model(selected_coordinate),
        )

    def _demo_frames(
        self,
        family: DataFamily,
        scope: str | None = None,
        *,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> list[SequenceFrame]:
        frames: list[SequenceFrame] = []
        for frame in WORKBENCH.frames:
            family_frame = frame.families[family]
            frames.append(
                SequenceFrame(
                    index=frame.index,
                    product_id=family_frame.product_id,
                    timestamp=frame.timestamp,
                    label=frame.label,
                    preview_url=family_frame.preview_url,
                    access_status=family_frame.access_status,
                    detail_href=f"/products/{quote(family_frame.product_id, safe='')}",
                    note=family_frame.summary,
                    metrics=frame.metrics,
                    scope=scope,
                    selected_coordinate=self._selected_coordinate_model(selected_coordinate),
                    **self._frame_viewer_metadata(scope=scope, selected_coordinate=selected_coordinate),
                )
            )
        return frames

    def _build_sequence_frame(
        self,
        *,
        index: int,
        record: LiveProductRecord,
        preview_url: str,
        interpretation: SourceInterpretation,
        source_collection_id: str,
        render_pipeline_id: str,
        view_type: str | None = None,
        scope: str | None = None,
        field_name: str | None = None,
        units: str | None = None,
        render_type: str | None = None,
        color_scale_name: str | None = None,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> SequenceFrame:
        timestamp = record.sensing_time.astimezone(UTC)
        return SequenceFrame(
            index=index,
            product_id=record.product_id,
            timestamp=timestamp,
            label=timestamp.strftime("%H:%M UTC"),
            frame_timestamp_utc=timestamp,
            selected_timestamp_utc=timestamp,
            product_timestamp_utc=timestamp,
            label_timestamp_utc=timestamp,
            is_exact_match=True,
            nearest_match_reason=None,
            source_collection_id=source_collection_id,
            render_pipeline_id=render_pipeline_id,
            view_type=view_type,
            scope=scope,
            field_name=field_name,
            units=units,
            render_type=render_type,
            color_scale_name=color_scale_name,
            preview_url=preview_url,
            access_status=self._access_status(record),
            detail_href=f"/products/{quote(record.product_id, safe='')}",
            note=interpretation.insights[min(index % len(interpretation.insights), len(interpretation.insights) - 1)],
            metrics=FrameMetric(scene_note=interpretation.body),
            selected_coordinate=self._selected_coordinate_model(selected_coordinate),
            **self._frame_viewer_metadata(
                scope=scope,
                preview_bbox=self._frame_preview_bbox(
                    record=record,
                    scope=scope,
                    render_pipeline_id=render_pipeline_id,
                ),
                selected_coordinate=selected_coordinate,
            ),
        )

    def _frame_viewer_metadata(
        self,
        *,
        scope: str | None,
        preview_bbox: tuple[float, float, float, float] | None = None,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> dict[str, Any]:
        if scope == "germany":
            return {
                "preview_bbox": EUROPE_CONTEXT_BBOX,
                "default_view_bbox": (
                    germany_point_view_bbox(selected_coordinate)
                    if selected_coordinate is not None
                    else VALIDATED_GERMANY_RENDER_BBOX
                ),
                "max_view_bbox": EUROPE_CONTEXT_BBOX,
                "zoom_enabled": True,
            }
        return {
            "preview_bbox": self._normalized_preview_bbox(preview_bbox),
            "default_view_bbox": None,
            "max_view_bbox": None,
            "zoom_enabled": False,
        }

    def _sarah_map_viewer_metadata(
        self,
        spatial_mode: str,
        *,
        map_bbox: tuple[float, float, float, float] | None = None,
        preview_bbox: tuple[float, float, float, float] | None = None,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> dict[str, Any]:
        if spatial_mode == "germany":
            return {
                "preview_bbox": EUROPE_CONTEXT_BBOX,
                "default_view_bbox": (
                    germany_point_view_bbox(selected_coordinate)
                    if selected_coordinate is not None
                    else VALIDATED_GERMANY_RENDER_BBOX
                ),
                "max_view_bbox": EUROPE_CONTEXT_BBOX,
                "zoom_enabled": True,
            }
        if spatial_mode == "broader":
            return {
                "preview_bbox": BROADER_GERMANY_CONTEXT_BBOX,
                "default_view_bbox": BROADER_GERMANY_CONTEXT_BBOX,
                "max_view_bbox": BROADER_GERMANY_CONTEXT_BBOX,
                "zoom_enabled": True,
            }
        if spatial_mode == "site":
            site_bbox = self._normalized_preview_bbox(map_bbox or preview_bbox)
            return {
                "preview_bbox": site_bbox,
                "default_view_bbox": site_bbox,
                "max_view_bbox": site_bbox,
                "zoom_enabled": site_bbox is not None,
            }
        return {
            "preview_bbox": self._normalized_preview_bbox(preview_bbox),
            "default_view_bbox": None,
            "max_view_bbox": None,
            "zoom_enabled": False,
        }

    def _resolve_window(
        self,
        *,
        date_from: datetime | None,
        date_to: datetime | None,
        latest: bool,
        default_lookback: timedelta,
    ) -> _ResolvedWindow:
        now = datetime.now(UTC)
        end = (date_to or now).astimezone(UTC)
        if end > now:
            end = now

        use_latest = latest and date_from is None and date_to is None
        if use_latest:
            return _ResolvedWindow(start=end - default_lookback, end=end, latest=True)

        start = (date_from or (end - default_lookback)).astimezone(UTC)
        if start >= end:
            start = end - max(default_lookback, timedelta(hours=1))
        return _ResolvedWindow(start=start, end=end, latest=False)

    def _sequence_records(
        self,
        *,
        source: LiveCollectionSource,
        start: datetime,
        end: datetime,
        count: int,
        cadence_minutes: int,
        latest: bool,
        time_of_day: str | None = None,
        record_filter: Callable[[LiveProductRecord], bool] | None = None,
    ) -> tuple[list[LiveProductRecord], str | None]:
        if latest:
            records = self._search_recent_records(
                source,
                count=count,
                end=end,
                search_hours=max(18, math.ceil((count * cadence_minutes) / 60) * 3),
            )
            if record_filter:
                records = [record for record in records if record_filter(record)]
            return self._dedupe_records(records), None

        parsed_time = self._parse_time_of_day(time_of_day)
        if parsed_time is not None:
            targets = self._daily_targets(start, end, parsed_time, count)
            records = self._records_for_targets(
                source,
                targets,
                tolerance=timedelta(minutes=max(cadence_minutes * 3, 30)),
                record_filter=record_filter,
            )
            note = None
            total_days = max((end.date() - start.date()).days + 1, 1)
            if total_days > len(targets):
                note = (
                    f"Playback is sampled around {parsed_time.strftime('%H:%M')} UTC so the timeline stays light over a broad window."
                )
            elif records:
                note = f"Frames are aligned to the nearest live product around {parsed_time.strftime('%H:%M')} UTC."
            return records, note

        span = end - start
        if span <= timedelta(hours=max((count * cadence_minutes) / 60 * 4, 12)):
            records = self._search_window_records(
                source,
                start=start,
                end=end,
                count=max(count * 8, 24),
                record_filter=record_filter,
            )
            sampled = self._sample_records(records, count)
            note = None
            if len(records) > len(sampled):
                note = f"Playback is capped to {len(sampled)} frames so stepping stays smooth."
            return sampled, note

        targets = self._target_times_for_window(start, end, count)
        records = self._records_for_targets(
            source,
            targets,
            tolerance=timedelta(minutes=max(cadence_minutes * 6, 60)),
            record_filter=record_filter,
        )
        note = f"Playback is sampled across the requested window to keep the viewer responsive."
        return records, note

    def _search_window_records(
        self,
        source: LiveCollectionSource,
        *,
        start: datetime,
        end: datetime,
        count: int,
        record_filter: Callable[[LiveProductRecord], bool] | None = None,
    ) -> list[LiveProductRecord]:
        records = live_catalog_service._search_records(
            source,
            dtstart=start,
            dtend=end,
            count=count,
        )
        if record_filter:
            records = [record for record in records if record_filter(record)]
        return self._dedupe_records(records)

    def _records_for_targets(
        self,
        source: LiveCollectionSource,
        targets: list[datetime],
        *,
        tolerance: timedelta,
        record_filter: Callable[[LiveProductRecord], bool] | None = None,
    ) -> list[LiveProductRecord]:
        selected: list[LiveProductRecord] = []
        seen: set[str] = set()
        for target in targets:
            candidates = self._search_window_records(
                source,
                start=target - tolerance,
                end=target + tolerance,
                count=12,
                record_filter=record_filter,
            )
            if not candidates:
                candidates = self._search_window_records(
                    source,
                    start=target - (tolerance * 2),
                    end=target + (tolerance * 2),
                    count=16,
                    record_filter=record_filter,
                )
            if not candidates:
                continue
            record = min(candidates, key=lambda item: abs((item.sensing_time - target).total_seconds()))
            if record.product_id in seen:
                continue
            selected.append(record)
            seen.add(record.product_id)
        return sorted(selected, key=lambda item: item.sensing_time)

    def _target_times_for_window(self, start: datetime, end: datetime, count: int) -> list[datetime]:
        if count <= 1:
            return [end]
        offsets = np.linspace(0, 1, num=count)
        span_seconds = max((end - start).total_seconds(), 1.0)
        return [start + timedelta(seconds=float(offset * span_seconds)) for offset in offsets]

    def _daily_targets(self, start: datetime, end: datetime, value: time, count: int) -> list[datetime]:
        current = start.date()
        last = end.date()
        targets: list[datetime] = []
        while current <= last:
            candidate = datetime.combine(current, value, tzinfo=UTC)
            if start <= candidate <= end:
                targets.append(candidate)
            current += timedelta(days=1)
        if not targets:
            targets = [end]
        if len(targets) <= count:
            return targets
        return self._sample_datetimes(targets, count)

    def _sample_records(self, records: list[LiveProductRecord], count: int) -> list[LiveProductRecord]:
        if len(records) <= count:
            return records
        indices = self._sample_indices(len(records), count)
        return [records[index] for index in indices]

    def _sample_datetimes(self, values: list[datetime], count: int) -> list[datetime]:
        if len(values) <= count:
            return values
        indices = self._sample_indices(len(values), count)
        return [values[index] for index in indices]

    def _sample_indices(self, length: int, count: int) -> list[int]:
        if length <= count:
            return list(range(length))
        sampled = sorted({int(round(value)) for value in np.linspace(0, length - 1, num=count)})
        if sampled[-1] != length - 1:
            sampled[-1] = length - 1
        return sampled

    def _dedupe_records(self, records: list[LiveProductRecord]) -> list[LiveProductRecord]:
        unique: dict[str, LiveProductRecord] = {}
        for record in sorted(records, key=lambda item: item.sensing_time):
            unique[record.product_id] = record
        return list(unique.values())

    def _parse_time_of_day(self, value: str | None) -> time | None:
        if not value:
            return None
        text = value.strip()
        for fmt in ("%H:%M", "%H:%M:%S", "%H"):
            try:
                return datetime.strptime(text, fmt).time().replace(tzinfo=None)
            except ValueError:
                continue
        return None

    def _compose_notes(self, *notes: str | None) -> str | None:
        parts = [note.strip() for note in notes if note and note.strip()]
        if not parts:
            return None
        return " ".join(parts)

    def _safe_cloud_mask_summary(
        self,
        record: LiveProductRecord,
        scope: str,
    ) -> tuple[CloudMaskSummary | None, str | None]:
        try:
            return CLOUD_MASK_GRIB_RENDERER.summarize(record, scope=scope), None
        except Exception as exc:
            logger.warning(
                "cloud_mask_summary_failed product_id=%s scope=%s error=%s",
                record.product_id,
                scope,
                exc,
            )
            return None, str(exc)

    def _safe_cth_summary(
        self,
        record: LiveProductRecord,
        scope: str,
    ) -> tuple[CthSummary | None, str | None]:
        try:
            return CTH_GRIB_RENDERER.summarize(record, scope=scope), None
        except Exception as exc:
            logger.warning(
                "cth_summary_failed product_id=%s scope=%s error=%s",
                record.product_id,
                scope,
                exc,
            )
            return None, str(exc)

    def _cloud_mask_stats(self, scope: str, summary: CloudMaskSummary | None) -> list[ViewerStat]:
        stats = [ViewerStat(label="Scope", value=scope.title())]
        if summary is None:
            stats.extend(
                [
                    ViewerStat(label="Cloud", value="n/a"),
                    ViewerStat(label="Clear land", value="n/a"),
                    ViewerStat(label="Clear water", value="n/a"),
                ]
            )
            return stats
        stats.extend(
            [
                ViewerStat(label="Cloud", value=f"{summary.cloud_fraction * 100:.0f}%"),
                ViewerStat(label="Clear land", value=f"{summary.clear_land_fraction * 100:.0f}%"),
                ViewerStat(label="Clear water", value=f"{summary.clear_water_fraction * 100:.0f}%"),
                ViewerStat(label="Dominant class", value=summary.dominant_class_label),
            ]
        )
        return stats

    def _cth_stats(self, scope: str, summary: CthSummary | None) -> list[ViewerStat]:
        stats = [ViewerStat(label="Scope", value=scope.title())]
        if summary is None or summary.min_m is None or summary.median_m is None or summary.max_m is None:
            stats.extend(
                [
                    ViewerStat(label="Min CTH", value="n/a"),
                    ViewerStat(label="Median CTH", value="n/a"),
                    ViewerStat(label="Max CTH", value="n/a"),
                ]
            )
            return stats
        stats.extend(
            [
                ViewerStat(label="Min CTH", value=f"{summary.min_m / 1000:.1f} km"),
                ViewerStat(label="Median CTH", value=f"{summary.median_m / 1000:.1f} km"),
                ViewerStat(label="Max CTH", value=f"{summary.max_m / 1000:.1f} km"),
                ViewerStat(label="High cloud", value=f"{summary.high_fraction * 100:.0f}%"),
            ]
        )
        return stats

    def _window_note(self, window: _ResolvedWindow, count: int) -> str | None:
        if window.latest:
            return None
        span = window.end - window.start
        if span <= timedelta(days=2):
            return None
        return (
            f"The requested window spans {span.days or 1} day(s). The backend can sample or cap the timeline to roughly {count} frames for smoother playback."
        )

    def _time_of_day_note(self, value: str | None) -> str | None:
        parsed = self._parse_time_of_day(value)
        if parsed is None:
            return None
        return f"Frames are aligned around {parsed.strftime('%H:%M')} UTC."

    def _search_recent_records(
        self,
        source: LiveCollectionSource,
        *,
        count: int,
        end: datetime | None,
        search_hours: int,
    ) -> list[LiveProductRecord]:
        end_time = (end or datetime.now(UTC)).astimezone(UTC)
        start_time = end_time - timedelta(hours=search_hours)
        records = live_catalog_service._search_records(
            source,
            dtstart=start_time,
            dtend=end_time,
            count=max(count * 2, 10),
        )
        records.sort(key=lambda record: record.sensing_time)
        return records[-count:]

    def _search_sarah_records(self, start: datetime, end: datetime) -> list[LiveProductRecord]:
        try:
            records = live_catalog_service._search_records(
                SARAH_SOURCE,
                dtstart=(start - timedelta(days=1)).astimezone(UTC),
                dtend=(end + timedelta(days=1)).astimezone(UTC),
                count=max((int((end - start).days) + 3) * 18, 80),
            )
        except Exception as exc:
            logger.warning(
                "sarah_search_failed start=%s end=%s error=%s",
                start.isoformat(),
                end.isoformat(),
                exc,
            )
            return self._cached_sarah_records(start, end)
        filtered = [record for record in records if self._is_sarah_sis_record(record)]
        filtered.sort(key=lambda record: record.sensing_start)
        unique: dict[str, LiveProductRecord] = {}
        for record in filtered:
            unique[record.product_id] = record
        resolved = list(unique.values())
        if resolved:
            return resolved
        return self._cached_sarah_records(start, end)

    def _nearest_sarah_record(self, target_time: datetime) -> LiveProductRecord | None:
        records = self._search_sarah_records(target_time - timedelta(days=1), target_time + timedelta(days=1))
        if not records:
            return None
        return min(records, key=lambda record: abs((record.sensing_start - target_time).total_seconds()))

    def _resolve_sarah_record(self, product_id: str) -> LiveProductRecord:
        try:
            return live_catalog_service._resolve_product(product_id)
        except Exception as exc:
            cached = self._cached_sarah_record_by_id(product_id)
            if cached is not None:
                logger.warning("sarah_record_resolve_from_cache product_id=%s error=%s", product_id, exc)
                return cached
            raise

    def _extract_sarah_site_series(
        self,
        records: list[LiveProductRecord],
        site_id: str,
        start: datetime,
        end: datetime,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> list[SarahTimeseriesPoint]:
        points_by_time: dict[datetime, float] = {}
        for record in sorted(records, key=lambda item: item.sensing_start):
            try:
                extracted_points = self._extract_sarah_record_site_series(
                    record,
                    site_id,
                    selected_coordinate=selected_coordinate,
                )
            except Exception as exc:
                logger.warning(
                    "sarah_site_series_record_failed product_id=%s site_id=%s error=%s",
                    record.product_id,
                    site_id,
                    exc,
                )
                continue
            for point in extracted_points:
                if point.timestamp < start or point.timestamp > end or math.isnan(float(point.value)):
                    continue
                points_by_time[point.timestamp] = float(point.value)

        return [
            SarahTimeseriesPoint(
                timestamp=timestamp,
                value=value,
                nearest_map_timestamp_utc=timestamp,
                is_exact_match=True,
            )
            for timestamp, value in sorted(points_by_time.items(), key=lambda item: item[0])
        ]

    def _extract_sarah_record_site_series(
        self,
        record: LiveProductRecord,
        site_id: str,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> list[SarahTimeseriesPoint]:
        site = self._site_for_request(site_id, selected_coordinate)
        cache_key = f"{record.product_id}:{site.id}"
        cached = self._cached_sarah_site_series(cache_key)
        if cached is not None:
            return cached

        points: list[SarahTimeseriesPoint] = []
        with self._open_sarah_dataset(record) as dataset:
            variable_name, lat_name, lon_name = self._sarah_layout(dataset)
            series = dataset[variable_name].sel({lat_name: site.latitude, lon_name: site.longitude}, method="nearest")
            if "time" not in series.dims:
                return []
            values = np.asarray(series.values).reshape(-1)
            for raw_time, raw_value in zip(series["time"].values, values, strict=False):
                point_time = self._np_dt(raw_time)
                if math.isnan(float(raw_value)):
                    continue
                points.append(
                    SarahTimeseriesPoint(
                        timestamp=point_time,
                        value=float(raw_value),
                        nearest_map_timestamp_utc=point_time,
                        is_exact_match=True,
                    )
                )
        return self._store_sarah_site_series(cache_key, points)

    def _resolve_anchor_seviri_record(
        self,
        *,
        product_id: str | None,
        timestamp: datetime,
        scope: str,
    ) -> LiveProductRecord:
        expected_source = SEVIRI_RSS_SOURCE if scope == "germany" else SEVIRI_FULL_DISK_SOURCE
        fallback_record: LiveProductRecord | None = None
        if product_id:
            try:
                record = live_catalog_service._resolve_product(product_id)
            except Exception:
                record = None
            if record is not None and record.source.collection_id == expected_source.collection_id:
                return record
            if scope == "germany" and record is not None and record.source.collection_id == SEVIRI_FULL_DISK_SOURCE.collection_id:
                fallback_record = record
        aligned = self._resolve_aligned_record(source=expected_source, target_time=timestamp, tolerance=timedelta(hours=2))
        if aligned is not None:
            return aligned.record
        if fallback_record is not None:
            return fallback_record
        if scope == "germany":
            fallback = self._resolve_aligned_record(
                source=SEVIRI_FULL_DISK_SOURCE,
                target_time=timestamp,
                tolerance=timedelta(hours=2),
            )
            if fallback is not None:
                return fallback.record
        raise RuntimeError("No SEVIRI anchor record was available for the selected comparison timestamp.")

    def _resolve_aligned_record(
        self,
        *,
        source: LiveCollectionSource,
        target_time: datetime,
        tolerance: timedelta,
        record_filter: Callable[[LiveProductRecord], bool] | None = None,
    ) -> _AlignedRecord | None:
        candidates = self._search_window_records(
            source,
            start=target_time - tolerance,
            end=target_time + tolerance,
            count=36,
            record_filter=record_filter,
        )
        if not candidates:
            expanded = max(tolerance * 4, timedelta(hours=12))
            candidates = self._search_window_records(
                source,
                start=target_time - expanded,
                end=target_time + expanded,
                count=60,
                record_filter=record_filter,
            )
        if not candidates:
            return None
        record = min(candidates, key=lambda item: abs((item.sensing_time.astimezone(UTC) - target_time).total_seconds()))
        record_timestamp = record.sensing_time.astimezone(UTC)
        match_type, match_offset_minutes, nearest_match_reason = self._match_metadata(
            target_time,
            record_timestamp,
            kind=source.collection_id,
        )
        return _AlignedRecord(
            record=record,
            timestamp=record_timestamp,
            match_type=match_type,
            match_offset_minutes=match_offset_minutes,
            nearest_match_reason=nearest_match_reason,
        )

    def _aligned_sequence_frame(
        self,
        *,
        record: LiveProductRecord,
        preview_url: str,
        interpretation: SourceInterpretation,
        source_collection_id: str,
        render_pipeline_id: str,
        selected_timestamp: datetime,
        matched_timestamp: datetime,
        match_type: str,
        match_offset_minutes: int,
        nearest_match_reason: str | None,
        view_type: str | None = None,
        scope: str | None = None,
        field_name: str | None = None,
        units: str | None = None,
        render_type: str | None = None,
        color_scale_name: str | None = None,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> SequenceFrame:
        frame = self._build_sequence_frame(
            index=0,
            record=record,
            preview_url=preview_url,
            interpretation=interpretation,
            source_collection_id=source_collection_id,
            render_pipeline_id=render_pipeline_id,
            view_type=view_type,
            scope=scope,
            field_name=field_name,
            units=units,
            render_type=render_type,
            color_scale_name=color_scale_name,
            selected_coordinate=selected_coordinate,
        )
        return frame.model_copy(
            update={
                "selected_timestamp_utc": selected_timestamp,
                "product_timestamp_utc": matched_timestamp,
                "label_timestamp_utc": matched_timestamp,
                "is_exact_match": match_type == "exact",
                "nearest_match_reason": nearest_match_reason,
            }
        )

    def _match_metadata(self, requested: datetime, actual: datetime, *, kind: str) -> tuple[str, int, str | None]:
        offset_minutes = self._minutes_between(requested, actual) or 0
        if abs((actual - requested).total_seconds()) < 60:
            return "exact", offset_minutes, None
        return (
            "nearest",
            offset_minutes,
            f"The dashboard aligned the nearest available {kind} frame {offset_minutes} minute(s) from the selected anchor time.",
        )

    def _generate_workbench_prediction(
        self,
        *,
        compare_mode: str,
        anchor_record: LiveProductRecord,
        anchor_timestamp: datetime,
        scope: str,
        raw_view_type: str,
        site,
        nearest_candidate: _AlignedRecord | None,
        series_start: datetime | None = None,
        series_end: datetime | None = None,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> _InferredCompareContext:
        _, inferred = self._infer_compare_artifacts(
            compare_mode=compare_mode,
            anchor_record=anchor_record,
            anchor_timestamp=anchor_timestamp,
            scope=scope,
            raw_view_type=raw_view_type,
            site=site,
            nearest_candidate=nearest_candidate,
            series_start=series_start,
            series_end=series_end,
            selected_coordinate=selected_coordinate,
        )
        self._store_binary(
            self._workbench_generated_preview_cache_key(
                compare_mode=compare_mode,
                anchor_product_id=anchor_record.product_id,
                anchor_timestamp=anchor_timestamp,
                scope=scope,
                raw_view_type=raw_view_type,
                site_id=site.id,
            ),
            inferred.preview_content,
            "image/png",
        )
        return inferred

    def _build_workbench_dual_response(
        self,
        *,
        compare_mode: str,
        source_name: str,
        anchor_time: datetime,
        anchor_frame: SequenceFrame,
        scope: str,
        raw_view_type: str,
        site_label: str,
        compared: _AlignedRecord | None,
        official_frame: SequenceFrame | None,
        inferred: _InferredCompareContext | None,
        official_legend: list[ViewerLegendItem],
        official_stats: list[ViewerStat],
        official_summary: str,
        unavailable_summary: str,
        units: str | None,
        prediction_failure_reason: str | None = None,
        request_started: float | None = None,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> WorkbenchCompareResponse:
        agreement_stat = self._workbench_agreement_stat(compare_mode=compare_mode, official_stats=official_stats, inferred=inferred)
        response_stats = official_stats if official_frame else (inferred.stats if inferred else [])
        if agreement_stat is not None:
            response_stats = [*response_stats, agreement_stat]
        resolved_match_type = (
            compared.match_type
            if official_frame and compared
            else ("generated" if inferred is not None else "unavailable")
        )
        resolved_offset = (
            compared.match_offset_minutes
            if official_frame and compared
            else (0 if inferred is not None else None)
        )
        nearest_reason = (
            compared.nearest_match_reason
            if official_frame and compared
            else (inferred.provenance_note if inferred else f"No nearby {source_name} frame was returned by the live catalog.")
        )
        compare_summary = official_summary if official_frame else (inferred.summary if inferred else unavailable_summary)
        if official_frame and prediction_failure_reason:
            compare_summary = f"{official_summary} {prediction_failure_reason}"
        availability = (
            AvailabilityNote(
                state=AvailabilityState.READY,
                title=f"{source_name} comparison ready",
                body=(
                    f"The official {source_name} field and the generated panel are both aligned to the selected SEVIRI anchor."
                    if inferred
                    else (
                        f"The {source_name} field was aligned to the SEVIRI anchor, but the generated panel could not be produced for this request."
                        if prediction_failure_reason
                        else f"The {source_name} field was aligned to the SEVIRI anchor and can now be compared side by side."
                    )
                ),
            )
            if official_frame
            else (
                inferred.availability
                if inferred
                else AvailabilityNote(
                    state=AvailabilityState.UNAVAILABLE,
                    title=f"{source_name} comparison unavailable",
                    body=f"A comparable {source_name} frame could not be aligned to the selected raw timestamp.",
                )
            )
        )
        response = WorkbenchCompareResponse(
            anchor_source="MSG/SEVIRI",
            anchor_timestamp_utc=anchor_time,
            anchor_scope=scope,
            anchor_region=scope.title(),
            anchor_view_type=raw_view_type,
            compared_source=f"MSG {source_name}",
            compared_timestamp_utc=compared.timestamp if official_frame and compared else (anchor_time if inferred else None),
            official_timestamp_utc=compared.timestamp if official_frame and compared else None,
            predicted_timestamp_utc=anchor_time if inferred else None,
            resolution_mode=resolved_match_type,
            provenance_mode=self._provenance_mode(resolved_match_type),
            match_type=resolved_match_type,
            match_offset_minutes=resolved_offset,
            source_lag_minutes=resolved_offset,
            benchmark_lag_minutes=resolved_offset if official_frame else None,
            generation_method=inferred.generation_method if inferred else None,
            generation_backend=inferred.generation_backend if inferred else None,
            generation_latency_ms=inferred.generation_latency_ms if inferred else None,
            official_status="ready" if official_frame else "unavailable",
            model_confidence=inferred.model_confidence if inferred else None,
            model_version=inferred.model_version if inferred else None,
            anchor_frame_url=anchor_frame.preview_url,
            compared_frame_url=official_frame.preview_url if official_frame else (inferred.frame.preview_url if inferred else None),
            official_frame_url=official_frame.preview_url if official_frame else None,
            predicted_frame_url=inferred.frame.preview_url if inferred else None,
            anchor_frame=anchor_frame,
            compared_frame=official_frame or (inferred.frame if inferred else None),
            official_frame=official_frame,
            predicted_frame=inferred.frame if inferred else None,
            compare_summary=compare_summary,
            interpretation_cards=self._workbench_interpretation_cards(
                compare_mode=compare_mode,
                raw_view_type=raw_view_type,
                scope=scope,
                match_type=resolved_match_type,
                nearest_match_reason=nearest_reason,
                site_label=site_label,
            ),
            provenance_note=(
                self._real_compare_provenance_note(source_name, compared)
                if official_frame
                else (inferred.provenance_note if inferred else None)
            ),
            official_provenance_note=self._real_compare_provenance_note(source_name, compared) if official_frame else None,
            predicted_provenance_note=inferred.provenance_note if inferred else prediction_failure_reason,
            availability=availability,
            legend=official_legend if official_frame else (inferred.legend if inferred else official_legend),
            predicted_legend=inferred.legend if inferred else [],
            stats=response_stats,
            units=units if official_frame else (inferred.units if inferred else units),
            selected_coordinate=self._selected_coordinate_model(selected_coordinate),
        )
        if request_started is not None:
            logger.info(
                "workbench_compare_decision compare_mode=%s anchor_product_id=%s match_type=%s generation_backend=%s official_ready=%s predicted_ready=%s latency_ms=%d",
                compare_mode,
                response.anchor_frame.product_id,
                response.match_type,
                response.generation_backend or "generated_unavailable",
                bool(response.official_frame_url),
                bool(response.predicted_frame_url),
                int(round((perf_counter() - request_started) * 1000)),
            )
        return response

    def _minutes_between(self, left: datetime | None, right: datetime | None) -> int | None:
        if left is None or right is None:
            return None
        return int(round(abs((right - left).total_seconds()) / 60))

    def _nearest_series_point(
        self,
        points: list[SarahTimeseriesPoint],
        target: datetime | None,
    ) -> SarahTimeseriesPoint | None:
        if not points:
            return None
        if target is None:
            return points[-1]
        return min(points, key=lambda point: abs((point.timestamp - target).total_seconds()))

    def _first_stat_value_as_float(self, stats: list[ViewerStat], label: str) -> float | None:
        stat = next((item for item in stats if item.label == label), None)
        if stat is None:
            return None
        token = stat.value.split(" ", 1)[0].replace(",", "")
        try:
            return float(token)
        except ValueError:
            return None

    def _workbench_interpretation_cards(
        self,
        *,
        compare_mode: str,
        raw_view_type: str,
        scope: str,
        match_type: str,
        nearest_match_reason: str | None,
        site_label: str,
    ) -> list[WorkbenchInterpretationCard]:
        raw_title, raw_body = self._workbench_raw_view_copy(raw_view_type)
        compare_title, compare_body = self._workbench_compare_copy(compare_mode)
        if match_type == "exact":
            timing_title = "Exact timestamp lock"
            timing_body = "The compared layer resolves to the same active timestamp as the selected SEVIRI anchor frame."
        elif match_type == "nearest":
            timing_title = "Nearest available match"
            timing_body = nearest_match_reason or "The compared layer is using the nearest live product around the selected raw frame."
        elif match_type == "generated":
            timing_title = "Model fallback layer"
            timing_body = nearest_match_reason or "The workbench predicted a source-aware fallback from the selected SEVIRI anchor because no trustworthy direct frame was close enough."
        else:
            timing_title = "Comparison unavailable"
            timing_body = nearest_match_reason or "No comparable frame was returned for the selected anchor time."
        scope_title = "Globe-scale comparison" if scope == "globe" else "Germany-first comparison"
        scope_body = self._workbench_scope_copy(scope, compare_mode, site_label)
        return [
            WorkbenchInterpretationCard(
                eyebrow="Raw view",
                title=raw_title,
                body=raw_body,
                tone=raw_view_type,
            ),
            WorkbenchInterpretationCard(
                eyebrow="Compared layer",
                title=compare_title,
                body=compare_body,
                tone=compare_mode,
            ),
            WorkbenchInterpretationCard(
                eyebrow="Alignment",
                title=timing_title,
                body=timing_body,
                tone=(
                    "exact"
                    if match_type == "exact"
                    else ("nearest" if match_type == "nearest" else ("generated" if match_type == "generated" else "warning"))
                ),
            ),
            WorkbenchInterpretationCard(
                eyebrow="Scope",
                title=scope_title,
                body=scope_body,
                tone=scope,
            ),
        ]

    def _workbench_raw_view_copy(self, raw_view_type: str) -> tuple[str, str]:
        if raw_view_type == "ir":
            return (
                "IR temperature field",
                "IR keeps day and night context stable, with colder cloud tops separated from warmer lower layers in a physically useful enhancement.",
            )
        if raw_view_type == "wv":
            return (
                "Upper-level moisture field",
                "WV emphasizes upper-tropospheric moisture plumes and larger-scale flow that help explain the broader cloud environment.",
            )
        if raw_view_type == "hrv":
            return (
                "High-resolution visible detail",
                "HRV sharpens daytime cloud edges and texture, which makes structural comparison easier where light is available.",
            )
        return (
            "Natural-colour scene anchor",
            "Natural Colour remains the easiest first-look SEVIRI reference before moving into structure, cloud-top, or radiation interpretation.",
        )

    def _workbench_compare_copy(self, compare_mode: str) -> tuple[str, str]:
        if compare_mode == "cloud_mask":
            return (
                "Categorical cloud structure",
                "Cloud Mask is discrete rather than photographic, so it tells you where cloud is detected versus clearer sky at the selected frame time.",
            )
        if compare_mode == "cloud_top":
            return (
                "Physical cloud-top field",
                "Cloud Top Height converts texture into a low-to-high cloud field, which helps distinguish shallow scenes from deeper systems.",
            )
        return (
            "Radiation-side context",
            "SARAH adds the radiation response. The map provides spatial context and the synchronized site series shows how the same window behaves at the reference site.",
        )

    def _workbench_scope_copy(self, scope: str, compare_mode: str, site_label: str) -> str:
        if scope == "globe" and compare_mode == "sarah3":
            return f"The raw and SARAH panels expand to the broader domain, while the companion time series stays pinned to {site_label}."
        if scope == "globe":
            return "Both panels stay on the broader full-disc view so upstream systems and surrounding context remain visible during comparison."
        if compare_mode == "sarah3":
            return f"The comparison stays Germany-first for map readability while the time series remains synchronized to {site_label}."
        return "Both panels stay Germany-first so local readability and supervisor-friendly interpretation remain tight."

    def get_workbench_inferred_preview(
        self,
        *,
        compare_mode: str,
        anchor_product_id: str,
        anchor_timestamp: datetime,
        scope: str,
        raw_view_type: str,
        site_id: str | None = None,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> tuple[bytes, str]:
        normalized_mode = self._normalized_choice(compare_mode, {"cloud_mask", "cloud_top", "sarah3"}, "cloud_mask")
        normalized_scope = self._normalized_choice(scope, {"germany", "globe"}, "germany")
        normalized_view = self._normalized_choice(raw_view_type, {"natural", "ir", "wv", "hrv"}, "natural")
        normalized_site = self._site_for_request(site_id or "buttenwiesen", selected_coordinate)
        cache_key = self._workbench_generated_preview_cache_key(
            compare_mode=normalized_mode,
            anchor_product_id=anchor_product_id,
            anchor_timestamp=anchor_timestamp,
            scope=normalized_scope,
            raw_view_type=normalized_view,
            site_id=normalized_site.id,
        )
        cached = self._cached_binary(cache_key)
        if cached:
            return cached
        try:
            anchor_record = self._resolve_anchor_seviri_record(
                product_id=anchor_product_id,
                timestamp=anchor_timestamp.astimezone(UTC),
                scope=normalized_scope,
            )
            content, _ = self._infer_compare_artifacts(
                compare_mode=normalized_mode,
                anchor_record=anchor_record,
                anchor_timestamp=anchor_timestamp.astimezone(UTC),
                scope=normalized_scope,
                raw_view_type=normalized_view,
                site=normalized_site,
                selected_coordinate=selected_coordinate,
            )
            return self._store_binary(cache_key, content, "image/png")
        except Exception:
            placeholder = self._placeholder_svg(
                title="Workbench preview unavailable",
                subtitle="The inferred comparison preview could not be generated for this request. The compare flow can still fall back to structured availability messaging.",
                accent="#7dd7e4",
            ).encode("utf-8")
            return self._store_binary(cache_key, placeholder, "image/svg+xml")

    def _compare_tolerance_minutes(self, compare_mode: str) -> int:
        if compare_mode == "sarah3":
            return 360
        return 120

    def _should_use_real_compare(self, aligned: _AlignedRecord | None, *, compare_mode: str) -> bool:
        if aligned is None:
            return False
        if aligned.match_type == "exact":
            return True
        return aligned.match_offset_minutes <= self._compare_tolerance_minutes(compare_mode)

    def _real_compare_preview_ready(self, *, compare_mode: str, product_id: str, scope: str) -> bool:
        started = perf_counter()
        try:
            if compare_mode == "cloud_mask":
                _, media_type = self.get_cloud_mask_type_frame(product_id=product_id, product_mode="mask", scope=scope)
            elif compare_mode == "cloud_top":
                _, media_type = self.get_cth_frame(product_id=product_id, scope=scope)
            else:
                return True
        except Exception as exc:
            logger.warning(
                "workbench_compare_preview_failed compare_mode=%s product_id=%s scope=%s latency_ms=%d error=%s",
                compare_mode,
                product_id,
                scope,
                int(round((perf_counter() - started) * 1000)),
                exc,
            )
            return False

        if media_type != "image/png":
            logger.info(
                "workbench_compare_preview_placeholder compare_mode=%s product_id=%s scope=%s latency_ms=%d media_type=%s",
                compare_mode,
                product_id,
                scope,
                int(round((perf_counter() - started) * 1000)),
                media_type,
            )
            return False
        return True

    def _workbench_compare_source_name(self, compare_mode: str) -> str:
        if compare_mode == "cloud_mask":
            return "Cloud Mask"
        if compare_mode == "cloud_top":
            return "Cloud Top Height"
        return "SARAH-3 SIS"

    def _provenance_mode(self, match_type: str) -> str:
        if match_type == "exact":
            return "real_source"
        if match_type == "nearest":
            return "nearest_real_source"
        if match_type == "generated":
            return "generated_proxy"
        return "unavailable"

    def _real_compare_provenance_note(self, source_name: str, compared: _AlignedRecord | None) -> str | None:
        if compared is None:
            return None
        if compared.match_type == "exact":
            return f"Real {source_name} source frame aligned exactly to the selected SEVIRI anchor."
        return compared.nearest_match_reason or f"Nearest real {source_name} frame aligned to the selected SEVIRI anchor."

    def _is_current_anchor_window(self, anchor_timestamp: datetime) -> bool:
        return anchor_timestamp >= datetime.now(UTC) - timedelta(hours=36)

    def _model_confidence_floor(self) -> float:
        return 0.36

    def _model_channel_proxy(self, values: np.ndarray, dataset_name: str) -> np.ndarray:
        if dataset_name == "WV_062":
            return np.clip((246.0 - values) / 28.0, 0.0, 1.0)
        if dataset_name in {"HRV", "VIS006"}:
            return np.clip(values / 75.0, 0.0, 1.0)
        return np.clip((284.0 - values) / 36.0, 0.0, 1.0)

    def _seviri_model_context(
        self,
        *,
        anchor_record: LiveProductRecord,
        anchor_timestamp: datetime,
        scope: str,
    ) -> _SeviriModelContext:
        source = SEVIRI_RSS_SOURCE if scope == "germany" else SEVIRI_FULL_DISK_SOURCE
        target_times = [anchor_timestamp - timedelta(minutes=30), anchor_timestamp - timedelta(minutes=15), anchor_timestamp]
        tolerance = timedelta(minutes=12 if scope == "germany" else 20)
        channel_weights: list[tuple[str, float]] = [("IR_108", 0.42), ("WV_062", 0.23)]
        if scope == "germany":
            channel_weights.extend([("HRV", 0.23), ("VIS006", 0.12)])
        else:
            channel_weights.append(("VIS006", 0.12))

        solar_factor = self._solar_factor(anchor_timestamp)
        visible_multiplier = 0.18 + (0.82 * solar_factor)
        time_weights = [0.2, 0.3, 0.5]
        records: list[LiveProductRecord] = []
        for index, target_time in enumerate(target_times):
            if index == len(target_times) - 1:
                records.append(anchor_record)
                continue
            aligned = self._resolve_aligned_record(source=source, target_time=target_time, tolerance=tolerance)
            records.append(aligned.record if aligned else anchor_record)

        weighted_sum: np.ndarray | None = None
        weight_sum: np.ndarray | None = None
        expected_weight = 0.0
        used_weight = 0.0
        available_channels: set[str] = set()
        valid_coverages: list[float] = []

        for time_weight, record in zip(time_weights, records, strict=False):
            for dataset_name, channel_weight in channel_weights:
                effective_channel_weight = channel_weight
                if dataset_name in {"HRV", "VIS006"}:
                    effective_channel_weight *= visible_multiplier
                weight = time_weight * effective_channel_weight
                expected_weight += weight
                try:
                    dataset = load_seviri_dataset(record, dataset_name, scope=scope)
                    values = np.asarray(dataset.values, dtype=np.float32)
                except Exception:
                    continue
                if values.ndim == 3:
                    values = values[0]
                proxy = self._model_channel_proxy(values, dataset_name)
                valid = np.isfinite(proxy)
                if weighted_sum is None or weight_sum is None:
                    weighted_sum = np.zeros(proxy.shape, dtype=np.float32)
                    weight_sum = np.zeros(proxy.shape, dtype=np.float32)
                weighted_sum[valid] += proxy[valid] * weight
                weight_sum[valid] += weight
                used_weight += weight
                available_channels.add(dataset_name)
                valid_coverages.append(float(np.mean(valid)))

        if weighted_sum is None or weight_sum is None:
            raise RuntimeError("The SEVIRI fallback model could not build a valid multi-channel context from the anchor timeline.")

        proxy = np.where(weight_sum > 0, weighted_sum / weight_sum, np.nan)
        proxy = np.clip(proxy, 0.0, 1.0)
        valid_pixels = float(np.mean(np.isfinite(proxy)))
        coverage_score = sum(valid_coverages) / len(valid_coverages) if valid_coverages else 0.0
        contribution_score = used_weight / max(expected_weight, 1e-6)
        confidence = min(0.95, 0.28 + (0.42 * contribution_score) + (0.22 * coverage_score) + (0.08 * valid_pixels))
        confidence = round(confidence, 2)
        if confidence < self._model_confidence_floor():
            raise LowConfidencePredictionError(
                f"The SEVIRI fallback model confidence was only {confidence:.2f}, so no prediction was returned."
            )

        channel_label = ", ".join(sorted(available_channels)) if available_channels else "IR_108 fallback"
        return _SeviriModelContext(
            proxy=proxy,
            proxy_basis=f"multi-task SEVIRI context using {channel_label} across T-30, T-15, and T0",
            confidence=confidence,
            version="seviri-multitask-baseline-v0",
        )

    def _infer_compare_artifacts(
        self,
        *,
        compare_mode: str,
        anchor_record: LiveProductRecord,
        anchor_timestamp: datetime,
        scope: str,
        raw_view_type: str,
        site,
        nearest_candidate: _AlignedRecord | None = None,
        series_start: datetime | None = None,
        series_end: datetime | None = None,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> tuple[bytes, _InferredCompareContext]:
        prediction = workbench_model_runtime.predict(
            compare_mode=compare_mode,
            anchor_record=anchor_record,
            anchor_timestamp=anchor_timestamp,
            scope=scope,
            confidence_floor=self._model_confidence_floor(),
        )
        nearest_note = (
            f"Nearest real {self._workbench_compare_source_name(compare_mode)} frame was {nearest_candidate.match_offset_minutes} minute(s) away."
            if nearest_candidate
            else f"No direct {self._workbench_compare_source_name(compare_mode)} frame was available in the live search window."
        )
        preview_url = self._workbench_inferred_preview_path(
            compare_mode=compare_mode,
            anchor_product_id=anchor_record.product_id,
            anchor_timestamp=anchor_timestamp,
            scope=scope,
            raw_view_type=raw_view_type,
            site_id=site.id,
            selected_coordinate=selected_coordinate,
        )
        frame = self._build_inferred_frame(
            compare_mode=compare_mode,
            anchor_record=anchor_record,
            anchor_timestamp=anchor_timestamp,
            scope=scope,
            preview_url=preview_url,
            note=(
                f"Predicted {self._workbench_compare_source_name(compare_mode)} fallback aligned to the selected "
                f"{raw_view_type.upper() if raw_view_type != 'natural' else 'Natural Colour'} anchor."
            ),
            units="m" if compare_mode == "cloud_top" else ("W m-2" if compare_mode == "sarah3" else None),
            field_name=(
                "generated_cloud_mask"
                if compare_mode == "cloud_mask"
                else ("generated_cloud_top_height" if compare_mode == "cloud_top" else "generated_sis")
            ),
            render_type=(
                "generated_cloud_mask_proxy"
                if compare_mode == "cloud_mask"
                else ("generated_cloud_top_proxy" if compare_mode == "cloud_top" else "generated_sis_proxy")
            ),
            color_scale_name=(
                "inferred-cloud-mask"
                if compare_mode == "cloud_mask"
                else ("cth-height-ramp" if compare_mode == "cloud_top" else "sarah-sis-ramp")
            ),
            selected_coordinate=selected_coordinate,
        )

        if compare_mode == "cloud_mask":
            result = generate_cloud_mask_proxy(
                proxy=prediction.proxy,
                preview_url=preview_url,
                frame=frame,
                proxy_basis=prediction.proxy_basis,
                nearest_note=nearest_note,
                generation_method=prediction.generation_method,
                generation_backend=prediction.generation_backend,
                generation_latency_ms=prediction.generation_latency_ms,
                model_confidence=prediction.confidence,
                model_version=prediction.version,
            )
            return result.preview_content, result

        if compare_mode == "cloud_top":
            result = generate_cloud_top_proxy(
                proxy=prediction.proxy,
                preview_url=preview_url,
                frame=frame,
                proxy_basis=prediction.proxy_basis,
                nearest_note=nearest_note,
                legend=self._cth_legend(),
                generation_method=prediction.generation_method,
                generation_backend=prediction.generation_backend,
                generation_latency_ms=prediction.generation_latency_ms,
                model_confidence=prediction.confidence,
                model_version=prediction.version,
            )
            return result.preview_content, result

        solar_factor = self._solar_factor(anchor_timestamp)
        valid = np.isfinite(prediction.proxy)
        site_factor = float(np.nanmean(prediction.proxy)) if np.any(valid) else 0.45
        start = series_start or (anchor_timestamp - timedelta(days=1))
        end = series_end or anchor_timestamp
        site_series = self._infer_sarah_series(start, end, anchor_timestamp, site_factor)
        selected_series_point = self._nearest_series_point(site_series, anchor_timestamp)
        result = generate_sarah_proxy(
            proxy=prediction.proxy,
            preview_url=preview_url,
            frame=frame,
            proxy_basis=prediction.proxy_basis,
            nearest_note=nearest_note,
            legend=self._sarah_legend(),
            solar_factor=solar_factor,
            site_series=site_series,
            selected_series_timestamp_utc=selected_series_point.timestamp if selected_series_point else anchor_timestamp,
            nearest_series_timestamp_utc=selected_series_point.timestamp if selected_series_point else anchor_timestamp,
            generation_method=prediction.generation_method,
            generation_backend=prediction.generation_backend,
            generation_latency_ms=prediction.generation_latency_ms,
            model_confidence=prediction.confidence,
            model_version=prediction.version,
        )
        return result.preview_content, result

    def _build_inferred_frame(
        self,
        *,
        compare_mode: str,
        anchor_record: LiveProductRecord,
        anchor_timestamp: datetime,
        scope: str,
        preview_url: str,
        note: str,
        units: str | None,
        field_name: str,
        render_type: str,
        color_scale_name: str,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> SequenceFrame:
        return SequenceFrame(
            index=0,
            product_id=f"predicted-{compare_mode}:{anchor_record.product_id}",
            timestamp=anchor_timestamp,
            label=anchor_timestamp.strftime("%H:%M UTC"),
            frame_timestamp_utc=anchor_timestamp,
            selected_timestamp_utc=anchor_timestamp,
            product_timestamp_utc=anchor_timestamp,
            label_timestamp_utc=anchor_timestamp,
            is_exact_match=False,
            nearest_match_reason=note,
            source_collection_id=f"predicted:{compare_mode}",
            render_pipeline_id=f"workbench-{compare_mode}-predicted-model",
            scope=scope,
            field_name=field_name,
            units=units,
            render_type=render_type,
            color_scale_name=color_scale_name,
            preview_url=preview_url,
            access_status=PayloadAccessStatus.METADATA_ONLY,
            detail_href=None,
            note=note,
            metrics=FrameMetric(scene_note=note),
            selected_coordinate=self._selected_coordinate_model(selected_coordinate),
            **self._frame_viewer_metadata(
                scope=scope,
                preview_bbox=self._frame_preview_bbox(
                    record=anchor_record,
                    scope=scope,
                    render_pipeline_id=f"workbench-{compare_mode}-predicted-model",
                ),
                selected_coordinate=selected_coordinate,
            ),
        )

    def _infer_sarah_series(
        self,
        start: datetime,
        end: datetime,
        anchor_timestamp: datetime,
        site_factor: float,
    ) -> list[SarahTimeseriesPoint]:
        points: list[SarahTimeseriesPoint] = []
        current = start.replace(minute=0, second=0, microsecond=0)
        if current > start:
            current -= timedelta(hours=1)
        attenuation = max(0.08, min(0.92, 1.0 - 0.82 * site_factor))
        while current <= end:
            solar = self._solar_factor(current)
            value = 900.0 * solar * attenuation
            points.append(
                SarahTimeseriesPoint(
                    timestamp=current,
                    value=float(value),
                    nearest_map_timestamp_utc=anchor_timestamp,
                    is_exact_match=abs((current - anchor_timestamp).total_seconds()) < 60,
                )
            )
            current += timedelta(hours=1)
        return points

    def _solar_factor(self, timestamp: datetime) -> float:
        hour = timestamp.hour + (timestamp.minute / 60)
        return max(0.0, math.cos((hour - 12.0) * math.pi / 12.0))

    def _workbench_unavailable_response(
        self,
        *,
        compare_mode: str,
        anchor_time: datetime,
        anchor_frame: SequenceFrame,
        scope: str,
        raw_view_type: str,
        site_label: str,
        body: str,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> WorkbenchCompareResponse:
        return WorkbenchCompareResponse(
            anchor_source="MSG/SEVIRI",
            anchor_timestamp_utc=anchor_time,
            anchor_scope=scope,
            anchor_region=scope.title(),
            anchor_view_type=raw_view_type,
            compared_source=self._workbench_compare_source_name(compare_mode),
            compared_timestamp_utc=None,
            official_timestamp_utc=None,
            predicted_timestamp_utc=None,
            resolution_mode="unavailable",
            provenance_mode="unavailable",
            match_type="unavailable",
            match_offset_minutes=None,
            source_lag_minutes=None,
            benchmark_lag_minutes=None,
            generation_method=None,
            generation_backend=None,
            generation_latency_ms=None,
            official_status="unavailable",
            model_confidence=None,
            model_version=None,
            anchor_frame_url=anchor_frame.preview_url,
            compared_frame_url=None,
            official_frame_url=None,
            predicted_frame_url=None,
            anchor_frame=anchor_frame,
            compared_frame=None,
            official_frame=None,
            predicted_frame=None,
            compare_summary=body,
            interpretation_cards=self._workbench_interpretation_cards(
                compare_mode=compare_mode,
                raw_view_type=raw_view_type,
                scope=scope,
                match_type="unavailable",
                nearest_match_reason=body,
                site_label=site_label,
            ),
            provenance_note=body,
            availability=AvailabilityNote(
                state=AvailabilityState.UNAVAILABLE,
                title="Comparison unavailable",
                body=body,
            ),
            legend=[],
            predicted_legend=[],
            stats=[ViewerStat(label="Resolution", value="Unavailable")],
            site_series=[],
            official_site_series=[],
            predicted_site_series=[],
            selected_series_timestamp_utc=None,
            nearest_series_timestamp_utc=None,
            official_selected_series_timestamp_utc=None,
            official_nearest_series_timestamp_utc=None,
            predicted_selected_series_timestamp_utc=None,
            predicted_nearest_series_timestamp_utc=None,
            selected_coordinate=self._selected_coordinate_model(selected_coordinate),
        )

    def _workbench_agreement_stat(
        self,
        *,
        compare_mode: str,
        official_stats: list[ViewerStat],
        inferred: _InferredCompareContext | None,
    ) -> ViewerStat | None:
        if inferred is None:
            return None
        if compare_mode == "cloud_mask":
            official_cloud = self._percent_stat_value(official_stats, "Cloud")
            predicted_cloud = self._percent_stat_value(inferred.stats, "Derived cloud share")
            if official_cloud is None or predicted_cloud is None:
                return None
            delta = predicted_cloud - official_cloud
            return ViewerStat(
                label="Cloud share delta",
                value=f"{delta:+.0f} pp",
                help="Generated minus official cloud share. Smaller absolute values mean the generated mask is closer to the aligned official field.",
            )
        if compare_mode == "cloud_top":
            official_median = self._km_stat_value(official_stats, "Median CTH")
            predicted_median = self._km_stat_value(inferred.stats, "Predicted median")
            if official_median is None or predicted_median is None:
                return None
            delta = predicted_median - official_median
            return ViewerStat(
                label="Median-top delta",
                value=f"{delta:+.1f} km",
                help="Generated minus official median cloud-top height. Smaller absolute values mean the generated field is closer to the aligned official frame.",
            )
        return None

    def _stat_value(self, stats: list[ViewerStat], label: str) -> str | None:
        for stat in stats:
            if stat.label == label:
                return stat.value
        return None

    def _percent_stat_value(self, stats: list[ViewerStat], label: str) -> float | None:
        value = self._stat_value(stats, label)
        if not value or "%" not in value:
            return None
        try:
            return float(value.replace("%", "").strip())
        except ValueError:
            return None

    def _km_stat_value(self, stats: list[ViewerStat], label: str) -> float | None:
        value = self._stat_value(stats, label)
        if not value or "km" not in value.lower():
            return None
        try:
            return float(value.lower().replace("km", "").strip())
        except ValueError:
            return None

    def _render_cloud_mask_frame(self, record: LiveProductRecord, scope: str) -> bytes:
        prepared = CLOUD_MASK_GRIB_RENDERER.render_image(record, scope=scope)
        return self._encode_png_image(prepared)

    def _render_cth_frame(self, record: LiveProductRecord, scope: str) -> bytes:
        prepared = CTH_GRIB_RENDERER.render_image(record, scope=scope)
        return self._encode_png_image(prepared)

    def _render_cloud_type_frame(self, record: LiveProductRecord, scope: str) -> bytes:
        image_path = self._download_entry_asset(
            record,
            cache_folder="cloud-type-quicklooks",
            matcher=lambda name: (
                name.lower().endswith((".png", ".jpg", ".jpeg"))
                and "qck-image-ct--" in name.lower()
                and "ctph" not in name.lower()
                and "ctt" not in name.lower()
                and "ctp" not in name.lower()
                and "cld" not in name.lower()
            ),
        )
        with Image.open(image_path) as image:
            prepared = self._prepare_cloud_type_quicklook(image.convert("RGBA"), scope=scope)
        if scope == "germany":
            prepared = self._crop_rectilinear_preview(prepared, record.bbox, EUROPE_CONTEXT_BBOX)
        return self._encode_png_image(prepared)

    def _prepare_cloud_type_quicklook(self, image: Image.Image, *, scope: str) -> Image.Image:
        width, height = image.size
        left_ratio, top_ratio, right_ratio, bottom_ratio = _CLOUD_TYPE_QUICKLOOK_CROP_FRACTIONS
        left = int(width * left_ratio)
        top = int(height * top_ratio)
        right = int(width * right_ratio)
        bottom = int(height * bottom_ratio)
        prepared = image.crop((left, top, right, bottom))
        if scope == "globe":
            prepared = self._cloud_type_globe_clean(prepared)
        return prepared

    def _cloud_type_globe_clean(self, image: Image.Image) -> Image.Image:
        width, height = image.size
        cleaned_array = np.asarray(image.copy(), dtype=np.uint8).copy()
        alpha = cleaned_array[:, :, 3] > 0
        if np.any(alpha):
            rgb = cleaned_array[:, :, :3].astype(np.int16)
            chroma = rgb.max(axis=2) - rgb.min(axis=2)
            luminance = rgb.mean(axis=2)
            background_candidate = alpha & (chroma <= 18) & (luminance >= 120) & (luminance <= 225)

            yy, xx = np.indices((height, width))
            cy, cx = height / 2.0, width / 2.0
            radius = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
            max_radius = float(radius[alpha].max())
            seed_mask = background_candidate & (radius >= max_radius * 0.9)

            visited = np.zeros_like(background_candidate, dtype=bool)
            queue: deque[tuple[int, int]] = deque((int(y), int(x)) for y, x in np.argwhere(seed_mask))
            while queue:
                y, x = queue.popleft()
                if visited[y, x]:
                    continue
                visited[y, x] = True
                for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                    if (
                        0 <= ny < height
                        and 0 <= nx < width
                        and background_candidate[ny, nx]
                        and not visited[ny, nx]
                    ):
                        queue.append((ny, nx))

            cleaned_array[visited, 3] = 0

        inset = max(24, int(min(width, height) * 0.07))
        mask = Image.new("L", (width, height), 0)
        draw = ImageDraw.Draw(mask)
        draw.ellipse((inset, inset, width - inset, height - inset), fill=255)
        cleaned_array[:, :, 3] = np.minimum(cleaned_array[:, :, 3], np.asarray(mask, dtype=np.uint8))
        cleaned = Image.fromarray(cleaned_array, mode="RGBA")

        target = 1400
        scale = target / max(cleaned.width, cleaned.height)
        resized = cleaned.resize(
            (
                max(1, int(round(cleaned.width * scale))),
                max(1, int(round(cleaned.height * scale))),
            ),
            Image.Resampling.NEAREST,
        )
        canvas = Image.new("RGBA", (target, target), (0, 0, 0, 0))
        offset = ((target - resized.width) // 2, (target - resized.height) // 2)
        canvas.alpha_composite(resized, offset)
        return canvas

    def _download_entry_asset(
        self,
        record: LiveProductRecord,
        *,
        cache_folder: str,
        matcher: Callable[[str], bool],
    ) -> Path:
        cache_root = settings.artifact_root / cache_folder
        cache_root.mkdir(parents=True, exist_ok=True)
        for link in record.entry_links:
            name = self._entry_name(link)
            href = str(link.get("href") or "")
            if not href or not matcher(name):
                continue
            entry_path = Path(name)
            safe_entry = self._safe_product_name(entry_path.stem)[:72]
            safe_product = self._safe_product_name(record.product_id)[:72]
            destination = cache_root / f"{safe_product}-{safe_entry}{entry_path.suffix.lower()}"
            if not destination.exists():
                eumetsat_client.download_to_path(href, destination)
            return destination
        raise RuntimeError(f"No matching entry asset was found for {record.product_id}.")

    def _crop_rectilinear_preview(
        self,
        image: Image.Image,
        source_bbox: tuple[float, float, float, float],
        target_bbox: tuple[float, float, float, float],
    ) -> Image.Image:
        source_lon_min, source_lat_min, source_lon_max, source_lat_max = source_bbox
        target_lon_min, target_lat_min, target_lon_max, target_lat_max = target_bbox
        if source_lon_max <= source_lon_min or source_lat_max <= source_lat_min:
            return image
        width, height = image.size
        x0 = max(0, min(width - 1, int((target_lon_min - source_lon_min) / (source_lon_max - source_lon_min) * width)))
        x1 = max(1, min(width, int((target_lon_max - source_lon_min) / (source_lon_max - source_lon_min) * width)))
        y0 = max(0, min(height - 1, int((source_lat_max - target_lat_max) / (source_lat_max - source_lat_min) * height)))
        y1 = max(1, min(height, int((source_lat_max - target_lat_min) / (source_lat_max - source_lat_min) * height)))
        if x1 <= x0 or y1 <= y0:
            return image
        return image.crop((x0, y0, x1, y1))

    def _compose_source_preview(
        self,
        image: Image.Image,
        *,
        title: str,
        subtitle: str,
        source_label: str,
        legend: list[ViewerLegendItem],
        accent: str,
        discrete: bool,
        footer: str,
    ) -> bytes:
        canvas = Image.new("RGBA", (1280, 720), "#07111d")
        draw = ImageDraw.Draw(canvas)
        draw.rounded_rectangle((28, 24, 1252, 696), radius=34, fill=(8, 17, 29, 255), outline=(255, 255, 255, 26), width=2)
        draw.rounded_rectangle((48, 48, 918, 672), radius=28, fill=(5, 13, 24, 235), outline=(255, 255, 255, 18), width=1)
        draw.rounded_rectangle((942, 48, 1230, 672), radius=28, fill=(6, 15, 27, 242), outline=(255, 255, 255, 20), width=1)

        prepared = image.copy()
        stage_width = 870
        stage_height = 624
        ratio = min(stage_width / max(prepared.width, 1), stage_height / max(prepared.height, 1))
        prepared = prepared.resize(
            (
                max(1, int(round(prepared.width * ratio))),
                max(1, int(round(prepared.height * ratio))),
            ),
            Image.Resampling.NEAREST if discrete else Image.Resampling.BILINEAR,
        )
        offset_x = 48 + (870 - prepared.width) // 2
        offset_y = 48 + (624 - prepared.height) // 2
        canvas.alpha_composite(prepared, (offset_x, offset_y))

        r, g, b = self._hex_to_rgb(accent)
        draw.rounded_rectangle((968, 76, 1206, 120), radius=18, fill=(r, g, b, 52))
        draw.text((968, 86), title, fill=(248, 251, 255, 246))
        draw.text((968, 126), subtitle, fill=(201, 223, 239, 236))
        draw.text((968, 156), source_label, fill=(170, 203, 226, 228))

        y = 228
        for item in legend[:4]:
            rr, gg, bb = self._hex_to_rgb(item.color)
            draw.rounded_rectangle((968, y, 1206, y + 60), radius=16, fill=(16, 29, 43, 240), outline=(255, 255, 255, 18), width=1)
            draw.rounded_rectangle((984, y + 14, 1012, y + 38), radius=12, fill=(rr, gg, bb, 255))
            draw.text((1026, y + 10), item.label, fill=(243, 248, 252, 244))
            if item.description:
                for line_index, line in enumerate(self._wrapped_lines(item.description, 26)[:2]):
                    draw.text((1026, y + 28 + line_index * 14), line, fill=(172, 201, 223, 224))
            y += 72

        draw.rounded_rectangle((968, 548, 1206, 646), radius=18, fill=(16, 29, 43, 240), outline=(255, 255, 255, 18), width=1)
        draw.text((982, 566), "How to read", fill=(244, 248, 252, 240))
        for line_index, line in enumerate(self._wrapped_lines(footer, 28)):
            draw.text((982, 592 + line_index * 16), line, fill=(185, 210, 228, 228))

        output = io.BytesIO()
        canvas.convert("RGB").save(output, format="PNG", optimize=True)
        return output.getvalue()

    def _encode_png_image(self, image: Image.Image) -> bytes:
        output = io.BytesIO()
        image.save(output, format="PNG", optimize=True)
        return output.getvalue()

    def _render_sarah_map(
        self,
        record: LiveProductRecord,
        spatial_mode: str,
        site_id: str,
        timestamp: datetime,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> bytes:
        site = self._site_for_request(site_id, selected_coordinate)
        with self._open_sarah_dataset(record) as dataset:
            variable_name, lat_name, lon_name = self._sarah_layout(dataset)
            data_array = dataset[variable_name]
            if "time" in data_array.dims:
                selected_time = self._nearest_dataset_time(data_array["time"].values, timestamp)
                frame = data_array.sel(time=np.datetime64(selected_time.replace(tzinfo=None)), method="nearest")
            else:
                selected_time = timestamp
                frame = data_array

            bbox = (
                coordinate_site_context_bbox(selected_coordinate)
                if selected_coordinate is not None and spatial_mode == "site"
                else self._sarah_bbox(spatial_mode, site)
            )
            cropped = self._crop_data_array(frame, lat_name, lon_name, bbox)
            values = np.asarray(cropped.values, dtype=float)
            lat_values = np.asarray(cropped[lat_name].values, dtype=float)
            lon_values = np.asarray(cropped[lon_name].values, dtype=float)

        if values.ndim != 2:
            raise RuntimeError("Expected a 2D SARAH map slice.")

        if lat_values[0] < lat_values[-1]:
            values = np.flipud(values)
            lat_values = lat_values[::-1]

        rgba = self._colorize(values, bright_floor=spatial_mode == "germany")
        image = Image.fromarray(rgba, mode="RGBA").resize((1240, 800), Image.Resampling.BILINEAR)
        canvas = Image.new("RGBA", image.size, "#07111d")
        canvas.alpha_composite(image)

        draw = ImageDraw.Draw(canvas)
        if spatial_mode == "site":
            x, y = self._site_marker(site, lat_values, lon_values, canvas.size)
            self._draw_marker(draw, x, y)

        output = io.BytesIO()
        canvas.convert("RGB").save(output, format="PNG", optimize=True)
        return output.getvalue()

    def _open_sarah_dataset(self, record: LiveProductRecord):
        path = self._ensure_sarah_nc_path(record)
        return xr.open_dataset(path)

    def _ensure_sarah_nc_path(self, record: LiveProductRecord) -> Path:
        cache_root = self._sarah_cache_root()
        local_stub = self._safe_product_name(record.product_id)
        for candidate in self._sarah_cached_dataset_candidates(cache_root, local_stub):
            try:
                self._validate_sarah_dataset_path(candidate)
                return candidate
            except Exception as exc:
                logger.warning(
                    "sarah_cache_invalid product_id=%s path=%s error=%s",
                    record.product_id,
                    candidate.name,
                    exc,
                )
                self._delete_sarah_cache_paths(candidate, invalidate_product_id=record.product_id)

        source_url, file_name = self._sarah_source_url(record)
        if not source_url:
            raise RuntimeError("No downloadable SARAH payload entry was available.")

        self._prune_sarah_cache(cache_root)

        suffix = Path(file_name or "sarah.nc").suffix.lower() or ".nc"
        download_path = cache_root / f"{local_stub}{suffix}"

        if download_path.suffix.lower() == ".zip":
            return self._ensure_sarah_dataset_from_archive(
                record=record,
                source_url=source_url,
                archive_path=download_path,
                cache_root=cache_root,
                local_stub=local_stub,
            )
        return self._ensure_downloaded_sarah_dataset(
            record=record,
            source_url=source_url,
            dataset_path=download_path,
            cache_root=cache_root,
        )

    def _sarah_source_url(self, record: LiveProductRecord) -> tuple[str | None, str]:
        for link in record.entry_links:
            href = str(link.get("href") or "")
            name = self._entry_name(link)
            if name.lower().endswith((".nc", ".nc4", ".zip")):
                return href, name
        return record.download_url, f"{self._safe_product_name(record.product_id)}.nc"

    def _entry_name(self, link: dict[str, Any]) -> str:
        title = str(link.get("title") or "")
        if title:
            return title
        href = str(link.get("href") or "")
        if not href:
            return "entry"
        query = parse_qs(urlparse(href).query)
        return query.get("name", ["entry"])[0]

    def _sarah_layout(self, dataset: xr.Dataset) -> tuple[str, str, str]:
        variable_name = next((name for name in dataset.data_vars if name.lower() == "sis"), "")
        if not variable_name:
            raise RuntimeError("No SIS variable was found in the SARAH dataset.")
        lat_name = "lat" if "lat" in dataset.coords else "latitude"
        lon_name = "lon" if "lon" in dataset.coords else "longitude"
        return variable_name, lat_name, lon_name

    def _dataset_times(self, values: Any) -> list[datetime]:
        return [self._np_dt(value) for value in np.asarray(values).reshape(-1)]

    def _nearest_dataset_time(self, values: Any, target_time: datetime) -> datetime:
        times = self._dataset_times(values)
        return min(times, key=lambda item: abs((item - target_time).total_seconds()))

    def _default_sarah_time(self, data_array: xr.DataArray) -> datetime:
        dims_to_reduce = [dimension for dimension in data_array.dims if dimension != "time"]
        if not dims_to_reduce:
            return self._dataset_times(data_array["time"].values)[0]
        reduced = data_array.mean(dim=dims_to_reduce, skipna=True)
        best_index = int(np.nanargmax(np.asarray(reduced.values)))
        return self._dataset_times(reduced["time"].values)[best_index]

    def _crop_data_array(
        self,
        data_array: xr.DataArray,
        lat_name: str,
        lon_name: str,
        bbox: tuple[float, float, float, float] | None,
    ):
        if bbox is None:
            return data_array
        lon_min, lat_min, lon_max, lat_max = bbox
        return data_array.sel(
            {
                lon_name: self._coord_slice(np.asarray(data_array[lon_name].values, dtype=float), lon_min, lon_max),
                lat_name: self._coord_slice(np.asarray(data_array[lat_name].values, dtype=float), lat_min, lat_max),
            }
        )

    def _coord_slice(self, values: np.ndarray, start: float, end: float) -> slice:
        if values[0] <= values[-1]:
            return slice(start, end)
        return slice(end, start)

    def _colorize(self, values: np.ndarray, *, bright_floor: bool = False) -> np.ndarray:
        clean = np.where(np.isfinite(values), values, np.nan)
        normalized = np.clip(clean / 900.0, 0.0, 1.0)
        stops = self._sarah_color_stops(bright_floor=bright_floor)
        positions = np.linspace(0.0, 1.0, len(stops))
        channels = [np.interp(np.nan_to_num(normalized, nan=0.0), positions, stops[:, index]) for index in range(3)]
        rgb = np.stack(channels, axis=-1).astype(np.uint8)
        alpha = np.where(np.isfinite(clean), 255, 0).astype(np.uint8)
        return np.dstack([rgb, alpha])

    def _sarah_color_stops(self, *, bright_floor: bool = False) -> np.ndarray:
        if bright_floor:
            return np.array(
                [
                    [31, 68, 104],
                    [49, 103, 149],
                    [68, 141, 181],
                    [101, 186, 194],
                    [212, 193, 101],
                    [246, 238, 196],
                ],
                dtype=float,
            )
        return np.array(
            [
                [8, 19, 34],
                [24, 73, 116],
                [47, 130, 177],
                [97, 182, 189],
                [212, 193, 101],
                [246, 238, 196],
            ],
            dtype=float,
        )

    def _draw_gradient_scale(self, draw: ImageDraw.ImageDraw, *, x: int, y: int, width: int, height: int) -> None:
        stops = self._sarah_color_stops()
        positions = np.linspace(0.0, 1.0, len(stops))
        for offset in range(width):
            ratio = offset / max(width - 1, 1)
            color = tuple(int(np.interp(ratio, positions, stops[:, channel])) for channel in range(3))
            draw.line((x + offset, y, x + offset, y + height), fill=color, width=1)
        draw.rounded_rectangle((x, y, x + width, y + height), radius=9, outline=(255, 255, 255, 70), width=1)

    def _site_marker(self, site, lat_values: np.ndarray, lon_values: np.ndarray, size: tuple[int, int]) -> tuple[float, float]:
        width, height = size
        row = int(np.abs(lat_values - site.latitude).argmin())
        col = int(np.abs(lon_values - site.longitude).argmin())
        x = 36 + (col / max(len(lon_values) - 1, 1)) * (width - 72)
        y = 36 + (row / max(len(lat_values) - 1, 1)) * (height - 72)
        return x, y

    def _draw_marker(self, draw: ImageDraw.ImageDraw, x: float, y: float) -> None:
        draw.ellipse((x - 10, y - 10, x + 10, y + 10), fill=(255, 218, 109, 230), outline=(255, 255, 255, 255), width=2)
        draw.ellipse((x - 20, y - 20, x + 20, y + 20), outline=(255, 218, 109, 110), width=2)

    def _draw_bbox_outline(
        self,
        draw: ImageDraw.ImageDraw,
        *,
        source_bbox: tuple[float, float, float, float],
        target_bbox: tuple[float, float, float, float],
        canvas_size: tuple[int, int],
        outline: tuple[int, int, int, int],
    ) -> None:
        source_lon_min, source_lat_min, source_lon_max, source_lat_max = source_bbox
        target_lon_min, target_lat_min, target_lon_max, target_lat_max = target_bbox
        width, height = canvas_size
        x0 = (target_lon_min - source_lon_min) / max(source_lon_max - source_lon_min, 1e-6) * width
        x1 = (target_lon_max - source_lon_min) / max(source_lon_max - source_lon_min, 1e-6) * width
        y0 = (source_lat_max - target_lat_max) / max(source_lat_max - source_lat_min, 1e-6) * height
        y1 = (source_lat_max - target_lat_min) / max(source_lat_max - source_lat_min, 1e-6) * height
        draw.rounded_rectangle((x0, y0, x1, y1), radius=18, outline=outline, width=3)

    def _wrapped_lines(self, text: str, max_chars: int) -> list[str]:
        words = text.split()
        if not words:
            return [""]
        lines: list[str] = []
        current = words[0]
        for word in words[1:]:
            candidate = f"{current} {word}"
            if len(candidate) <= max_chars:
                current = candidate
                continue
            lines.append(current)
            current = word
        lines.append(current)
        return lines[:3]

    def _hex_to_rgb(self, value: str) -> tuple[int, int, int]:
        stripped = value.lstrip("#")
        if len(stripped) != 6:
            return 125, 187, 210
        return tuple(int(stripped[index : index + 2], 16) for index in range(0, 6, 2))

    def _sarah_bbox(self, spatial_mode: str, site) -> tuple[float, float, float, float] | None:
        if spatial_mode == "globe":
            return None
        if spatial_mode == "germany":
            return EUROPE_CONTEXT_BBOX
        if spatial_mode == "site":
            return (
                max(site.longitude - 3.0, -65.0),
                max(site.latitude - 2.5, -65.0),
                min(site.longitude + 3.0, 65.0),
                min(site.latitude + 2.5, 65.0),
            )
        return BROADER_GERMANY_CONTEXT_BBOX

    def _bbox_for_scope(
        self,
        scope: str,
        *,
        default: tuple[float, float, float, float] | None = None,
    ) -> tuple[float, float, float, float]:
        if scope == "germany":
            return EUROPE_CONTEXT_BBOX
        return default or EUROPE_CONTEXT_BBOX

    def _normalized_preview_bbox(
        self,
        bbox: tuple[float, float, float, float] | list[float] | None,
    ) -> tuple[float, float, float, float] | None:
        if bbox is None or len(bbox) != 4:
            return None
        try:
            lon_min, lat_min, lon_max, lat_max = (float(value) for value in bbox)
        except (TypeError, ValueError):
            return None
        if not all(math.isfinite(value) for value in (lon_min, lat_min, lon_max, lat_max)):
            return None
        if lon_max <= lon_min or lat_max <= lat_min:
            return None
        return (lon_min, lat_min, lon_max, lat_max)

    def _bbox_from_coordinate_values(
        self,
        lat_values: np.ndarray,
        lon_values: np.ndarray,
    ) -> tuple[float, float, float, float] | None:
        finite_lats = np.asarray(lat_values, dtype=float).reshape(-1)
        finite_lons = np.asarray(lon_values, dtype=float).reshape(-1)
        finite_lats = finite_lats[np.isfinite(finite_lats)]
        finite_lons = finite_lons[np.isfinite(finite_lons)]
        if finite_lats.size == 0 or finite_lons.size == 0:
            return None
        return self._normalized_preview_bbox(
            (
                float(np.min(finite_lons)),
                float(np.min(finite_lats)),
                float(np.max(finite_lons)),
                float(np.max(finite_lats)),
            )
        )

    def _cloud_type_quicklook_bbox(
        self,
        bbox: tuple[float, float, float, float] | None,
    ) -> tuple[float, float, float, float] | None:
        normalized_bbox = self._normalized_preview_bbox(bbox)
        if normalized_bbox is None:
            return None
        lon_min, lat_min, lon_max, lat_max = normalized_bbox
        lon_span = lon_max - lon_min
        lat_span = lat_max - lat_min
        left_ratio, top_ratio, right_ratio, bottom_ratio = _CLOUD_TYPE_QUICKLOOK_CROP_FRACTIONS
        return self._normalized_preview_bbox(
            (
                lon_min + lon_span * left_ratio,
                lat_min + lat_span * (1.0 - bottom_ratio),
                lon_min + lon_span * right_ratio,
                lat_max - lat_span * top_ratio,
            )
        )

    def _frame_preview_bbox(
        self,
        *,
        record: LiveProductRecord,
        scope: str | None,
        render_pipeline_id: str,
    ) -> tuple[float, float, float, float] | None:
        if scope != "globe":
            return None
        normalized_bbox = self._normalized_preview_bbox(record.bbox)
        if normalized_bbox is None:
            return None
        if render_pipeline_id == "cloud-type-mtg-quicklook":
            return self._cloud_type_quicklook_bbox(normalized_bbox)
        return normalized_bbox

    def _wms_preview_time(self, value: datetime, *, scope: str, family: DataFamily) -> str:
        minutes = 15
        if family == DataFamily.SEVIRI and scope == "germany":
            minutes = 5
        rounded = value.astimezone(UTC).replace(second=0, microsecond=0)
        rounded = rounded - timedelta(minutes=rounded.minute % minutes)
        return live_catalog_service._wms_time(rounded)

    def _seviri_layer(self, view_type: str, scope: str) -> str | None:
        if view_type == "natural":
            return "msg_rss:rgb_natural_nrt" if scope == "germany" else "msg_fes:rgb_natural"
        if view_type == "ir":
            return "msg_fes:ir108"
        if view_type == "wv":
            return "msg_fes:wv062"
        return None

    def _seviri_availability(self, view_type: str, timestamp: datetime) -> AvailabilityNote:
        if view_type in {"natural", "hrv"} and self._is_germany_night(timestamp):
            return AvailabilityNote(
                state=AvailabilityState.LIMITED,
                title="This visible view is daylight-oriented",
                body="The requested frame remains available, but Natural Colour and HRV are most meaningful in daylight. IR and WV remain the stronger night-time views.",
            )
        return AvailabilityNote(
            state=AvailabilityState.READY,
            title="SEVIRI ready",
            body="The sequence is live and optimized for smooth frame stepping and calm playback.",
        )

    def _seviri_sequence_availability(
        self,
        *,
        view_type: str,
        timestamp: datetime,
        scope: str,
        source_collection_id: str,
    ) -> AvailabilityNote:
        if scope == "germany" and source_collection_id == SEVIRI_FULL_DISK_SOURCE.collection_id:
            daylight_note = ""
            if view_type in {"natural", "hrv"} and self._is_germany_night(timestamp):
                daylight_note = " Natural Colour and HRV remain daylight-oriented even while the fallback keeps the page populated."
            return AvailabilityNote(
                state=AvailabilityState.LIMITED,
                title="Germany rapid-scan feed is temporarily stale",
                body=(
                    "The page is using the freshest full-disc SEVIRI frames cropped to Germany so the viewer stays available while MSG15-RSS catches up."
                    f"{daylight_note}"
                ),
            )
        return self._seviri_availability(view_type, timestamp)

    def _seviri_support_note(self, view_type: str, scope: str, *, source_collection_id: str | None = None) -> str | None:
        del view_type
        if scope == "germany":
            if source_collection_id == SEVIRI_FULL_DISK_SOURCE.collection_id:
                return (
                    "Germany playback is temporarily backed by the full-disc HRSEVIRI collection because the rapid-scan RSS feed did not return fresh frames. "
                    f"The viewer keeps the same validated Germany framing box: {VALIDATED_GERMANY_RENDER_BBOX_LABEL}."
                )
            return (
                "Germany playback uses the MSG15-RSS rapid-scan collection and now standardizes every view onto "
                f"the validated Germany framing box: {VALIDATED_GERMANY_RENDER_BBOX_LABEL}."
            )
        if scope == "globe":
            return "Globe playback uses the full-disc HRSEVIRI collection and renders the requested channel or composite directly from the native scene payload."
        return None

    def _seviri_quiet_note(self, view_type: str, timestamp: datetime) -> str | None:
        if view_type not in {"natural", "hrv"}:
            return None
        if self._is_germany_night(timestamp):
            return "Natural Colour and HRV are daytime-oriented views. After dark, IR and WV remain the more physically reliable lenses."
        return None

    def _cloud_interpretation(self, product_mode: str) -> SourceInterpretation:
        if product_mode == "type":
            return SourceInterpretation(
                title="Cloud Type architecture",
                body="Cloud Type separates broader cloud regimes into interpretable scene classes, so the cloud field reads less like texture alone and more like organized structure.",
                why_it_matters="It helps viewers distinguish different cloud regimes quickly and gives the workbench a more explicit scene-interpretation layer than Cloud Mask alone.",
                skyfusion_story="This is the scene-structure branch of the four-source story: SEVIRI shows texture, Cloud Mask marks presence, and Cloud Type adds regime-level interpretation.",
                limitations="The live dashboard uses the currently discoverable cloud-type equivalent path, so this mode should be read as an operational live equivalent rather than the exact original MSG notebook path.",
                insights=[
                    "Cloud Type is now backed by a live EUMETSAT cloud-type equivalent collection.",
                    "It is most useful when compared side by side with Cloud Mask and SEVIRI.",
                    "Class boundaries are interpretive, not photographic.",
                ],
            )
        return SourceInterpretation(
            title="Explicit cloud structure",
            body="Cloud Mask turns a rich cloud image into a simple structure layer that separates cloudy from clearer areas and supports scene interpretation at a glance.",
            why_it_matters="It helps distinguish cloud/no-cloud structure and complements SEVIRI by translating texture into an explicit scene prior.",
            skyfusion_story="Within the four-source stack, this is the scene-structure layer that makes the cloud field easier to interpret and easier to use for model supervision.",
            limitations="It simplifies the scene and should complement the raw imagery rather than replace it.",
            insights=[
                "Cloud Mask behaved like a discrete class mask in the validated workflow.",
                "It is most valuable when read side by side with SEVIRI.",
                "Simple legends keep the layer readable for non-expert viewers.",
            ],
        )

    def _cth_interpretation(self) -> SourceInterpretation:
        return SourceInterpretation(
            title="Physical cloud-state context",
            body="CTH shows the height of the highest retrieved cloud top, giving a physically grounded view of the cloud scene beyond texture alone.",
            why_it_matters="It helps separate lower cloud situations from higher and deeper systems that usually matter more for radiation impact and nowcasting interpretation.",
            skyfusion_story="This is the physical cloud-context branch in the four-source stack, sitting between raw imagery and the radiation response.",
            limitations="CTH is not a full vertical profile and does not replace ceilometer backscatter or full cloud microphysics.",
            insights=[
                "Higher values point to deeper or colder-topped systems.",
                "Lower structures can look visually similar in imagery but behave differently radiatively.",
                "CTH adds physical context without abandoning the EUMETSAT-only story.",
            ],
        )

    def _sarah_map_interpretation(self) -> SourceInterpretation:
        return SourceInterpretation(
            title="Surface incoming shortwave radiation",
            body="The SARAH map shows SIS, the surface incoming shortwave radiation field, across the selected region and time step.",
            why_it_matters="It is the radiation-side benchmark and target inside the EUMETSAT-only stack, so it closes the loop between cloud evolution and irradiance consequence.",
            skyfusion_story="SEVIRI, Cloud Mask, and CTH explain the cloud side. SARAH shows the radiation-side result that the project ultimately cares about.",
            limitations="SARAH is a satellite-derived gridded field, not the same thing as a local ground pyranometer.",
            insights=[
                "Brighter zones indicate stronger shortwave input at the surface.",
                "Cloudier structures usually depress the field or make it less spatially uniform.",
                "Site extraction keeps the map tied to a concrete project location.",
            ],
        )

    def _sarah_timeseries_interpretation(self) -> SourceInterpretation:
        return SourceInterpretation(
            title="Site-level SIS evolution",
            body="The timeseries shows the nearest SARAH-3 SIS grid-cell values for the selected site over the chosen window.",
            why_it_matters="It turns the radiation field into a readable temporal benchmark that can be compared against cloud evolution and future model outputs.",
            skyfusion_story="This is the radiation objective panel in the four-source story: the cloud-side pages explain why the curve rises, falls, or becomes irregular.",
            limitations="Nearest-grid-cell extraction is site-focused but still remains a gridded satellite product rather than exact local ground truth.",
            insights=[
                "Daily humps usually follow the solar cycle.",
                "Depressed or broken peaks often indicate stronger cloud effects.",
                "Multiple SIS files are combined so the chart behaves like a continuous site series.",
            ],
        )

    def _seviri_interpretation(self, view_type: str) -> SourceInterpretation:
        if view_type == "ir":
            return SourceInterpretation(
                title="IR 10.8 um cloud structure",
                body="IR highlights cloud-top temperature structure, making colder and usually higher clouds stand out more clearly than in a visual composite.",
                why_it_matters="It stays useful through day and night, which makes it one of the most dependable views for continuous temporal interpretation.",
                skyfusion_story="This is still raw SEVIRI, but in a physically richer lens that helps the user read cold high cloud signatures and cloud evolution.",
                limitations="It remains an image view rather than an explicit cloud-physics retrieval.",
                insights=[
                    "Colder high cloud usually appears more prominent here.",
                    "IR keeps the playback meaningful at night.",
                    "It is especially useful when daylight-oriented views are less informative.",
                ],
            )
        if view_type == "wv":
            return SourceInterpretation(
                title="Water vapour flow context",
                body="WV emphasizes upper-level moisture and synoptic-scale flow patterns that shape the broader cloud environment.",
                why_it_matters="It helps the viewer read upstream moisture transport and large-scale organization rather than just local cloud texture.",
                skyfusion_story="This is still part of the raw-evolution branch, but with more emphasis on flow and upper-level structure around Germany.",
                limitations="It is not a direct surface-radiation product and should be interpreted as atmospheric context.",
                insights=[
                    "WV remains useful day and night.",
                    "The view is strongest for upper-level structure and flow patterns.",
                    "It complements the cloud-scene pages rather than replacing them.",
                ],
            )
        if view_type == "hrv":
            return SourceInterpretation(
                title="High-resolution visible detail",
                body="HRV is the fine-texture daytime SEVIRI view for cloud edges, small-scale texture, and subtle daytime cloud detail.",
                why_it_matters="It sharpens the image story when daylight is available and helps reveal edges and texture that matter for local interpretation.",
                skyfusion_story="This remains part of the raw-evolution branch, but focused on the finest daytime cloud detail in the four-source stack.",
                limitations="HRV is daytime-oriented, so it is less meaningful in low-light periods than IR or WV.",
                insights=[
                    "HRV is most meaningful in daylight.",
                    "It adds cloud-edge detail that broader views can smooth out.",
                    "It is the sharpest daytime lens in the selected SEVIRI set.",
                ],
            )
        return SourceInterpretation(
            title="Human-readable cloud overview",
            body="Natural Colour gives the most human-readable overview of the cloud field, making the scene immediately legible for a supervisor-facing narrative.",
            why_it_matters="It is the easiest entry point for understanding the cloud scene before moving into more physically specific views.",
            skyfusion_story="This is still the raw cloud-evolution branch, presented in the most intuitive way for explaining the selected EUMETSAT-only stack.",
            limitations="It is daylight-oriented and not the strongest option after dark.",
            insights=[
                "Natural Colour is ideal for a quick scene read.",
                "It works best alongside IR and WV for round-the-clock interpretation.",
                "The Germany workflow uses the rapid-scan path for smoother local playback.",
            ],
        )

    def _seviri_legend(self, view_type: str) -> list[ViewerLegendItem]:
        if view_type == "ir":
            return [
                ViewerLegendItem(label="Very cold / highest cloud", color="#300b4d", description="Coldest high cloud is driven into the deep purple end of the IR enhancement."),
                ViewerLegendItem(label="Structured mid field", color="#20968d", description="Teal-green tones keep the mid-temperature cloud field readable without flattening texture."),
                ViewerLegendItem(label="Warmer surface / lower cloud", color="#f7ec5c", description="Yellow highlights warmer radiating surfaces and lower cloud layers."),
            ]
        if view_type == "wv":
            return [
                ViewerLegendItem(label="Drier upper air", color="#290e54", description="Dark violet-blue tones indicate drier upper-tropospheric structure."),
                ViewerLegendItem(label="Moisture plume", color="#2ca895", description="Blue-green plumes highlight upper-level moisture transport and synoptic structure."),
                ViewerLegendItem(label="Cold moist signal", color="#f8f178", description="Pale yellow highlights colder, moisture-rich upper-level features."),
            ]
        if view_type == "hrv":
            return [
                ViewerLegendItem(label="Low reflectance", color="#161c44", description="Deep blue shadows indicate lower daytime reflectance."),
                ViewerLegendItem(label="Textured daytime cloud", color="#279095", description="Blue-teal tones preserve the fine-texture HRV cloud field."),
                ViewerLegendItem(label="Bright reflective cloud", color="#f1e670", description="Warm yellow accents mark the brightest cloud tops and reflective surfaces."),
            ]
        return [
            ViewerLegendItem(label="Cloud field", color="#d6ecf2", description="Human-readable cloud field overview."),
            ViewerLegendItem(label="Land / sea background", color="#244a63", description="Underlying surface context."),
            ViewerLegendItem(label="Sunlit brighter structure", color="#f3d58b", description="Sunlit detail that helps scene reading in daylight."),
        ]

    def _cloud_legend(self, product_mode: str) -> list[ViewerLegendItem]:
        if product_mode == "type":
            return [
                ViewerLegendItem(label="Cloud free land", color="#007500", description="Operational land-clear class in the quicklook legend."),
                ViewerLegendItem(label="Cloud very low opaque", color="#ff624a", description="Lowest opaque cloud regime."),
                ViewerLegendItem(label="Cloud medium opaque", color="#ffec00", description="Mid-level opaque cloud field."),
                ViewerLegendItem(label="High thick", color="#18d8df", description="Semi-transparent high thick cloud."),
                ViewerLegendItem(label="Cloud free sea", color="#202080", description="Operational sea-clear class."),
                ViewerLegendItem(label="Snow/ice land", color="#b6c8de", description="Bright cryosphere surface class over land."),
                ViewerLegendItem(label="Cloud fractional", color="#ec00ec", description="Broken or fractional cloud cover."),
                ViewerLegendItem(label="Cloud low opaque", color="#ffa51d", description="Low opaque cloud field."),
                ViewerLegendItem(label="Cloud high opaque", color="#e5df9d", description="Higher opaque cloud class."),
                ViewerLegendItem(label="High thin", color="#4966d8", description="Semi-transparent high thin cloud."),
                ViewerLegendItem(label="High mean thick", color="#86c7e8", description="Semi-transparent high mean-thick cloud."),
            ]
        return [
            ViewerLegendItem(label="Clear over water", color="#20486e", description="Discrete water-clear mask state."),
            ViewerLegendItem(label="Clear over land", color="#99835c", description="Discrete land-clear mask state."),
            ViewerLegendItem(label="Cloud", color="#e6f1f8", description="Cloud detected in the decoded MSG mask."),
            ViewerLegendItem(label="No data / off-disc", color="#0d1723", description="Outside coverage or no-data state."),
        ]

    def _cth_legend(self) -> list[ViewerLegendItem]:
        return [
            ViewerLegendItem(label="Lower cloud top", color="#1a3454", description="Lower retrieved cloud-top height."),
            ViewerLegendItem(label="Mid-level cloud top", color="#4ca5c1", description="Intermediate cloud-top range."),
            ViewerLegendItem(label="Higher cloud top", color="#f1bc6a", description="Higher or deeper cloud-top structure."),
        ]

    def _sarah_legend(self) -> list[ViewerLegendItem]:
        return [
            ViewerLegendItem(label="Lower SIS", color="#184974", description="Lower surface shortwave input."),
            ViewerLegendItem(label="Moderate SIS", color="#61b6bd", description="Mid-range radiation context."),
            ViewerLegendItem(label="Higher SIS", color="#f0d26b", description="Stronger incoming shortwave radiation."),
        ]

    def _is_germany_night(self, timestamp: datetime) -> bool:
        local_hour = timestamp.astimezone().hour
        return local_hour < 6 or local_hour >= 19

    def _selected_coordinate_model(self, coordinate: GermanyCoordinate | None) -> SelectedCoordinate | None:
        if coordinate is None:
            return None
        return SelectedCoordinate(
            latitude=coordinate.latitude,
            longitude=coordinate.longitude,
            label=coordinate.label,
        )

    def _coordinate_site(self, coordinate: GermanyCoordinate) -> SitePreset:
        return SitePreset(
            id=coordinate.site_id,
            label=f"Custom {coordinate.label}",
            latitude=coordinate.latitude,
            longitude=coordinate.longitude,
            summary="User-entered coordinate inside the validated Germany range.",
        )

    def _site_for_request(self, site_id: str, selected_coordinate: GermanyCoordinate | None = None) -> SitePreset:
        if selected_coordinate is not None:
            return self._coordinate_site(selected_coordinate)
        return self._site(site_id)

    def _sarah_site_presets(self, selected_coordinate: GermanyCoordinate | None = None) -> list[SitePreset]:
        if selected_coordinate is None:
            return SITE_PRESETS
        return [self._coordinate_site(selected_coordinate), *SITE_PRESETS]

    def _site(self, site_id: str):
        return SITE_PRESET_MAP.get(site_id.lower(), SITE_PRESET_MAP["buttenwiesen"])

    def _sarah_query_context(
        self,
        *,
        site_id: str,
        spatial_mode: str,
        date_from: datetime | None,
        date_to: datetime | None,
        latest: bool,
        selected_timestamp: datetime | None,
        variable: str,
        default_lookback: timedelta,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> _SarahQueryContext:
        site = self._site_for_request(site_id, selected_coordinate)
        normalized_mode = self._normalized_choice(spatial_mode, {"site", "germany", "broader", "domain", "globe"}, "site")
        if normalized_mode == "domain":
            normalized_mode = "broader"
        map_bbox = (
            coordinate_site_context_bbox(selected_coordinate)
            if selected_coordinate is not None and normalized_mode == "site"
            else self._sarah_bbox(normalized_mode, site)
        )
        window = self._resolve_window(
            date_from=date_from,
            date_to=date_to,
            latest=latest,
            default_lookback=default_lookback,
        )
        return _SarahQueryContext(
            site_id=site.id,
            site_label=site.label,
            site_latitude=site.latitude,
            site_longitude=site.longitude,
            map_mode=normalized_mode,
            map_bbox=map_bbox,
            scope=normalized_mode,
            window="latest" if window.latest else "custom",
            resolved_window=window,
            start=window.start,
            end=window.end,
            selected_timestamp=selected_timestamp.astimezone(UTC) if selected_timestamp else None,
            latest_mode=window.latest,
            variable=(variable.lower().strip() or "sis"),
            selected_coordinate=selected_coordinate,
        )

    def _normalized_choice(self, value: str, options: set[str], default: str) -> str:
        normalized = value.lower().replace("_", "-")
        for option in options:
            if normalized == option or normalized == option.replace("_", "-"):
                return option
        return default

    def _access_status(self, record: LiveProductRecord) -> PayloadAccessStatus:
        return live_catalog_service._payload_access_status(record)

    def _is_sarah_sis_record(self, record: LiveProductRecord) -> bool:
        identifier = record.identifier.lower()
        return "sisin" in identifier

    def _safe_product_name(self, product_id: str) -> str:
        return (
            product_id.replace(":", "_")
            .replace("/", "_")
            .replace("\\", "_")
            .replace(" ", "_")
            .replace(".", "_")
        )

    def _np_dt(self, value: Any) -> datetime:
        if isinstance(value, datetime):
            return value.astimezone(UTC)
        if isinstance(value, np.datetime64):
            seconds = value.astype("datetime64[s]").astype(int)
            return datetime.fromtimestamp(int(seconds), tz=UTC)
        text = str(value)
        return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)

    def _sarah_cache_root(self) -> Path:
        return SARAH_DATASET_CACHE.root

    def _sarah_cache_manager(self, cache_root: Path | None = None) -> ManagedArtifactCache:
        if cache_root is None or cache_root == SARAH_DATASET_CACHE.root:
            return SARAH_DATASET_CACHE
        return ManagedArtifactCache(
            root_getter=lambda: cache_root,
            min_free_bytes=self._sarah_min_free_bytes,
            min_valid_files=self._sarah_min_valid_cache_files,
            namespace="sarah",
            max_cached_files=self._sarah_max_cached_files,
        )

    def _cached_sarah_record_by_id(self, product_id: str) -> LiveProductRecord | None:
        timestamp = self._sarah_product_timestamp(product_id)
        if timestamp is None:
            return None
        cache_root = self._sarah_cache_root()
        for candidate in self._sarah_cached_dataset_candidates(cache_root, self._safe_product_name(product_id)):
            try:
                self._validate_sarah_dataset_path(candidate)
            except Exception as exc:
                logger.warning(
                    "sarah_cache_invalid product_id=%s path=%s error=%s",
                    product_id,
                    candidate.name,
                    exc,
                )
                self._delete_sarah_cache_paths(candidate, invalidate_product_id=product_id)
                continue
            return self._cached_sarah_record(product_id, timestamp, candidate)
        return None

    def _cached_sarah_records(self, start: datetime, end: datetime) -> list[LiveProductRecord]:
        cache_root = self._sarah_cache_root()
        window_start = (start - timedelta(days=1)).astimezone(UTC)
        window_end = (end + timedelta(days=1)).astimezone(UTC)
        resolved: dict[str, LiveProductRecord] = {}
        for path in sorted(
            [*cache_root.glob("*.nc"), *cache_root.glob("*.nc4")],
            key=lambda candidate: candidate.stat().st_mtime,
        ):
            product_id = path.stem
            timestamp = self._sarah_product_timestamp(product_id)
            if timestamp is None:
                continue
            try:
                self._validate_sarah_dataset_path(path)
            except Exception as exc:
                logger.warning(
                    "sarah_cache_invalid product_id=%s path=%s error=%s",
                    product_id,
                    path.name,
                    exc,
                )
                self._delete_sarah_cache_paths(path, invalidate_product_id=product_id)
                continue
            if timestamp < window_start or timestamp > window_end:
                continue
            resolved[product_id] = self._cached_sarah_record(product_id, timestamp, path)
        return list(resolved.values())

    def _cached_sarah_record(self, product_id: str, timestamp: datetime, path: Path) -> LiveProductRecord:
        path_stat = path.stat()
        return LiveProductRecord(
            product_id=product_id,
            family=DataFamily.SARAH3,
            source=SARAH_SOURCE,
            collection_title=SARAH_SOURCE.collection_id,
            collection_rights=(),
            bbox=EUROPE_CONTEXT_BBOX,
            identifier=product_id,
            raw_title=product_id,
            sensing_start=timestamp,
            sensing_time=timestamp,
            publication_time=datetime.fromtimestamp(path_stat.st_mtime, tz=UTC),
            product_type_code=SARAH_SOURCE.product_type,
            product_size_bytes=int(path_stat.st_size),
            download_url=None,
            metadata_url=None,
            entry_links=(),
            feature={"cached_dataset_path": str(path)},
        )

    def _sarah_product_timestamp(self, product_id: str) -> datetime | None:
        lower_identifier = product_id.lower()
        for marker in ("sisin", "sisdm"):
            prefix_index = lower_identifier.find(marker)
            if prefix_index < 0:
                continue
            timestamp_text = product_id[prefix_index + len(marker) : prefix_index + len(marker) + 14]
            if len(timestamp_text) != 14 or not timestamp_text.isdigit():
                return None
            return datetime.strptime(timestamp_text, "%Y%m%d%H%M%S").replace(tzinfo=UTC)
        return None

    def _sarah_cached_dataset_candidates(self, cache_root: Path, local_stub: str) -> list[Path]:
        candidates: list[Path] = []
        for pattern in (f"{local_stub}*.nc", f"{local_stub}*.nc4"):
            candidates.extend(cache_root.glob(pattern))
        return sorted(candidates, key=lambda path: path.stat().st_mtime, reverse=True)

    def _validate_sarah_dataset_path(self, path: Path) -> None:
        if not path.exists():
            raise RuntimeError(f"SARAH dataset {path.name} is missing.")
        with xr.open_dataset(path) as dataset:
            variable_name, lat_name, lon_name = self._sarah_layout(dataset)
            data_array = dataset[variable_name]
            lat_values = np.asarray(dataset[lat_name].values)
            lon_values = np.asarray(dataset[lon_name].values)
            if data_array.ndim < 2 or data_array.size <= 0 or any(size <= 0 for size in data_array.shape):
                raise RuntimeError(f"SARAH dataset {path.name} has no gridded SIS payload.")
            if lat_values.size <= 0 or lon_values.size <= 0:
                raise RuntimeError(f"SARAH dataset {path.name} is missing coordinate values.")

    def _disk_free_bytes(self, path: Path) -> int:
        target = path if path.exists() else path.parent
        return int(shutil.disk_usage(target).free)

    def _sarah_part_path(self, path: Path) -> Path:
        return SARAH_DATASET_CACHE.temp_part_path(path)

    def _delete_sarah_cache_paths(self, *paths: Path, invalidate_product_id: str | None = None) -> None:
        SARAH_DATASET_CACHE.delete_paths(*paths, product_id=invalidate_product_id)

    def _invalidate_sarah_runtime_caches(self, product_id: str | None = None) -> None:
        self._invalidate_runtime_caches("sarah", product_id=product_id)

    def _invalidate_runtime_caches(self, namespace: str, product_id: str | None = None) -> None:
        with self._lock:
            if namespace == "sarah":
                preview_prefix = f"sarah-map:{product_id}:" if product_id else "sarah-map:"
                self._binary_cache = {
                    key: value for key, value in self._binary_cache.items() if not key.startswith(preview_prefix)
                }
                self._sarah_site_series_cache.clear()
                self._sarah_window_series_cache.clear()
                return

            if namespace == "seviri":
                self._binary_cache = {
                    key: value
                    for key, value in self._binary_cache.items()
                    if not key.startswith("seviri:")
                    or (product_id is not None and not key.startswith(f"seviri:{product_id}:"))
                }
                return

            if namespace == "science-payload":
                self._binary_cache = {
                    key: value
                    for key, value in self._binary_cache.items()
                    if not (
                        key.startswith("cloud:")
                        or key.startswith("cth:v2:")
                    )
                    or (
                        product_id is not None
                        and not key.startswith(f"cloud:{product_id}:")
                        and not key.startswith(f"cth:v2:{product_id}:")
                    )
                }
                return

            if namespace == "workbench":
                self._binary_cache = {
                    key: value
                    for key, value in self._binary_cache.items()
                    if not key.startswith("workbench-generated-preview:")
                    or (product_id is not None and f":{product_id}:" not in key)
                }

    def _prune_sarah_cache(self, cache_root: Path) -> None:
        self._sarah_cache_manager(cache_root).prune(
            patterns=("*.nc", "*.nc4"),
            validator=self._validate_sarah_dataset_path,
        )

    def _ensure_sarah_download_headroom(self, cache_root: Path) -> None:
        self._sarah_cache_manager(cache_root).ensure_headroom(
            patterns=("*.nc", "*.nc4"),
            validator=self._validate_sarah_dataset_path,
            error_message="SARAH-only cache pruning could not restore enough free disk space.",
        )

    def _download_sarah_path_atomically(self, source_url: str, destination: Path) -> Path:
        return SARAH_DATASET_CACHE.write_atomic(
            destination,
            writer=lambda path: eumetsat_client.download_to_path(source_url, path),
        )

    def _ensure_downloaded_sarah_dataset(
        self,
        *,
        record: LiveProductRecord,
        source_url: str,
        dataset_path: Path,
        cache_root: Path,
    ) -> Path:
        return self._sarah_cache_manager(cache_root).ensure_valid_file(
            canonical_name=dataset_path.name,
            legacy_globs=(
                f"{self._safe_product_name(record.product_id)}*.nc",
                f"{self._safe_product_name(record.product_id)}*.nc4",
            ),
            patterns=("*.nc", "*.nc4"),
            validator=self._validate_sarah_dataset_path,
            writer=lambda path: eumetsat_client.download_to_path(source_url, path),
            product_id=record.product_id,
            error_message=f"SARAH dataset validation failed for {record.product_id}.",
        )

    def _ensure_sarah_dataset_from_archive(
        self,
        *,
        record: LiveProductRecord,
        source_url: str,
        archive_path: Path,
        cache_root: Path,
        local_stub: str,
    ) -> Path:
        for attempt in range(2):
            if attempt > 0 or not archive_path.exists():
                self._ensure_sarah_download_headroom(cache_root)
                self._download_sarah_path_atomically(source_url, archive_path)
            try:
                extracted_path = self._extract_validated_sarah_archive(
                    archive_path=archive_path,
                    cache_root=cache_root,
                    local_stub=local_stub,
                )
                self._delete_sarah_cache_paths(archive_path, invalidate_product_id=record.product_id)
                return extracted_path
            except Exception as exc:
                logger.warning(
                    "sarah_archive_retry_failed product_id=%s path=%s attempt=%s error=%s",
                    record.product_id,
                    archive_path.name,
                    attempt + 1,
                    exc,
                )
                self._delete_sarah_cache_paths(archive_path, invalidate_product_id=record.product_id)
                for extracted_candidate in self._sarah_cached_dataset_candidates(cache_root, local_stub):
                    self._delete_sarah_cache_paths(extracted_candidate, invalidate_product_id=record.product_id)
                if attempt == 1:
                    raise RuntimeError(f"SARAH archive extraction failed for {record.product_id}.") from exc
        raise RuntimeError(f"SARAH archive extraction failed for {record.product_id}.")

    def _extract_validated_sarah_archive(self, *, archive_path: Path, cache_root: Path, local_stub: str) -> Path:
        with zipfile.ZipFile(archive_path) as archive:
            member = next(
                (
                    info
                    for info in archive.infolist()
                    if not info.is_dir() and info.filename.lower().endswith((".nc", ".nc4"))
                ),
                None,
            )
            if member is None:
                raise RuntimeError("SARAH archive did not contain a NetCDF payload.")
            member_suffix = Path(member.filename).suffix.lower() or ".nc"
            extracted_path = cache_root / f"{local_stub}{member_suffix}"
            if extracted_path.exists():
                self._validate_sarah_dataset_path(extracted_path)
                return extracted_path

            self._ensure_sarah_download_headroom(cache_root)
            part_path = self._sarah_part_path(extracted_path)
            self._delete_sarah_cache_paths(part_path)
            try:
                with archive.open(member) as source_handle, part_path.open("wb") as destination_handle:
                    shutil.copyfileobj(source_handle, destination_handle, length=1024 * 1024)
                part_path.replace(extracted_path)
            except Exception:
                self._delete_sarah_cache_paths(part_path, extracted_path)
                raise

        try:
            self._validate_sarah_dataset_path(extracted_path)
        except Exception:
            self._delete_sarah_cache_paths(extracted_path)
            raise
        return extracted_path

    def _limited_sarah_map_response(
        self,
        *,
        query_context: _SarahQueryContext,
        record: LiveProductRecord,
        interpretation: SourceInterpretation,
        preview_timestamp: datetime,
        reason: str,
    ) -> SarahMapResponse:
        preview_url = self._sarah_map_preview_path(
            record.product_id,
            query_context.map_mode,
            query_context.site_id,
            preview_timestamp,
            selected_coordinate=query_context.selected_coordinate,
        )
        selected_timestamp = query_context.selected_timestamp or preview_timestamp
        is_exact_match = abs((preview_timestamp - selected_timestamp).total_seconds()) < 1 if selected_timestamp else True
        nearest_match_reason = None if is_exact_match else "Nearest available SARAH product metadata was used while the map dataset recovers."
        return SarahMapResponse(
            page_id="sarah",
            title="SARAH-3 SIS viewer",
            summary="Surface incoming shortwave radiation map with synchronized site extraction and scope-aware coverage.",
            site_presets=self._sarah_site_presets(query_context.selected_coordinate),
            selected_site=query_context.site_id,
            region_mode=query_context.map_mode,
            spatial_mode=query_context.map_mode,
            variable="sis",
            units="W m-2",
            available_timestamps=[],
            selected_time=selected_timestamp,
            selected_timestamp_utc=selected_timestamp,
            product_timestamp_utc=preview_timestamp,
            label_timestamp_utc=preview_timestamp,
            is_exact_match=is_exact_match,
            nearest_match_reason=nearest_match_reason,
            selected_product_id=record.product_id,
            product_id=record.product_id,
            preview_url=preview_url,
            map_frame_url=preview_url,
            availability=AvailabilityNote(
                state=AvailabilityState.LIMITED,
                title="SARAH map recovering",
                body="The SARAH product was found, but its SIS dataset needs cache recovery before a clean map can be rendered.",
            ),
            interpretation=interpretation,
            support_note="The live SARAH page currently focuses on SIS, which was the validated Source 4 target in the workflow analysis.",
            quiet_note=self._compose_notes(
                self._window_note(query_context.resolved_window, 12),
                None if is_exact_match else nearest_match_reason,
                "The preview route will retry with cache validation and fall back to a placeholder if recovery still cannot complete.",
                f"Latest recovery note: {reason}",
            ),
            stats=[
                ViewerStat(label="Site preset", value=query_context.site_label),
                ViewerStat(label="Map mode", value=query_context.map_mode.title()),
                ViewerStat(label="Site SIS", value="n/a"),
                ViewerStat(label="Map mean", value="n/a"),
                ViewerStat(label="Map max", value="n/a"),
                ViewerStat(label="Collection", value=SARAH_SOURCE.collection_id),
            ],
            legend=self._sarah_legend(),
            time_options=[],
            selected_coordinate=self._selected_coordinate_model(query_context.selected_coordinate),
            **self._sarah_map_viewer_metadata(
                query_context.map_mode,
                map_bbox=query_context.map_bbox,
                preview_bbox=self._normalized_preview_bbox(record.bbox),
                selected_coordinate=query_context.selected_coordinate,
            ),
        )

    def _placeholder_svg(self, *, title: str, subtitle: str, accent: str) -> str:
        return f"""
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720" role="img" aria-label="{title}">
  <defs>
    <linearGradient id="bg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#08111c" />
      <stop offset="55%" stop-color="#0d1f31" />
      <stop offset="100%" stop-color="#101f2c" />
    </linearGradient>
    <linearGradient id="accent" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="{accent}" stop-opacity="0.95" />
      <stop offset="100%" stop-color="#ffffff" stop-opacity="0.25" />
    </linearGradient>
  </defs>
  <rect width="1280" height="720" rx="32" fill="url(#bg)" />
  <rect x="42" y="42" width="1196" height="636" rx="30" fill="rgba(8,16,28,0.58)" stroke="rgba(255,255,255,0.10)" />
  <circle cx="1084" cy="164" r="146" fill="{accent}" opacity="0.16" />
  <rect x="84" y="102" width="250" height="8" rx="4" fill="url(#accent)" />
  <text x="84" y="176" fill="rgba(255,255,255,0.96)" font-family="system-ui" font-size="44" font-weight="700">{title}</text>
  <text x="84" y="238" fill="rgba(217,232,246,0.82)" font-family="system-ui" font-size="24">{subtitle}</text>
  <text x="84" y="606" fill="rgba(190,212,232,0.68)" font-family="system-ui" font-size="20">Helios Data Hub live fallback</text>
</svg>
"""

    def _cached_binary(self, key: str) -> tuple[bytes, str] | None:
        with self._lock:
            cached = self._binary_cache.get(key)
        if not cached:
            return None
        content, media_type, expires_at = cached
        if expires_at <= datetime.now(UTC):
            with self._lock:
                self._binary_cache.pop(key, None)
            return None
        return content, media_type

    def _store_binary(self, key: str, content: bytes, media_type: str) -> tuple[bytes, str]:
        with self._lock:
            self._binary_cache[key] = (content, media_type, datetime.now(UTC) + timedelta(minutes=10))
        return content, media_type

    def _cached_sarah_site_series(self, key: str) -> list[SarahTimeseriesPoint] | None:
        with self._lock:
            cached = self._sarah_site_series_cache.get(key)
        if not cached:
            return None
        points, expires_at = cached
        if expires_at <= datetime.now(UTC):
            with self._lock:
                self._sarah_site_series_cache.pop(key, None)
            return None
        return points

    def _sarah_window_series_cache_key(
        self,
        *,
        site_id: str,
        spatial_mode: str,
        start: datetime,
        end: datetime,
        variable: str,
    ) -> str:
        return f"{site_id}:{spatial_mode}:{variable}:{start.isoformat()}:{end.isoformat()}"

    def _cached_sarah_window_series(self, key: str) -> list[SarahTimeseriesPoint] | None:
        with self._lock:
            cached = self._sarah_window_series_cache.get(key)
        if cached is None:
            return None
        points, expires_at = cached
        if expires_at <= datetime.now(UTC):
            with self._lock:
                self._sarah_window_series_cache.pop(key, None)
            return None
        return points

    def _store_sarah_window_series(self, key: str, points: list[SarahTimeseriesPoint]) -> list[SarahTimeseriesPoint]:
        with self._lock:
            self._sarah_window_series_cache[key] = (points, datetime.now(UTC) + timedelta(minutes=20))
        return points

    def _store_sarah_site_series(self, key: str, points: list[SarahTimeseriesPoint]) -> list[SarahTimeseriesPoint]:
        with self._lock:
            self._sarah_site_series_cache[key] = (points, datetime.now(UTC) + timedelta(minutes=20))
        return points

    def _seviri_frame_path(self, product_id: str, view_type: str, scope: str) -> str:
        params = urlencode({"view_type": view_type, "scope": scope})
        return f"/api/v1/seviri/frame/{quote(product_id, safe='')}?{params}"

    def _cloud_frame_path(self, product_id: str, product_mode: str, scope: str) -> str:
        params = urlencode({"product_mode": product_mode, "scope": scope})
        return f"/api/v1/cloud-mask-type/frame/{quote(product_id, safe='')}?{params}"

    def _cth_frame_path(self, product_id: str, scope: str) -> str:
        params = urlencode({"scope": scope})
        return f"/api/v1/cth/frame/{quote(product_id, safe='')}?{params}"

    def _sarah_map_preview_path(
        self,
        product_id: str,
        spatial_mode: str,
        site_id: str,
        timestamp: datetime,
        *,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> str:
        params_dict: dict[str, str | float] = {
            "spatial_mode": spatial_mode,
            "site": site_id,
            "timestamp": timestamp.isoformat(),
        }
        if selected_coordinate is not None:
            params_dict["latitude"] = selected_coordinate.latitude
            params_dict["longitude"] = selected_coordinate.longitude
        params = urlencode(params_dict)
        return f"/api/v1/sarah/map/preview/{quote(product_id, safe='')}?{params}"

    def _workbench_inferred_preview_path(
        self,
        *,
        compare_mode: str,
        anchor_product_id: str,
        anchor_timestamp: datetime,
        scope: str,
        raw_view_type: str,
        site_id: str | None = None,
        selected_coordinate: GermanyCoordinate | None = None,
    ) -> str:
        params_dict: dict[str, str | float] = {
            "compare_mode": compare_mode,
            "anchor_product_id": anchor_product_id,
            "anchor_timestamp": anchor_timestamp.isoformat(),
            "scope": scope,
            "raw_view_type": raw_view_type,
            "site_id": site_id or "",
        }
        if selected_coordinate is not None:
            params_dict["latitude"] = selected_coordinate.latitude
            params_dict["longitude"] = selected_coordinate.longitude
        params = urlencode(params_dict)
        return f"/api/v1/products/workbench/inferred-preview?{params}"

    def _workbench_generated_preview_cache_key(
        self,
        *,
        compare_mode: str,
        anchor_product_id: str,
        anchor_timestamp: datetime,
        scope: str,
        raw_view_type: str,
        site_id: str | None = None,
    ) -> str:
        return ":".join(
            [
                "workbench-generated-preview",
                compare_mode,
                anchor_product_id,
                anchor_timestamp.astimezone(UTC).isoformat(),
                scope,
                raw_view_type,
                site_id or "",
            ]
        )


source_page_service = SourcePageService()
register_cache_invalidator(source_page_service._invalidate_runtime_caches)
