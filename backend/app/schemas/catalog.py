from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel


class DataFamily(str, Enum):
    SEVIRI = "seviri"
    CLOUD_MASK = "cloud_mask"
    CLOUD_TOP = "cloud_top"
    SARAH3 = "sarah3"
    AMV = "amv"
    RGB = "rgb_quicklooks"
    LI = "li"
    IRS = "irs"
    LEO = "leo_swaths"
    DCS = "dcs"
    MICROPHYSICS = "microphysics"


class KeepStatus(str, Enum):
    CORE = "core"
    OPTIONAL = "optional"
    FUTURE = "future"
    EXCLUDED = "excluded"


class PayloadAccessStatus(str, Enum):
    DOWNLOADABLE = "downloadable"
    METADATA_ONLY = "metadata_only"
    RESTRICTED = "restricted"


class ModelRole(str, Enum):
    RAW_INPUT = "raw_input"
    AUXILIARY_TARGET = "auxiliary_target"
    PHYSICAL_CONTEXT = "physical_context"
    RADIATION_SIGNAL = "radiation_signal"
    OPTIONAL_MOTION = "optional_motion"
    QA_ONLY = "qa_only"


class FileEntry(BaseModel):
    id: str
    label: str
    file_name: str
    format: str
    size_label: str
    size_bytes: int
    access_status: PayloadAccessStatus
    type: str
    download_url: str | None = None
    metadata_url: str | None = None
    note: str | None = None


class InterpretationNote(BaseModel):
    title: str
    body: str


class FrameMetric(BaseModel):
    cloud_coverage_percent: float | None = None
    mean_cloud_top_km: float | None = None
    radiation_wm2: float | None = None
    scene_note: str


class TimelineFrame(BaseModel):
    index: int
    timestamp: datetime
    preview_url: str
    metrics: FrameMetric


class ProductSummary(BaseModel):
    id: str
    title: str
    data_family: DataFamily
    product_type: str
    source_collection: str
    sensing_time: datetime
    publication_time: datetime
    bbox: tuple[float, float, float, float]
    germany_supported: bool
    germany_coverage_note: str
    file_format: str
    payload_access_status: PayloadAccessStatus
    preview_url: str
    download_job_endpoint: str
    interpretation_summary: str
    model_role: ModelRole
    keep_status: KeepStatus
    resolution: str
    time_coverage: str
    spatial_coverage: str
    licensing_note: str
    why_selected: str
    why_not_others: str


class ProductDetail(ProductSummary):
    entries: list[FileEntry]
    what_it_is: str
    why_it_matters: str
    limitations: str
    workbench_sequence_id: str
    tags: list[str]
    overview_notes: list[InterpretationNote]
    metadata: dict[str, str]
    provenance: list[str]
    timeline_frames: list[TimelineFrame]


class FamilyOverview(BaseModel):
    id: str
    data_family: DataFamily
    title: str
    plain_label: str
    status: KeepStatus
    role: str
    what_it_is: str
    why_selected: str
    role_in_model: str
    typical_form: str
    model_role: ModelRole
    interpretation_notes: list[InterpretationNote]
    germany_note: str
    preview_product_id: str
    accent: str


class DecisionMatrixRow(BaseModel):
    family: DataFamily
    label: str
    status: KeepStatus
    what_it_gives: str
    role_in_skyfusion: str
    v1_decision: str
    reasoning: str


class SearchInsight(BaseModel):
    result_count: int
    latest_timestamp: datetime | None
    germany_ready_count: int
    restricted_count: int
    coverage_note: str


class SearchResponse(BaseModel):
    query: str | None = None
    filters_applied: dict[str, str | list[str] | None]
    insight: SearchInsight
    results: list[ProductSummary]


class WorkbenchFrameFamily(BaseModel):
    product_id: str
    preview_url: str
    access_status: PayloadAccessStatus
    summary: str
    alignment_note: str | None = None


class WorkbenchFrame(BaseModel):
    index: int
    timestamp: datetime
    label: str
    metrics: FrameMetric
    families: dict[DataFamily, WorkbenchFrameFamily]


class WorkbenchBundle(BaseModel):
    sequence_id: str
    title: str
    focus_region: str
    germany_bbox: tuple[float, float, float, float]
    helper_text: list[InterpretationNote]
    frames: list[WorkbenchFrame]
    family_spotlights: list[FamilyOverview]


class HealthResponse(BaseModel):
    app_name: str
    mode: str
    server_time: datetime
    proxy_configured: bool
    preview_generation: str
    search_status: str
    environment_loaded: bool = True
    live_mode_configured: bool = False
    token_status: str = "not_checked"
    upstream_reachable: bool = False
    preview_ready: bool = False
    storage_ready: bool = False
