from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Lock
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

from app.core.config import settings
from app.data.helios_catalog import COLLECTIONS
from app.data.helios_workbench import WORKBENCH
from app.data.live_family_registry import LIVE_FAMILY_REGISTRY, PRIMARY_FAMILIES, LiveCollectionSource
from app.schemas.catalog import (
    DataFamily,
    FamilyOverview,
    FileEntry,
    FrameMetric,
    InterpretationNote,
    KeepStatus,
    PayloadAccessStatus,
    ProductDetail,
    ProductSummary,
    SearchInsight,
    SearchResponse,
    TimelineFrame,
    WorkbenchBundle,
    WorkbenchFrame,
    WorkbenchFrameFamily,
)
from app.schemas.downloads import DownloadMode
from app.services.eumetsat_client import eumetsat_client


@dataclass(frozen=True)
class DownloadDescriptor:
    file_name: str
    access_status: PayloadAccessStatus
    source_url: str | None = None
    metadata_payload: dict[str, Any] | None = None
    note: str | None = None


@dataclass(frozen=True)
class LiveProductRecord:
    product_id: str
    family: DataFamily
    source: LiveCollectionSource
    collection_title: str
    collection_rights: tuple[str, ...]
    bbox: tuple[float, float, float, float]
    identifier: str
    raw_title: str
    sensing_start: datetime
    sensing_time: datetime
    publication_time: datetime
    product_type_code: str
    product_size_bytes: int
    download_url: str | None
    metadata_url: str | None
    entry_links: tuple[dict[str, Any], ...]
    feature: dict[str, Any]


@dataclass
class _PreviewAsset:
    content: bytes
    media_type: str
    expires_at: datetime


class LiveCatalogService:
    def __init__(self) -> None:
        self._collection_cache: dict[str, dict[str, Any]] = {}
        self._record_cache: dict[str, LiveProductRecord] = {}
        self._preview_cache: dict[str, _PreviewAsset] = {}
        self._representative_cache: dict[DataFamily, tuple[datetime, str]] = {}
        self._workbench_cache: tuple[datetime, WorkbenchBundle] | None = None
        self._lock = Lock()

    def list_collections(self) -> list[FamilyOverview]:
        overviews: list[FamilyOverview] = []
        for overview in COLLECTIONS:
            representative = self._get_representative_product_id(overview.data_family)
            overviews.append(overview.model_copy(update={"preview_product_id": representative}))
        return overviews

    def search(
        self,
        query: str | None,
        families: list[str] | None,
        availability: str | None,
        keep_status: str | None,
        roi: str | None,
    ) -> SearchResponse:
        requested_families = self._selected_families(families, keep_status)
        search_start = datetime.now(UTC) - timedelta(days=settings.live_default_search_days)
        search_end = datetime.now(UTC)
        results: list[ProductSummary] = []

        for family in requested_families:
            definition = LIVE_FAMILY_REGISTRY[family]
            per_source_count = max(1, settings.live_max_products_per_family)
            if family == DataFamily.SARAH3:
                per_source_count = max(per_source_count, 80)
            for source in definition.search_sources:
                records = self._search_records(
                    source,
                    dtstart=search_start,
                    dtend=search_end,
                    count=per_source_count,
                )
                if family == DataFamily.SARAH3:
                    records = [record for record in records if self._is_sarah_radiation_record(record)]
                results.extend(self._normalize_summary(record) for record in records)

        result_list = self._dedupe_products(results)

        if query:
            normalized_query = query.lower()
            result_list = [
                product
                for product in result_list
                if normalized_query in product.title.lower()
                or normalized_query in product.interpretation_summary.lower()
                or normalized_query in product.source_collection.lower()
                or normalized_query in product.product_type.lower()
            ]

        if availability:
            result_list = [product for product in result_list if product.payload_access_status.value == availability]

        if keep_status:
            result_list = [product for product in result_list if product.keep_status.value == keep_status]

        if roi and roi.lower() == "germany":
            result_list = [product for product in result_list if product.germany_supported]

        result_list.sort(key=lambda product: product.sensing_time, reverse=True)
        latest_timestamp = result_list[0].sensing_time if result_list else None

        return SearchResponse(
            query=query,
            filters_applied={
                "families": families,
                "availability": availability,
                "keep_status": keep_status,
                "roi": roi,
            },
            insight=SearchInsight(
                result_count=len(result_list),
                latest_timestamp=latest_timestamp,
                germany_ready_count=sum(1 for product in result_list if product.germany_supported),
                restricted_count=sum(
                    1 for product in result_list if product.payload_access_status != PayloadAccessStatus.DOWNLOADABLE
                ),
                coverage_note=(
                    "Live EUMETSAT and CM SAF products are normalized into the four-family Helios contract, "
                    "with Germany kept explicit as a valid ROI within Meteosat and SARAH coverage."
                ),
            ),
            results=result_list,
        )

    def get_product(self, product_id: str) -> ProductDetail:
        record = self._resolve_product(product_id)
        definition = LIVE_FAMILY_REGISTRY[record.family]
        payload_access_status = self._payload_access_status(record)
        timeline_frames = self._build_product_timeline(record)
        entries = self._build_entries(record, payload_access_status)
        product_type = self._friendly_product_type(record)
        licensing_note = self._licensing_note(payload_access_status, record.collection_rights)
        collection_note = self._collection_note(record)
        preview_generation = "EUMETView WMS" if record.source.wms_layer else "server-side metadata preview"

        return ProductDetail(
            **self._normalize_summary(record, payload_access_status=payload_access_status).model_dump(mode="python"),
            entries=entries,
            what_it_is=definition.what_it_is,
            why_it_matters=definition.why_it_matters,
            limitations=definition.limitations,
            workbench_sequence_id="live-germany-sequence",
            tags=[
                "live data",
                f"{definition.keep_status.value} now",
                definition.model_role.value.replace("_", " "),
                "germany ready",
            ],
            overview_notes=[
                InterpretationNote(
                    title="What am I looking at?",
                    body=self._overview_note(record.family),
                ),
                InterpretationNote(
                    title="Why this matters for forecasting",
                    body=definition.why_it_matters,
                ),
                InterpretationNote(
                    title="How this can be used in training",
                    body=self._training_note(record.family),
                ),
            ],
            metadata={
                "product_identifier": record.identifier,
                "collection": record.source.collection_id,
                "collection_title": record.collection_title,
                "product_type": product_type,
                "sensing_window": self._time_window_label(record.sensing_start, record.sensing_time),
                "publication_time": record.publication_time.isoformat(),
                "payload_status": payload_access_status.value,
                "payload_size": self._format_size(record.product_size_bytes),
                "file_format": self._file_format(record),
                "platform": self._platform_label(record.feature),
                "instrument": self._instrument_label(record.feature),
                "rights": ", ".join(record.collection_rights) if record.collection_rights else "Not stated in collection detail",
                "coverage_note": collection_note,
                "preview_mode": preview_generation,
            },
            provenance=[
                "Retrieved directly from the EUMETSAT Data Store in live mode.",
                f"Collection source: {record.source.collection_id} ({record.collection_title}).",
                "Metadata normalized into the Helios four-family contract for the current dashboard UI.",
                (
                    "Quicklook preview is proxied through EUMETView WMS for faster scientific inspection."
                    if record.source.wms_layer
                    else "Preview falls back to a server-rendered metadata card because no suitable live WMS layer is configured."
                ),
                licensing_note,
            ],
            timeline_frames=timeline_frames,
        )

    def get_download_descriptor(self, product_id: str, mode: DownloadMode) -> DownloadDescriptor:
        record = self._resolve_product(product_id)
        access_status = self._payload_access_status(record)

        if mode == DownloadMode.METADATA:
            detail = self.get_product(product_id)
            return DownloadDescriptor(
                file_name=f"{record.product_id}.json",
                access_status=PayloadAccessStatus.DOWNLOADABLE,
                metadata_payload=detail.model_dump(mode="json"),
                note="Metadata export generated from the normalized live product detail.",
            )

        return DownloadDescriptor(
            file_name=f"{record.product_id}.zip",
            access_status=access_status,
            source_url=record.download_url,
            note=self._licensing_note(access_status, record.collection_rights),
        )

    def get_preview(self, product_id: str, family: DataFamily | None = None, frame: int = 0) -> tuple[bytes, str]:
        record = self._resolve_product(product_id)
        cache_key = f"{product_id}:{family.value if family else record.family.value}:{frame}"
        now = datetime.now(UTC)

        with self._lock:
            cached = self._preview_cache.get(cache_key)
            if cached and cached.expires_at > now:
                return cached.content, cached.media_type

        time_value = record.sensing_time
        if frame and frame > 0:
            timeline_frames = self._build_product_timeline(record)
            if frame < len(timeline_frames):
                time_value = timeline_frames[frame].timestamp

        layer = record.source.wms_layer
        if layer:
            try:
                image = eumetsat_client.fetch_wms_preview(
                    layer=layer,
                    time_value=self._wms_time(time_value),
                    bbox=settings.germany_bbox,
                )
                asset = _PreviewAsset(
                    content=image,
                    media_type="image/png",
                    expires_at=now + timedelta(minutes=10),
                )
                with self._lock:
                    self._preview_cache[cache_key] = asset
                return asset.content, asset.media_type
            except httpx.HTTPError:
                pass

        quicklook = self._download_quicklook_preview(record)
        if quicklook is not None:
            content, media_type = quicklook
            asset = _PreviewAsset(
                content=content,
                media_type=media_type,
                expires_at=now + timedelta(minutes=10),
            )
            with self._lock:
                self._preview_cache[cache_key] = asset
            return asset.content, asset.media_type

        svg = self._fallback_preview_svg(record, family or record.family, time_value).encode("utf-8")
        asset = _PreviewAsset(
            content=svg,
            media_type="image/svg+xml",
            expires_at=now + timedelta(minutes=10),
        )
        with self._lock:
            self._preview_cache[cache_key] = asset
        return asset.content, asset.media_type

    def _download_quicklook_preview(self, record: LiveProductRecord) -> tuple[bytes, str] | None:
        for link in record.entry_links:
            title = self._entry_file_name(link).lower()
            href = str(link.get("href") or "")
            media_type = str(link.get("mediaType") or "")
            if not href or not title.endswith((".png", ".jpg", ".jpeg")):
                continue
            if "quicklook" not in title and "qck-image" not in title:
                continue
            cache_root = settings.artifact_root / "preview-entry-cache"
            cache_root.mkdir(parents=True, exist_ok=True)
            entry_path = Path(title)
            safe_product = record.product_id.replace(":", "_").replace("/", "_").replace("\\", "_").replace(",", "_")[:72]
            safe_entry = entry_path.stem.replace(":", "_").replace("/", "_").replace("\\", "_").replace(",", "_")[:72]
            destination = cache_root / f"{safe_product}-{safe_entry}{entry_path.suffix.lower()}"
            if not destination.exists():
                eumetsat_client.download_to_path(href, destination)
            return destination.read_bytes(), media_type or ("image/jpeg" if title.endswith((".jpg", ".jpeg")) else "image/png")
        return None

    def get_workbench(self) -> WorkbenchBundle:
        now = datetime.now(UTC)
        with self._lock:
            if self._workbench_cache and self._workbench_cache[0] > now:
                return self._workbench_cache[1]

        sequence = self._build_workbench()
        with self._lock:
            self._workbench_cache = (now + timedelta(minutes=3), sequence)
        return sequence

    def _build_workbench(self) -> WorkbenchBundle:
        search_end = datetime.now(UTC)
        seviri_source = LIVE_FAMILY_REGISTRY[DataFamily.SEVIRI].search_sources[0]
        seviri_records = self._search_records(
            seviri_source,
            dtstart=search_end - timedelta(hours=6),
            dtend=search_end,
            count=max(settings.live_workbench_frames, 4),
        )
        if not seviri_records:
            raise KeyError("No live SEVIRI frames available for workbench.")

        seviri_records = sorted(seviri_records, key=lambda item: item.sensing_time)
        timeline_sources = {
            DataFamily.CLOUD_MASK: self._timeline_records(DataFamily.CLOUD_MASK, reference_time=search_end),
            DataFamily.CLOUD_TOP: self._timeline_records(DataFamily.CLOUD_TOP, reference_time=search_end),
            DataFamily.SARAH3: self._timeline_records(DataFamily.SARAH3, reference_time=search_end),
        }

        frames: list[WorkbenchFrame] = []
        for index, record in enumerate(seviri_records[-settings.live_workbench_frames :]):
            cloud_mask = self._nearest_record(timeline_sources[DataFamily.CLOUD_MASK], record.sensing_time)
            cloud_top = self._nearest_record(timeline_sources[DataFamily.CLOUD_TOP], record.sensing_time)
            sarah = self._nearest_record(timeline_sources[DataFamily.SARAH3], record.sensing_time)

            notes = ["Live SEVIRI imagery anchors this Germany-centered frame."]
            if cloud_mask:
                notes.append(self._alignment_note("Cloud Mask", cloud_mask.sensing_time, record.sensing_time))
            if cloud_top:
                notes.append(self._alignment_note("Cloud Top", cloud_top.sensing_time, record.sensing_time))
            if sarah:
                notes.append(self._alignment_note("SARAH-3", sarah.sensing_time, record.sensing_time, daily_family=True))

            frames.append(
                WorkbenchFrame(
                    index=index,
                    timestamp=record.sensing_time,
                    label=record.sensing_time.strftime("%H:%M UTC"),
                    metrics=FrameMetric(
                        cloud_coverage_percent=None,
                        mean_cloud_top_km=None,
                        radiation_wm2=None,
                        scene_note=" ".join(notes),
                    ),
                    families={
                        DataFamily.SEVIRI: self._workbench_family(record, "Raw cloud evolution for the active frame."),
                        DataFamily.CLOUD_MASK: self._workbench_family(
                            cloud_mask,
                            "Scene-structure layer aligned to the nearest available MSG cloud-mask frame.",
                            reference_time=record.sensing_time,
                        ),
                        DataFamily.CLOUD_TOP: self._workbench_family(
                            cloud_top,
                            "Cloud-top context aligned to the nearest available cloud-analysis frame.",
                            reference_time=record.sensing_time,
                        ),
                        DataFamily.SARAH3: self._workbench_family(
                            sarah,
                            "Nearest SARAH-3 radiation context. This family is lower cadence than the imagery timeline.",
                            reference_time=record.sensing_time,
                            daily_family=True,
                        ),
                    },
                )
            )

        return WorkbenchBundle(
            sequence_id="live-germany-sequence",
            title="Germany live multi-family workbench",
            focus_region="Germany preset ROI",
            germany_bbox=settings.germany_bbox,
            helper_text=WORKBENCH.helper_text,
            frames=frames,
            family_spotlights=self.list_collections(),
        )

    def _workbench_family(
        self,
        record: LiveProductRecord | None,
        summary: str,
        *,
        reference_time: datetime | None = None,
        daily_family: bool = False,
    ) -> WorkbenchFrameFamily:
        if not record:
            return WorkbenchFrameFamily(
                product_id="unavailable",
                preview_url="",
                access_status=PayloadAccessStatus.METADATA_ONLY,
                summary="No aligned live product was returned for this family in the current time window.",
                alignment_note="Alignment unavailable for the current live query window.",
            )

        alignment_note = None
        if reference_time:
            alignment_note = self._alignment_note(
                record.family.value.replace("_", " ").title(),
                record.sensing_time,
                reference_time,
                daily_family=daily_family,
            )

        return WorkbenchFrameFamily(
            product_id=record.product_id,
            preview_url=self._preview_path(record.product_id, record.family),
            access_status=self._payload_access_status(record),
            summary=summary,
            alignment_note=alignment_note,
        )

    def _timeline_records(self, family: DataFamily, *, reference_time: datetime) -> list[LiveProductRecord]:
        definition = LIVE_FAMILY_REGISTRY[family]
        source = next((item for item in definition.search_sources if item.preferred_for_timeline), definition.search_sources[0])
        if family == DataFamily.SARAH3:
            start_time = reference_time - timedelta(days=max(settings.live_default_search_days, 7))
        else:
            start_time = reference_time - timedelta(hours=6)
        return sorted(
            [
                item
                for item in self._search_records(
                    source,
                    dtstart=start_time,
                    dtend=reference_time,
                    count=max(settings.live_workbench_frames * 2, 6 if family != DataFamily.SARAH3 else 80),
                )
                if family != DataFamily.SARAH3 or self._is_sarah_radiation_record(item)
            ],
            key=lambda item: item.sensing_time,
        )

    def _build_product_timeline(self, record: LiveProductRecord) -> list[TimelineFrame]:
        if record.family == DataFamily.SARAH3:
            dtstart = record.sensing_time - timedelta(days=max(settings.live_workbench_frames, 7))
        else:
            dtstart = record.sensing_time - timedelta(hours=max(settings.live_workbench_frames, 4))
        records = self._search_records(
            record.source,
            dtstart=dtstart,
            dtend=record.sensing_time + timedelta(minutes=1),
            count=max(settings.live_workbench_frames, 4 if record.family != DataFamily.SARAH3 else 80),
        )
        if record.family == DataFamily.SARAH3:
            records = [item for item in records if self._is_sarah_radiation_record(item)]
        records = sorted(records, key=lambda item: item.sensing_time)

        frames: list[TimelineFrame] = []
        for index, frame_record in enumerate(records[-settings.live_workbench_frames :]):
            frames.append(
                TimelineFrame(
                    index=index,
                    timestamp=frame_record.sensing_time,
                    preview_url=self._preview_path(frame_record.product_id, frame_record.family),
                    metrics=FrameMetric(
                        cloud_coverage_percent=None,
                        mean_cloud_top_km=None,
                        radiation_wm2=None,
                        scene_note=self._timeline_scene_note(frame_record),
                    ),
                )
            )
        return frames

    def _build_entries(
        self,
        record: LiveProductRecord,
        payload_access_status: PayloadAccessStatus,
    ) -> list[FileEntry]:
        entries: list[FileEntry] = [
            FileEntry(
                id=f"{record.product_id}-preview",
                label="Live quicklook",
                file_name=f"{record.product_id}.{'png' if record.source.wms_layer else 'svg'}",
                format="PNG" if record.source.wms_layer else "SVG",
                size_label="Generated on demand",
                size_bytes=0,
                access_status=PayloadAccessStatus.DOWNLOADABLE,
                type="preview",
                download_url=self._preview_path(record.product_id, record.family),
                metadata_url=f"/api/v1/products/{record.product_id}",
            ),
            FileEntry(
                id=f"{record.product_id}-metadata-json",
                label="Normalized metadata export",
                file_name=f"{record.product_id}.json",
                format="JSON",
                size_label="Generated on demand",
                size_bytes=0,
                access_status=PayloadAccessStatus.DOWNLOADABLE,
                type="metadata",
                metadata_url=f"/api/v1/products/{record.product_id}",
            ),
        ]

        for index, link in enumerate(record.entry_links):
            file_name = self._entry_file_name(link)
            media_type = str(link.get("mediaType") or "")
            is_metadata = file_name.lower().endswith(".xml") or "json" in media_type or "xml" in media_type
            access_status = PayloadAccessStatus.DOWNLOADABLE if is_metadata else payload_access_status
            entries.append(
                FileEntry(
                    id=f"{record.product_id}-entry-{index}",
                    label=self._entry_label(file_name, media_type),
                    file_name=file_name,
                    format=self._format_from_media_type(media_type, file_name),
                    size_label=self._format_size(record.product_size_bytes if not is_metadata else 0),
                    size_bytes=record.product_size_bytes if not is_metadata else 0,
                    access_status=access_status,
                    type="metadata" if is_metadata else "payload",
                    metadata_url=f"/api/v1/products/{record.product_id}",
                    note=(
                        self._licensing_note(payload_access_status, record.collection_rights)
                        if not is_metadata and payload_access_status != PayloadAccessStatus.DOWNLOADABLE
                        else None
                    ),
                )
            )

        if record.download_url:
            entries.append(
                FileEntry(
                    id=f"{record.product_id}-package",
                    label="Product package",
                    file_name=f"{record.product_id}.zip",
                    format="ZIP",
                    size_label=self._format_size(record.product_size_bytes),
                    size_bytes=record.product_size_bytes,
                    access_status=payload_access_status,
                    type="payload",
                    metadata_url=f"/api/v1/products/{record.product_id}",
                    note=(
                        self._licensing_note(payload_access_status, record.collection_rights)
                        if payload_access_status != PayloadAccessStatus.DOWNLOADABLE
                        else None
                    ),
                )
            )

        return entries

    def _selected_families(self, families: list[str] | None, keep_status: str | None) -> list[DataFamily]:
        if families:
            selected: list[DataFamily] = []
            for family in families:
                try:
                    selected.append(DataFamily(family))
                except ValueError:
                    continue
            return selected or list(PRIMARY_FAMILIES)

        if keep_status == KeepStatus.OPTIONAL.value:
            return [DataFamily.AMV]
        return list(PRIMARY_FAMILIES)

    def _get_representative_product_id(self, family: DataFamily) -> str:
        now = datetime.now(UTC)
        with self._lock:
            cached = self._representative_cache.get(family)
            if cached and cached[0] > now:
                return cached[1]

        definition = LIVE_FAMILY_REGISTRY[family]
        source = next((item for item in definition.search_sources if item.preferred_for_timeline), definition.search_sources[0])
        records = self._search_records(
            source,
            dtstart=now - timedelta(days=max(settings.live_default_search_days, 7 if family == DataFamily.SARAH3 else 1)),
            dtend=now,
            count=1 if family != DataFamily.SARAH3 else 80,
        )
        if family == DataFamily.SARAH3:
            records = [record for record in records if self._is_sarah_radiation_record(record)]
        if not records:
            raise KeyError(f"No live representative product found for {family.value}.")

        product_id = records[0].product_id
        with self._lock:
            self._representative_cache[family] = (now + timedelta(minutes=10), product_id)
        return product_id

    def _search_records(
        self,
        source: LiveCollectionSource,
        *,
        dtstart: datetime,
        dtend: datetime,
        count: int,
        product_id: str | None = None,
    ) -> list[LiveProductRecord]:
        payload = eumetsat_client.search_products(
            source.collection_id,
            dtstart=dtstart.isoformat().replace("+00:00", "Z"),
            dtend=dtend.isoformat().replace("+00:00", "Z"),
            count=count,
            product_id=product_id,
        )
        features = payload.get("features", [])
        return [self._record_from_feature(feature, source) for feature in features]

    def _resolve_product(self, product_id: str) -> LiveProductRecord:
        with self._lock:
            cached = self._record_cache.get(product_id)
        if cached:
            return cached

        search_end = datetime.now(UTC)
        search_start = search_end - timedelta(days=max(settings.live_default_search_days, 7))

        for definition in LIVE_FAMILY_REGISTRY.values():
            for source in definition.search_sources:
                records = self._search_records(
                    source,
                    dtstart=search_start,
                    dtend=search_end,
                    count=1,
                    product_id=product_id,
                )
                if records:
                    return records[0]

        raise KeyError(product_id)

    def _record_from_feature(self, feature: dict[str, Any], source: LiveCollectionSource) -> LiveProductRecord:
        properties = feature.get("properties", {})
        identifier = str(properties.get("identifier") or feature.get("id") or properties.get("title") or "unknown")
        with self._lock:
            cached = self._record_cache.get(identifier)
        if cached:
            return cached

        interval = str(properties.get("date") or "")
        sensing_start, sensing_end = self._parse_interval(interval)
        publication_time = self._parse_dt(properties.get("updated")) or sensing_end
        links = properties.get("links") or {}
        alternates = list(links.get("alternates") or [])
        data_links = list(links.get("data") or [])
        entry_links = tuple(links.get("sip-entries") or [])
        collection = self._collection_detail(source.collection_id)
        collection_feature = collection.get("collection", {})
        collection_properties = collection_feature.get("properties", {})

        record = LiveProductRecord(
            product_id=identifier,
            family=self._family_for_collection(source.collection_id),
            source=source,
            collection_title=str(collection_properties.get("title") or source.collection_id),
            collection_rights=tuple(str(value) for value in collection_properties.get("rights") or []),
            bbox=self._bbox_from_geometry(collection_feature.get("geometry")) or settings.germany_bbox,
            identifier=identifier,
            raw_title=str(properties.get("title") or identifier),
            sensing_start=sensing_start,
            sensing_time=sensing_end,
            publication_time=publication_time,
            product_type_code=str((properties.get("productInformation") or {}).get("productType") or source.product_type),
            product_size_bytes=int((properties.get("productInformation") or {}).get("size") or 0),
            download_url=self._first_link(data_links),
            metadata_url=self._metadata_json_url(alternates),
            entry_links=entry_links,
            feature=feature,
        )

        with self._lock:
            self._record_cache[identifier] = record
        return record

    def _normalize_summary(
        self,
        record: LiveProductRecord,
        *,
        payload_access_status: PayloadAccessStatus | None = None,
    ) -> ProductSummary:
        definition = LIVE_FAMILY_REGISTRY[record.family]
        access_status = payload_access_status or self._payload_access_status(record)
        collection_note = self._collection_note(record)

        return ProductSummary(
            id=record.product_id,
            title=self._friendly_title(record),
            data_family=record.family,
            product_type=self._friendly_product_type(record),
            source_collection=record.source.collection_id,
            sensing_time=record.sensing_time,
            publication_time=record.publication_time,
            bbox=record.bbox,
            germany_supported=self._supports_germany(record.bbox),
            germany_coverage_note=collection_note,
            file_format=self._file_format(record),
            payload_access_status=access_status,
            preview_url=self._preview_path(record.product_id, record.family),
            download_job_endpoint="/api/v1/downloads/jobs",
            interpretation_summary=definition.interpretation_summary,
            model_role=definition.model_role,
            keep_status=definition.keep_status,
            resolution=definition.default_resolution,
            time_coverage=definition.default_time_coverage,
            spatial_coverage=definition.default_spatial_coverage,
            licensing_note=self._licensing_note(access_status, record.collection_rights),
            why_selected=definition.why_selected,
            why_not_others=definition.why_not_others,
        )

    def _payload_access_status(self, record: LiveProductRecord) -> PayloadAccessStatus:
        if not record.download_url:
            return PayloadAccessStatus.METADATA_ONLY
        return eumetsat_client.check_download_access(record.download_url, cache_key=record.product_id)

    def _collection_detail(self, collection_id: str) -> dict[str, Any]:
        with self._lock:
            cached = self._collection_cache.get(collection_id)
        if cached:
            return cached

        detail = eumetsat_client.fetch_collection_detail(collection_id)
        with self._lock:
            self._collection_cache[collection_id] = detail
        return detail

    def _family_for_collection(self, collection_id: str) -> DataFamily:
        for family, definition in LIVE_FAMILY_REGISTRY.items():
            if any(source.collection_id == collection_id for source in definition.search_sources):
                return family
        return DataFamily.SEVIRI

    def _supports_germany(self, bbox: tuple[float, float, float, float]) -> bool:
        germany = settings.germany_bbox
        return bbox[0] <= germany[2] and bbox[2] >= germany[0] and bbox[1] <= germany[3] and bbox[3] >= germany[1]

    def _friendly_title(self, record: LiveProductRecord) -> str:
        definition = LIVE_FAMILY_REGISTRY[record.family]
        timestamp = record.sensing_time.strftime("%d %b %Y %H:%M UTC")
        return f"{definition.title} | {timestamp}"

    def _friendly_product_type(self, record: LiveProductRecord) -> str:
        if record.source.product_type.lower() in record.product_type_code.lower():
            return record.source.product_type
        return f"{record.source.product_type} ({record.product_type_code})"

    def _collection_note(self, record: LiveProductRecord) -> str:
        definition = LIVE_FAMILY_REGISTRY[record.family]
        return f"{definition.germany_note} Source collection: {record.collection_title}."

    def _licensing_note(
        self,
        access_status: PayloadAccessStatus,
        rights: tuple[str, ...],
    ) -> str:
        rights_text = ", ".join(rights) if rights else "collection rights not stated"
        if access_status == PayloadAccessStatus.DOWNLOADABLE:
            return f"Payload access is available through the backend with the configured server-side EUMETSAT credentials. Rights: {rights_text}."
        if access_status == PayloadAccessStatus.RESTRICTED:
            return f"Metadata available. Payload requires an EUMETSAT licence for the configured credentials. Rights: {rights_text}."
        return f"Metadata available. Payload access could not be confirmed from the current live check. Rights: {rights_text}."

    def _file_format(self, record: LiveProductRecord) -> str:
        for link in record.entry_links:
            file_name = self._entry_file_name(link).lower()
            if file_name.endswith(".nc"):
                return "NetCDF4"
            if file_name.endswith(".nat"):
                return "Native scene package"
        if record.source.collection_id == LIVE_FAMILY_REGISTRY[DataFamily.SEVIRI].primary_collection_id:
            return "Mission-native imagery package"
        return LIVE_FAMILY_REGISTRY[record.family].file_format_hint

    def _platform_label(self, feature: dict[str, Any]) -> str:
        acquisition = ((feature.get("properties") or {}).get("acquisitionInformation") or [{}])[0]
        platform = acquisition.get("platform") or {}
        return str(platform.get("platformShortName") or "Not stated")

    def _instrument_label(self, feature: dict[str, Any]) -> str:
        acquisition = ((feature.get("properties") or {}).get("acquisitionInformation") or [{}])[0]
        instrument = acquisition.get("instrument") or {}
        return str(instrument.get("instrumentShortName") or "Not stated")

    def _overview_note(self, family: DataFamily) -> str:
        if family == DataFamily.SEVIRI:
            return "A live geostationary scene from MSG/SEVIRI showing raw cloud evolution over Germany and upstream regions."
        if family == DataFamily.CLOUD_MASK:
            return "A live structure layer that makes cloud presence or class more explicit than the raw image alone."
        if family == DataFamily.CLOUD_TOP:
            return "A live cloud-analysis layer that adds physical structure, especially cloud-top context, to the scene."
        return "A live SARAH-3 product that keeps the radiation objective visible inside the same dashboard workflow."

    def _training_note(self, family: DataFamily) -> str:
        if family == DataFamily.SEVIRI:
            return "Use as the main image branch for cloud-motion learning and short-horizon temporal context."
        if family == DataFamily.CLOUD_MASK:
            return "Use for masking, class-aware sampling, or auxiliary supervision that makes the model easier to interpret."
        if family == DataFamily.CLOUD_TOP:
            return "Use as a physical context branch or auxiliary target that separates shallow and deeper cloud regimes."
        return "Use as a benchmark, supervisory signal, or evaluation target tied directly to the project's radiation objective."

    def _timeline_scene_note(self, record: LiveProductRecord) -> str:
        return (
            f"{LIVE_FAMILY_REGISTRY[record.family].title} frame from {record.sensing_time.strftime('%d %b %Y %H:%M UTC')}. "
            "Live summary metrics are intentionally left blank until downstream scientific derivations are added."
        )

    def _alignment_note(
        self,
        label: str,
        aligned_time: datetime,
        reference_time: datetime,
        *,
        daily_family: bool = False,
    ) -> str:
        delta_minutes = abs((aligned_time - reference_time).total_seconds()) / 60
        if daily_family:
            return (
                f"{label} is a lower-cadence context source; this view uses the nearest available product "
                f"({delta_minutes:.0f} minutes away)."
            )
        if delta_minutes <= 5:
            return f"{label} is tightly aligned to the active frame."
        return f"{label} is the nearest available live product, about {delta_minutes:.0f} minutes from the active frame."

    def _nearest_record(self, records: list[LiveProductRecord], target_time: datetime) -> LiveProductRecord | None:
        if not records:
            return None
        return min(records, key=lambda item: abs((item.sensing_time - target_time).total_seconds()))

    def _bbox_from_geometry(self, geometry: dict[str, Any] | None) -> tuple[float, float, float, float] | None:
        if not geometry:
            return None
        coordinates = geometry.get("coordinates") or []
        flat: list[tuple[float, float]] = []

        def walk(values: Any) -> None:
            if isinstance(values, (list, tuple)) and len(values) == 2 and all(isinstance(item, (int, float)) for item in values):
                flat.append((float(values[0]), float(values[1])))
                return
            if isinstance(values, (list, tuple)):
                for item in values:
                    walk(item)

        walk(coordinates)
        if not flat:
            return None
        xs = [item[0] for item in flat]
        ys = [item[1] for item in flat]
        return (min(xs), min(ys), max(xs), max(ys))

    def _parse_interval(self, value: str) -> tuple[datetime, datetime]:
        if "/" not in value:
            parsed = self._parse_dt(value) or datetime.now(UTC)
            return parsed, parsed
        start, end = value.split("/", 1)
        start_dt = self._parse_dt(start) or datetime.now(UTC)
        end_dt = self._parse_dt(end) or start_dt
        return start_dt, end_dt

    def _parse_dt(self, value: Any) -> datetime | None:
        if not value or not isinstance(value, str):
            return None
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
        except ValueError:
            return None

    def _metadata_json_url(self, links: list[dict[str, Any]]) -> str | None:
        for link in links:
            href = str(link.get("href") or "")
            if "format=json" in href:
                return href
        return None

    def _first_link(self, links: list[dict[str, Any]]) -> str | None:
        for link in links:
            href = str(link.get("href") or "")
            if href:
                return href
        return None

    def _entry_file_name(self, link: dict[str, Any]) -> str:
        title = str(link.get("title") or "")
        if title:
            return title
        href = str(link.get("href") or "")
        query = parse_qs(urlparse(href).query)
        name = query.get("name", [""])[0]
        return name or "entry"

    def _entry_label(self, file_name: str, media_type: str) -> str:
        lower_name = file_name.lower()
        if lower_name == "eopmetadata.xml":
            return "EOP metadata"
        if lower_name == "manifest.xml":
            return "Manifest"
        if lower_name.endswith(".nc"):
            return "Science payload"
        if lower_name.endswith(".nat"):
            return "Native scene payload"
        if "json" in media_type:
            return "Metadata JSON"
        return "Product entry"

    def _format_from_media_type(self, media_type: str, file_name: str) -> str:
        lower_name = file_name.lower()
        if lower_name.endswith(".xml"):
            return "XML"
        if lower_name.endswith(".nc"):
            return "NetCDF4"
        if lower_name.endswith(".nat"):
            return "Native"
        if "json" in media_type:
            return "JSON"
        if "zip" in media_type:
            return "ZIP"
        return media_type or "Binary"

    def _format_size(self, size_bytes: int) -> str:
        if size_bytes <= 0:
            return "Generated on demand"
        size = float(size_bytes)
        units = ["B", "KB", "MB", "GB", "TB"]
        for unit in units:
            if size < 1024 or unit == units[-1]:
                if unit == "B":
                    return f"{int(size)} {unit}"
                return f"{size:.1f} {unit}"
            size /= 1024
        return f"{size_bytes} B"

    def _time_window_label(self, start: datetime, end: datetime) -> str:
        if start == end:
            return start.isoformat()
        return f"{start.isoformat()} to {end.isoformat()}"

    def _is_sarah_radiation_record(self, record: LiveProductRecord) -> bool:
        identifier = record.identifier.lower()
        return "sisin" in identifier or "sisdm" in identifier

    def _preview_path(self, product_id: str, family: DataFamily) -> str:
        return f"/api/v1/products/{product_id}/preview?family={family.value}"

    def _wms_time(self, value: datetime) -> str:
        return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _dedupe_products(self, products: list[ProductSummary]) -> list[ProductSummary]:
        deduped: dict[str, ProductSummary] = {}
        for product in products:
            deduped[product.id] = product
        return list(deduped.values())

    def _fallback_preview_svg(self, record: LiveProductRecord, family: DataFamily, time_value: datetime) -> str:
        definition = LIVE_FAMILY_REGISTRY[family]
        access_status = self._payload_access_status(record)
        palette = {
            DataFamily.SEVIRI: ("#0b2130", "#2e6778"),
            DataFamily.CLOUD_MASK: ("#173324", "#507f63"),
            DataFamily.CLOUD_TOP: ("#302018", "#a96240"),
            DataFamily.SARAH3: ("#342810", "#c48d31"),
        }
        primary, secondary = palette.get(family, ("#102436", "#41647a"))
        status = (
            "Payload available"
            if access_status == PayloadAccessStatus.DOWNLOADABLE
            else "Metadata available"
            if access_status == PayloadAccessStatus.METADATA_ONLY
            else "Payload requires licence"
        )
        return f"""
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 520" role="img" aria-label="{record.product_id} preview">
  <defs>
    <linearGradient id="bg" x1="0%" x2="100%" y1="0%" y2="100%">
      <stop offset="0%" stop-color="{primary}" />
      <stop offset="100%" stop-color="{secondary}" />
    </linearGradient>
  </defs>
  <rect width="900" height="520" rx="28" fill="url(#bg)" />
  <rect x="28" y="28" width="844" height="464" rx="22" fill="rgba(255,255,255,0.06)" stroke="rgba(255,255,255,0.16)" />
  <text x="58" y="78" fill="rgba(255,255,255,0.75)" font-family="system-ui" font-size="18">Helios live preview</text>
  <text x="58" y="126" fill="#ffffff" font-family="system-ui" font-size="34" font-weight="700">{definition.title}</text>
  <text x="58" y="162" fill="rgba(255,255,255,0.8)" font-family="system-ui" font-size="18">{time_value.strftime("%d %b %Y %H:%M UTC")}</text>
  <text x="58" y="232" fill="rgba(255,255,255,0.92)" font-family="system-ui" font-size="22">Metadata-aware preview</text>
  <text x="58" y="268" fill="rgba(255,255,255,0.78)" font-family="system-ui" font-size="18">{definition.interpretation_summary}</text>
  <text x="58" y="314" fill="rgba(255,255,255,0.78)" font-family="system-ui" font-size="18">Collection: {record.source.collection_id}</text>
  <text x="58" y="350" fill="rgba(255,255,255,0.78)" font-family="system-ui" font-size="18">Preview mode: server-rendered fallback</text>
  <text x="58" y="386" fill="rgba(255,255,255,0.78)" font-family="system-ui" font-size="18">Access state: {status}</text>
  <rect x="58" y="420" width="784" height="18" rx="9" fill="rgba(255,255,255,0.14)" />
  <rect x="58" y="420" width="{420 if access_status == PayloadAccessStatus.DOWNLOADABLE else 260}" height="18" rx="9" fill="rgba(255,255,255,0.72)" />
</svg>
        """.strip()


live_catalog_service = LiveCatalogService()
