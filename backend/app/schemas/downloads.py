from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, model_validator

from app.core.spatial import validate_germany_coordinate
from app.schemas.catalog import PayloadAccessStatus
from app.schemas.geo import SelectedCoordinate


class DownloadMode(str, Enum):
    METADATA = "metadata"
    PAYLOAD = "payload"


class DownloadDestination(str, Enum):
    LOCAL = "local"
    MINIO = "minio"


class DownloadState(str, Enum):
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    STORED = "stored"
    FAILED = "failed"
    BLOCKED = "blocked"


class DownloadKind(str, Enum):
    PAYLOAD = "payload"
    METADATA = "metadata"
    PACKAGE = "package"


class PackageStrategy(str, Enum):
    SINGLE = "single"
    ZIP = "zip"
    MANIFEST_BUNDLE = "manifest_bundle"


class IncludedProduct(BaseModel):
    product_id: str
    title: str
    family: str
    source_collection: str | None = None
    sensing_time: datetime | None = None
    payload_access_status: PayloadAccessStatus
    subtype: str | None = None
    licensing_note: str | None = None


class DownloadOutput(BaseModel):
    id: str
    filename: str
    content_type: str
    size_bytes: int
    download_kind: DownloadKind
    licence_state: PayloadAccessStatus
    is_browser_download_ready: bool
    download_url: str | None = None


class DownloadRequest(BaseModel):
    product_id: str | None = None
    family: str | None = None
    subtypes: list[str] = Field(default_factory=list)
    scope: str | None = None
    site_id: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None
    latest_only: bool = False
    include_metadata: bool = True
    include_payload_if_permitted: bool = True
    package_strategy: PackageStrategy = PackageStrategy.SINGLE
    mode: DownloadMode | None = None
    destination: DownloadDestination = DownloadDestination.LOCAL

    @model_validator(mode="after")
    def apply_legacy_mode(self) -> "DownloadRequest":
        if self.mode == DownloadMode.METADATA:
            self.include_metadata = True
            self.include_payload_if_permitted = False
        elif self.mode == DownloadMode.PAYLOAD:
            self.include_payload_if_permitted = True

        if not self.product_id and not self.family:
            raise ValueError("Download requests require either a product_id or a family.")
        validate_germany_coordinate(self.latitude, self.longitude)
        return self


class DownloadJob(BaseModel):
    id: str
    product_id: str | None = None
    product_title: str
    family: str
    subtypes: list[str] = Field(default_factory=list)
    mode: DownloadMode | None = None
    destination: DownloadDestination
    state: DownloadState
    progress_percent: int
    created_at: datetime
    updated_at: datetime
    payload_access_status: PayloadAccessStatus
    licence_state: PayloadAccessStatus
    status_message: str
    provenance: list[str] = Field(default_factory=list)
    download_url: str | None = None
    filename: str | None = None
    content_type: str | None = None
    size_bytes: int | None = None
    download_kind: DownloadKind | None = None
    is_browser_download_ready: bool = False
    outputs: list[DownloadOutput] = Field(default_factory=list)
    included_products: list[IncludedProduct] = Field(default_factory=list)
    package_manifest: dict[str, Any] | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None
    scope: str | None = None
    site_id: str | None = None
    selected_coordinate: SelectedCoordinate | None = None
    destination_path: str | None = None
    local_artifact_path: str | None = None


class DownloadJobList(BaseModel):
    jobs: list[DownloadJob]
