from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel

from app.schemas.catalog import FrameMetric, PayloadAccessStatus
from app.schemas.geo import SelectedCoordinate


class AvailabilityState(str, Enum):
    READY = "ready"
    LIMITED = "limited"
    UNAVAILABLE = "unavailable"


class AvailabilityNote(BaseModel):
    state: AvailabilityState
    title: str
    body: str


class ViewerLegendItem(BaseModel):
    label: str
    color: str
    description: str | None = None


class ViewerStat(BaseModel):
    label: str
    value: str
    help: str | None = None


class SourceInterpretation(BaseModel):
    title: str
    body: str
    why_it_matters: str
    skyfusion_story: str
    limitations: str
    insights: list[str]


class SequenceFrame(BaseModel):
    index: int
    product_id: str
    timestamp: datetime
    label: str
    frame_timestamp_utc: datetime | None = None
    selected_timestamp_utc: datetime | None = None
    product_timestamp_utc: datetime | None = None
    label_timestamp_utc: datetime | None = None
    is_exact_match: bool = True
    nearest_match_reason: str | None = None
    source_collection_id: str | None = None
    render_pipeline_id: str | None = None
    view_type: str | None = None
    scope: str | None = None
    field_name: str | None = None
    units: str | None = None
    render_type: str | None = None
    color_scale_name: str | None = None
    preview_url: str
    access_status: PayloadAccessStatus
    detail_href: str | None = None
    note: str | None = None
    metrics: FrameMetric
    preview_bbox: tuple[float, float, float, float] | None = None
    default_view_bbox: tuple[float, float, float, float] | None = None
    max_view_bbox: tuple[float, float, float, float] | None = None
    zoom_enabled: bool | None = None
    selected_coordinate: SelectedCoordinate | None = None


class SourceSequenceResponse(BaseModel):
    page_id: str
    title: str
    summary: str
    source_name: str
    source_mode: str
    mode_requested: str | None = None
    mode_resolved: str | None = None
    scope: str
    cadence_label: str
    coverage_label: str
    default_frame_index: int
    timestamps: list[datetime] = []
    selected_timestamp_utc: datetime | None = None
    product_timestamp_utc: datetime | None = None
    label_timestamp_utc: datetime | None = None
    is_exact_match: bool = True
    nearest_match_reason: str | None = None
    availability: AvailabilityNote
    availability_state: AvailabilityState | None = None
    availability_reason: str | None = None
    interpretation: SourceInterpretation
    support_note: str | None = None
    quiet_note: str | None = None
    stats: list[ViewerStat]
    legend: list[ViewerLegendItem]
    frames: list[SequenceFrame]
    preview_bbox: tuple[float, float, float, float] | None = None
    default_view_bbox: tuple[float, float, float, float] | None = None
    max_view_bbox: tuple[float, float, float, float] | None = None
    zoom_enabled: bool | None = None
    selected_coordinate: SelectedCoordinate | None = None


class SitePreset(BaseModel):
    id: str
    label: str
    latitude: float
    longitude: float
    summary: str


class SarahTimeOption(BaseModel):
    label: str
    timestamp: datetime


class SarahMapResponse(BaseModel):
    page_id: str
    title: str
    summary: str
    site_presets: list[SitePreset]
    selected_site: str
    region_mode: str
    spatial_mode: str
    variable: str = "sis"
    units: str = "W m-2"
    available_timestamps: list[datetime] = []
    selected_time: datetime | None = None
    selected_timestamp_utc: datetime | None = None
    product_timestamp_utc: datetime | None = None
    label_timestamp_utc: datetime | None = None
    is_exact_match: bool = True
    nearest_match_reason: str | None = None
    selected_product_id: str | None = None
    product_id: str | None = None
    preview_url: str | None = None
    map_frame_url: str | None = None
    availability: AvailabilityNote
    interpretation: SourceInterpretation
    support_note: str | None = None
    quiet_note: str | None = None
    stats: list[ViewerStat]
    legend: list[ViewerLegendItem]
    time_options: list[SarahTimeOption]
    preview_bbox: tuple[float, float, float, float] | None = None
    default_view_bbox: tuple[float, float, float, float] | None = None
    max_view_bbox: tuple[float, float, float, float] | None = None
    zoom_enabled: bool | None = None
    selected_coordinate: SelectedCoordinate | None = None


class SarahTimeseriesPoint(BaseModel):
    timestamp: datetime
    value: float
    nearest_map_timestamp_utc: datetime | None = None
    is_exact_match: bool = True


class SarahTimeseriesResponse(BaseModel):
    page_id: str
    title: str
    summary: str
    units: str
    selected_site: str
    site_id: str | None = None
    site_presets: list[SitePreset]
    start_time: datetime
    end_time: datetime
    variable: str = "sis"
    timestamps: list[datetime] = []
    nearest_map_timestamps: list[datetime] = []
    selected_timestamp_utc: datetime | None = None
    product_timestamp_utc: datetime | None = None
    label_timestamp_utc: datetime | None = None
    is_exact_match: bool = True
    nearest_match_reason: str | None = None
    availability: AvailabilityNote
    interpretation: SourceInterpretation
    support_note: str | None = None
    stats: list[ViewerStat]
    points: list[SarahTimeseriesPoint]
    series: list[SarahTimeseriesPoint] = []
    values: list[float] = []
    series_values: list[float] = []
    series_start_utc: datetime | None = None
    series_end_utc: datetime | None = None
    available_timestamps: list[datetime] = []
    nearest_map_timestamp_utc: datetime | None = None
    selected_series_timestamp_utc: datetime | None = None
    match_type: str | None = None
    match_offset_minutes: int | None = None
    selected_coordinate: SelectedCoordinate | None = None


class WorkbenchInterpretationCard(BaseModel):
    eyebrow: str
    title: str
    body: str
    tone: str | None = None


class WorkbenchCompareResponse(BaseModel):
    anchor_source: str
    anchor_timestamp_utc: datetime
    anchor_scope: str
    anchor_region: str | None = None
    anchor_view_type: str
    compared_source: str
    compared_timestamp_utc: datetime | None = None
    official_timestamp_utc: datetime | None = None
    predicted_timestamp_utc: datetime | None = None
    resolution_mode: str = "exact"
    provenance_mode: str = "real_source"
    match_type: str
    match_offset_minutes: int | None = None
    source_lag_minutes: int | None = None
    benchmark_lag_minutes: int | None = None
    generation_method: str | None = None
    generation_backend: str | None = None
    generation_latency_ms: int | None = None
    official_status: str | None = None
    model_confidence: float | None = None
    model_version: str | None = None
    anchor_frame_url: str | None = None
    compared_frame_url: str | None = None
    official_frame_url: str | None = None
    predicted_frame_url: str | None = None
    anchor_frame: SequenceFrame
    compared_frame: SequenceFrame | None = None
    official_frame: SequenceFrame | None = None
    predicted_frame: SequenceFrame | None = None
    compare_summary: str
    interpretation_cards: list[WorkbenchInterpretationCard]
    provenance_note: str | None = None
    official_provenance_note: str | None = None
    predicted_provenance_note: str | None = None
    availability: AvailabilityNote
    legend: list[ViewerLegendItem] = []
    predicted_legend: list[ViewerLegendItem] = []
    stats: list[ViewerStat] = []
    site_presets: list[SitePreset] = []
    site_series: list[SarahTimeseriesPoint] = []
    official_site_series: list[SarahTimeseriesPoint] = []
    predicted_site_series: list[SarahTimeseriesPoint] = []
    selected_series_timestamp_utc: datetime | None = None
    nearest_series_timestamp_utc: datetime | None = None
    official_selected_series_timestamp_utc: datetime | None = None
    official_nearest_series_timestamp_utc: datetime | None = None
    predicted_selected_series_timestamp_utc: datetime | None = None
    predicted_nearest_series_timestamp_utc: datetime | None = None
    units: str | None = None
    selected_coordinate: SelectedCoordinate | None = None
