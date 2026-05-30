from __future__ import annotations

import json
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Lock, Thread
from uuid import uuid4

from app.core.config import settings
from app.core.spatial import GermanyCoordinate, validate_germany_coordinate
from app.data.live_family_registry import LIVE_FAMILY_REGISTRY
from app.schemas.catalog import DataFamily, PayloadAccessStatus
from app.schemas.downloads import (
    DownloadDestination,
    DownloadJob,
    DownloadKind,
    DownloadMode,
    DownloadOutput,
    DownloadRequest,
    DownloadState,
    IncludedProduct,
    PackageStrategy,
)
from app.schemas.geo import SelectedCoordinate
from app.services.catalog_service import catalog_service
from app.services.eumetsat_client import eumetsat_client
from app.services.live_catalog_service import LiveProductRecord, live_catalog_service

DOWNLOAD_PAGE_SIZE = 50
MAX_DOWNLOAD_PRODUCTS = 120


class DownloadService:
    def __init__(self) -> None:
        self._lock = Lock()
        self._workers: dict[str, Thread] = {}
        self._state_path = Path(settings.state_path)
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        self._download_root = settings.artifact_root / "downloads"
        self._download_root.mkdir(parents=True, exist_ok=True)
        if not self._state_path.exists():
            self._state_path.write_text("[]", encoding="utf-8")

    def _selected_coordinate_model(self, coordinate: GermanyCoordinate | None) -> SelectedCoordinate | None:
        if coordinate is None:
            return None
        return SelectedCoordinate(
            latitude=coordinate.latitude,
            longitude=coordinate.longitude,
            label=coordinate.label,
        )

    def list_jobs(
        self,
        *,
        family: str | None = None,
        state: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        job_type: str | None = None,
        licence_state: str | None = None,
    ) -> list[DownloadJob]:
        jobs = list(sorted(self._read(), key=lambda job: job.created_at, reverse=True))

        if family:
            jobs = [job for job in jobs if job.family == family]
        if state:
            jobs = [job for job in jobs if job.state.value == state]
        if licence_state:
            jobs = [job for job in jobs if job.licence_state.value == licence_state]
        if job_type:
            jobs = [
                job
                for job in jobs
                if (job.download_kind and job.download_kind.value == job_type)
                or (job.mode and job.mode.value == job_type)
            ]
        if date_from:
            start = date_from.astimezone(UTC)
            jobs = [
                job
                for job in jobs
                if (job.date_to or job.created_at).astimezone(UTC) >= start
            ]
        if date_to:
            end = date_to.astimezone(UTC)
            jobs = [
                job
                for job in jobs
                if (job.date_from or job.created_at).astimezone(UTC) <= end
            ]
        return jobs

    def get_job(self, job_id: str) -> DownloadJob:
        for job in self._read():
            if job.id == job_id:
                return job
        raise KeyError(job_id)

    def create_job(self, request: DownloadRequest) -> DownloadJob:
        legacy_request = request.model_copy(deep=True)
        if legacy_request.mode == DownloadMode.METADATA:
            legacy_request.include_metadata = True
            legacy_request.include_payload_if_permitted = False
        elif legacy_request.mode == DownloadMode.PAYLOAD:
            legacy_request.include_metadata = False
            legacy_request.include_payload_if_permitted = True
        return self.request_download(legacy_request)

    def request_download(self, request: DownloadRequest) -> DownloadJob:
        now = datetime.now(UTC)
        selected_coordinate = validate_germany_coordinate(request.latitude, request.longitude)
        selected_coordinate_model = self._selected_coordinate_model(selected_coordinate)
        included_products, note = self._resolve_request_products(request)
        payload_status = self._aggregate_payload_status(included_products, request)
        title = self._job_title(request, included_products)
        family = request.family or (included_products[0].family if included_products else "mixed")
        can_generate_metadata = request.include_metadata and bool(included_products)
        can_generate_payload = request.include_payload_if_permitted and any(
            item.payload_access_status == PayloadAccessStatus.DOWNLOADABLE for item in included_products
        )
        blocked = not included_products or (not can_generate_metadata and not can_generate_payload)
        state = DownloadState.BLOCKED if blocked else DownloadState.QUEUED

        if blocked:
            status_message = note or "No downloadable or metadata-exportable products matched the current request."
        elif payload_status == PayloadAccessStatus.RESTRICTED and request.include_metadata:
            status_message = "Metadata export will be prepared. Some payloads require an EUMETSAT licence and will be omitted."
        else:
            status_message = "Request queued. The backend is preparing a browser-ready download."

        package_manifest = {
            "requested_family": request.family,
            "requested_subtypes": request.subtypes,
            "scope": request.scope,
            "site_id": request.site_id,
            "latitude": request.latitude,
            "longitude": request.longitude,
            "selected_coordinate": (
                selected_coordinate_model.model_dump(mode="json") if selected_coordinate_model is not None else None
            ),
            "date_from": request.date_from.isoformat() if request.date_from else None,
            "date_to": request.date_to.isoformat() if request.date_to else None,
            "latest_only": request.latest_only,
            "include_metadata": request.include_metadata,
            "include_payload_if_permitted": request.include_payload_if_permitted,
            "package_strategy": request.package_strategy.value,
            "request_note": note,
        }

        job = DownloadJob(
            id=str(uuid4()),
            product_id=request.product_id if len(included_products) == 1 else None,
            product_title=title,
            family=family,
            subtypes=request.subtypes,
            mode=request.mode,
            destination=request.destination,
            state=state,
            progress_percent=100 if blocked else 0,
            created_at=now,
            updated_at=now,
            payload_access_status=payload_status,
            licence_state=payload_status,
            status_message=status_message,
            provenance=[
                f"{now.isoformat()} Created browser-ready download job.",
                f"{now.isoformat()} Scope: {request.scope or 'default'}; latest_only={request.latest_only}.",
                *(
                    [f"{now.isoformat()} Custom coordinate: {selected_coordinate.label}."]
                    if selected_coordinate is not None
                    else []
                ),
            ],
            outputs=[],
            included_products=included_products,
            package_manifest=package_manifest,
            date_from=request.date_from,
            date_to=request.date_to,
            scope=request.scope,
            site_id=request.site_id,
            selected_coordinate=selected_coordinate_model,
            destination_path=None,
            local_artifact_path=None,
        )

        jobs = self._read()
        jobs.append(job)
        self._write(jobs)

        if not blocked:
            worker = Thread(target=self._run_job, args=(job.id,), daemon=True)
            self._workers[job.id] = worker
            worker.start()

        return job

    def get_output_path(self, job_id: str, output_id: str) -> tuple[Path, DownloadOutput]:
        job = self.get_job(job_id)
        output = next((item for item in job.outputs if item.id == output_id), None)
        if output is None:
            raise KeyError(output_id)
        path = self._download_root / job_id / output.filename
        if not path.exists() and job.local_artifact_path:
            legacy_path = Path(job.local_artifact_path)
            if legacy_path.exists() and legacy_path.name == output.filename:
                return legacy_path, output
        if not path.exists():
            raise KeyError(output_id)
        return path, output

    def _run_job(self, job_id: str) -> None:
        try:
            job = self.get_job(job_id)
            stage_root = self._download_root / job_id
            stage_root.mkdir(parents=True, exist_ok=True)
            manifest = job.package_manifest or {}
            include_metadata = bool(manifest.get("include_metadata", True))
            include_payload = bool(manifest.get("include_payload_if_permitted", True))
            package_strategy = PackageStrategy(manifest.get("package_strategy", PackageStrategy.SINGLE.value))

            self._update_job(
                job_id,
                state=DownloadState.DOWNLOADING,
                progress_percent=12,
                status_message="Resolving product descriptors and preparing a browser-ready export.",
                provenance_append=f"{datetime.now(UTC).isoformat()} Started export packaging.",
            )

            outputs: list[DownloadOutput] = []
            blocked_payloads: list[str] = []
            payload_ready_count = 0

            use_package = (
                package_strategy != PackageStrategy.SINGLE
                or len(job.included_products) > 1
                or (include_metadata and include_payload)
            )

            if use_package:
                archive_path = stage_root / self._package_filename(job)
                with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                    for index, product in enumerate(job.included_products, start=1):
                        self._update_job(
                            job_id,
                            progress_percent=min(20 + index * 55 // max(len(job.included_products), 1), 82),
                            status_message=f"Packaging {product.title}.",
                        )
                        if include_metadata:
                            metadata_descriptor = catalog_service.get_download_descriptor(product.product_id, DownloadMode.METADATA)
                            archive.writestr(
                                f"metadata/{product.product_id}.json",
                                json.dumps(metadata_descriptor.metadata_payload or {}, indent=2),
                            )
                        if include_payload:
                            payload_descriptor = catalog_service.get_download_descriptor(product.product_id, DownloadMode.PAYLOAD)
                            if (
                                payload_descriptor.access_status == PayloadAccessStatus.DOWNLOADABLE
                                and payload_descriptor.source_url
                            ):
                                payload_path = stage_root / payload_descriptor.file_name
                                if not payload_path.exists():
                                    eumetsat_client.download_to_path(payload_descriptor.source_url, payload_path)
                                archive.write(payload_path, arcname=f"payloads/{payload_path.name}")
                                payload_ready_count += 1
                            else:
                                blocked_payloads.append(product.product_id)

                    archive.writestr(
                        "manifest.json",
                        json.dumps(
                            {
                                "generated_at": datetime.now(UTC).isoformat(),
                                "job_id": job.id,
                                "family": job.family,
                                "subtypes": job.subtypes,
                                "scope": job.scope,
                                "site_id": job.site_id,
                                "selected_coordinate": (
                                    job.selected_coordinate.model_dump(mode="json")
                                    if job.selected_coordinate is not None
                                    else None
                                ),
                                "request": manifest,
                                "included_products": [item.model_dump(mode="json") for item in job.included_products],
                                "blocked_payloads": blocked_payloads,
                            },
                            indent=2,
                        ),
                    )

                outputs.append(self._output_for_file(job.id, archive_path, DownloadKind.PACKAGE, job.licence_state))
            else:
                product = job.included_products[0]
                if include_payload:
                    payload_descriptor = catalog_service.get_download_descriptor(product.product_id, DownloadMode.PAYLOAD)
                    if payload_descriptor.access_status == PayloadAccessStatus.DOWNLOADABLE and payload_descriptor.source_url:
                        payload_path = stage_root / payload_descriptor.file_name
                        if not payload_path.exists():
                            eumetsat_client.download_to_path(payload_descriptor.source_url, payload_path)
                        outputs.append(self._output_for_file(job.id, payload_path, DownloadKind.PAYLOAD, job.licence_state))
                        payload_ready_count += 1
                    elif include_metadata:
                        metadata_descriptor = catalog_service.get_download_descriptor(product.product_id, DownloadMode.METADATA)
                        metadata_path = stage_root / metadata_descriptor.file_name
                        metadata_path.write_text(
                            json.dumps(metadata_descriptor.metadata_payload or {}, indent=2),
                            encoding="utf-8",
                        )
                        outputs.append(
                            self._output_for_file(job.id, metadata_path, DownloadKind.METADATA, job.licence_state)
                        )
                        blocked_payloads.append(product.product_id)
                else:
                    metadata_descriptor = catalog_service.get_download_descriptor(product.product_id, DownloadMode.METADATA)
                    metadata_path = stage_root / metadata_descriptor.file_name
                    metadata_path.write_text(
                        json.dumps(metadata_descriptor.metadata_payload or {}, indent=2),
                        encoding="utf-8",
                    )
                    outputs.append(self._output_for_file(job.id, metadata_path, DownloadKind.METADATA, job.licence_state))

            if not outputs:
                raise RuntimeError("No browser-ready output could be created for this request.")

            primary_output = outputs[0]
            if blocked_payloads and payload_ready_count == 0 and include_metadata:
                final_message = "Metadata export is ready. Requested payloads require an EUMETSAT licence for the configured credentials."
            elif blocked_payloads:
                final_message = "Package is ready. Some requested payloads were omitted because they require an EUMETSAT licence."
            else:
                final_message = "Browser-ready download is prepared."

            if job.destination == DownloadDestination.MINIO:
                final_message += " MinIO upload is not configured in this local build, so the staged export remains available through the browser."

            self._update_job(
                job_id,
                state=DownloadState.STORED,
                progress_percent=100,
                status_message=final_message,
                provenance_append=f"{datetime.now(UTC).isoformat()} Prepared {primary_output.filename} for browser download.",
                outputs=outputs,
                download_url=primary_output.download_url,
                filename=primary_output.filename,
                content_type=primary_output.content_type,
                size_bytes=primary_output.size_bytes,
                download_kind=primary_output.download_kind,
                is_browser_download_ready=primary_output.is_browser_download_ready,
                destination_path=None,
                local_artifact_path=str((self._download_root / job_id / primary_output.filename).resolve()),
            )
        except Exception as exc:
            self._update_job(
                job_id,
                state=DownloadState.FAILED,
                progress_percent=100,
                status_message=f"Job failed fast: {exc}",
                provenance_append=f"{datetime.now(UTC).isoformat()} Job failed: {exc}",
            )
        finally:
            self._workers.pop(job_id, None)

    def _resolve_request_products(self, request: DownloadRequest) -> tuple[list[IncludedProduct], str | None]:
        if request.product_id:
            product = catalog_service.get_product(request.product_id)
            return (
                [
                    IncludedProduct(
                        product_id=product.id,
                        title=product.title,
                        family=product.data_family.value,
                        source_collection=product.source_collection,
                        sensing_time=product.sensing_time,
                        payload_access_status=product.payload_access_status,
                        subtype=request.subtypes[0] if request.subtypes else None,
                        licensing_note=product.licensing_note,
                    )
                ],
                None,
            )

        family = self._family_enum(request.family)
        if family is None:
            return [], "The requested family is not supported."

        records, truncated = self._family_records(request, family)
        included: list[IncludedProduct] = []
        for record in records:
            access_status = live_catalog_service._payload_access_status(record) if settings.catalog_mode == "live" else PayloadAccessStatus.METADATA_ONLY
            licensing_note = (
                live_catalog_service._licensing_note(access_status, record.collection_rights)
                if settings.catalog_mode == "live"
                else "Demo mode metadata export."
            )
            included.append(
                IncludedProduct(
                    product_id=record.product_id,
                    title=live_catalog_service._friendly_title(record) if settings.catalog_mode == "live" else record.raw_title,
                    family=record.family.value,
                    source_collection=record.source.collection_id,
                    sensing_time=record.sensing_time,
                    payload_access_status=access_status,
                    subtype=self._subtype_for_record(record, request.subtypes),
                    licensing_note=licensing_note,
                )
            )

        note = None
        if truncated:
            note = f"The request was capped to the first {len(included)} products so the export remains manageable in the live dashboard."
        elif not included:
            note = "No products matched the current family, scope, and date filters."
        return included, note

    def _family_records(self, request: DownloadRequest, family: DataFamily) -> tuple[list[LiveProductRecord], bool]:
        if settings.catalog_mode != "live":
            search = catalog_service.search(
                query=None,
                families=[family.value],
                availability=None,
                keep_status=None,
                roi="germany" if request.scope == "germany" else None,
            )
            records: list[LiveProductRecord] = []
            for product in search.results[: min(MAX_DOWNLOAD_PRODUCTS, 24)]:
                record = live_catalog_service._resolve_product(product.id)
                records.append(record)
            if request.latest_only and records:
                return [sorted(records, key=lambda item: item.sensing_time)[-1]], False
            return sorted(records, key=lambda item: item.sensing_time), False

        end = (request.date_to or datetime.now(UTC)).astimezone(UTC)
        if request.latest_only and request.date_from is None and request.date_to is None:
            default_days = 7 if family == DataFamily.SARAH3 else 2
            start = end - timedelta(days=default_days)
        else:
            start = (request.date_from or (end - timedelta(days=1))).astimezone(UTC)
        if start >= end:
            start = end - timedelta(days=1)

        records: list[LiveProductRecord] = []
        for source in self._sources_for_family(family, request.scope, request.subtypes):
            records.extend(self._search_records_paginated(source, start=start, end=end, max_items=MAX_DOWNLOAD_PRODUCTS))

        if family == DataFamily.SARAH3:
            records = [record for record in records if "sisin" in record.identifier.lower()]

        unique: dict[str, LiveProductRecord] = {}
        for record in sorted(records, key=lambda item: item.sensing_time):
            unique[record.product_id] = record
        ordered = list(unique.values())

        truncated = len(ordered) >= MAX_DOWNLOAD_PRODUCTS
        if request.latest_only and ordered:
            return [ordered[-1]], truncated
        return ordered[:MAX_DOWNLOAD_PRODUCTS], truncated

    def _sources_for_family(self, family: DataFamily, scope: str | None, subtypes: list[str]) -> list:
        definition = LIVE_FAMILY_REGISTRY[family]
        if family == DataFamily.SEVIRI:
            if scope == "germany":
                return [definition.search_sources[1]]
            if scope == "globe":
                return [definition.search_sources[0]]
        if family == DataFamily.CLOUD_MASK:
            normalized = {item.lower().replace(" ", "_") for item in subtypes}
            if not normalized or "all" in normalized:
                return list(definition.search_sources)
            sources = []
            if normalized & {"cloud_mask", "mask"}:
                sources.append(definition.search_sources[0])
            if normalized & {"cloud_type", "type"}:
                sources.append(definition.search_sources[1])
            return sources or [definition.search_sources[0]]
        return list(definition.search_sources[:1]) if family != DataFamily.SEVIRI else list(definition.search_sources)

    def _subtype_for_record(self, record: LiveProductRecord, requested_subtypes: list[str]) -> str | None:
        if record.family == DataFamily.CLOUD_MASK:
            if record.source.collection_id == LIVE_FAMILY_REGISTRY[DataFamily.CLOUD_MASK].search_sources[1].collection_id:
                return "cloud_type"
            return "cloud_mask"
        if record.family == DataFamily.CLOUD_TOP:
            return "cth"
        if record.family == DataFamily.SARAH3:
            return "sis"
        if record.family == DataFamily.SEVIRI:
            normalized = [item.lower().replace(" ", "_") for item in requested_subtypes if item]
            return normalized[0] if normalized and normalized[0] != "all" else "native_scene"
        normalized = [item.lower().replace(" ", "_") for item in requested_subtypes if item]
        return normalized[0] if normalized else None

    def _search_records_paginated(
        self,
        source,
        *,
        start: datetime,
        end: datetime,
        max_items: int,
    ) -> list[LiveProductRecord]:
        results: list[LiveProductRecord] = []
        start_index = 0
        while len(results) < max_items:
            payload = eumetsat_client.search_products(
                source.collection_id,
                dtstart=start.isoformat().replace("+00:00", "Z"),
                dtend=end.isoformat().replace("+00:00", "Z"),
                count=min(DOWNLOAD_PAGE_SIZE, max_items - len(results)),
                start_index=start_index,
            )
            features = payload.get("features", [])
            if not features:
                break
            page_records = [live_catalog_service._record_from_feature(feature, source) for feature in features]
            results.extend(page_records)
            if len(features) < DOWNLOAD_PAGE_SIZE:
                break
            start_index += len(features)
        return results[:max_items]

    def _family_enum(self, value: str | None) -> DataFamily | None:
        if not value:
            return None
        normalized = value.lower().strip()
        for family in DataFamily:
            if family.value == normalized:
                return family
        aliases = {
            "cloud_mask_type": DataFamily.CLOUD_MASK,
            "cth": DataFamily.CLOUD_TOP,
            "sarah": DataFamily.SARAH3,
        }
        return aliases.get(normalized)

    def _aggregate_payload_status(
        self,
        products: list[IncludedProduct],
        request: DownloadRequest,
    ) -> PayloadAccessStatus:
        if not products:
            return PayloadAccessStatus.RESTRICTED if request.include_payload_if_permitted else PayloadAccessStatus.METADATA_ONLY
        statuses = {item.payload_access_status for item in products}
        if request.include_payload_if_permitted:
            if PayloadAccessStatus.DOWNLOADABLE in statuses and statuses <= {PayloadAccessStatus.DOWNLOADABLE}:
                return PayloadAccessStatus.DOWNLOADABLE
            if PayloadAccessStatus.DOWNLOADABLE in statuses and len(statuses) > 1:
                return PayloadAccessStatus.RESTRICTED
            if PayloadAccessStatus.RESTRICTED in statuses:
                return PayloadAccessStatus.RESTRICTED
        return PayloadAccessStatus.METADATA_ONLY

    def _job_title(self, request: DownloadRequest, products: list[IncludedProduct]) -> str:
        if len(products) == 1:
            return products[0].title
        family = request.family or (products[0].family if products else "export")
        if request.date_from or request.date_to:
            return f"{family.replace('_', ' ').title()} range export"
        if request.latest_only:
            return f"Latest {family.replace('_', ' ').title()} export"
        return f"{family.replace('_', ' ').title()} package"

    def _package_filename(self, job: DownloadJob) -> str:
        family = job.family.replace("_", "-")
        timestamp = job.created_at.strftime("%Y%m%dT%H%M%SZ")
        return f"helios-{family}-export-{timestamp}.zip"

    def _output_for_file(
        self,
        job_id: str,
        path: Path,
        kind: DownloadKind,
        licence_state: PayloadAccessStatus,
    ) -> DownloadOutput:
        return DownloadOutput(
            id=path.stem,
            filename=path.name,
            content_type=self._content_type(path),
            size_bytes=path.stat().st_size,
            download_kind=kind,
            licence_state=licence_state,
            is_browser_download_ready=True,
            download_url=f"/api/v1/downloads/jobs/{job_id}/outputs/{path.stem}/download",
        )

    def _content_type(self, path: Path) -> str:
        suffix = path.suffix.lower()
        if suffix == ".json":
            return "application/json"
        if suffix == ".zip":
            return "application/zip"
        if suffix in {".xml"}:
            return "application/xml"
        if suffix in {".nc", ".nc4"}:
            return "application/x-netcdf"
        return "application/octet-stream"

    def _update_job(
        self,
        job_id: str,
        *,
        state: DownloadState | None = None,
        progress_percent: int | None = None,
        status_message: str | None = None,
        provenance_append: str | None = None,
        outputs: list[DownloadOutput] | None = None,
        download_url: str | None = None,
        filename: str | None = None,
        content_type: str | None = None,
        size_bytes: int | None = None,
        download_kind: DownloadKind | None = None,
        is_browser_download_ready: bool | None = None,
        destination_path: str | None = None,
        local_artifact_path: str | None = None,
    ) -> None:
        jobs = self._read()
        updated_jobs: list[DownloadJob] = []
        now = datetime.now(UTC)

        for job in jobs:
            if job.id != job_id:
                updated_jobs.append(job)
                continue

            provenance = list(job.provenance)
            if provenance_append:
                provenance.append(provenance_append)

            updated_jobs.append(
                job.model_copy(
                    update={
                        "state": state or job.state,
                        "progress_percent": progress_percent if progress_percent is not None else job.progress_percent,
                        "status_message": status_message or job.status_message,
                        "updated_at": now,
                        "provenance": provenance,
                        "outputs": outputs if outputs is not None else job.outputs,
                        "download_url": download_url if download_url is not None else job.download_url,
                        "filename": filename if filename is not None else job.filename,
                        "content_type": content_type if content_type is not None else job.content_type,
                        "size_bytes": size_bytes if size_bytes is not None else job.size_bytes,
                        "download_kind": download_kind if download_kind is not None else job.download_kind,
                        "is_browser_download_ready": (
                            is_browser_download_ready
                            if is_browser_download_ready is not None
                            else job.is_browser_download_ready
                        ),
                        "destination_path": destination_path if destination_path is not None else job.destination_path,
                        "local_artifact_path": (
                            local_artifact_path if local_artifact_path is not None else job.local_artifact_path
                        ),
                    }
                )
            )

        self._write(updated_jobs)

    def _read(self) -> list[DownloadJob]:
        with self._lock:
            raw = self._state_path.read_text(encoding="utf-8")
        try:
            items = json.loads(raw or "[]")
        except json.JSONDecodeError:
            with self._lock:
                self._state_path.write_text("[]", encoding="utf-8")
            items = []
        return [DownloadJob.model_validate(self._migrate_legacy_job(item)) for item in items]

    def _write(self, jobs: list[DownloadJob]) -> None:
        with self._lock:
            self._state_path.write_text(
                json.dumps([job.model_dump(mode="json") for job in jobs], indent=2),
                encoding="utf-8",
            )

    def _migrate_legacy_job(self, payload: dict[str, object]) -> dict[str, object]:
        migrated = dict(payload)
        state = migrated.get("state")
        if state == "complete":
            migrated["state"] = "stored"
        elif state == "running":
            migrated["state"] = "downloading"
        elif state == "queued":
            migrated["state"] = "queued"
        elif state == "blocked":
            migrated["state"] = "blocked"
        elif state not in {"stored", "downloading", "failed"}:
            migrated["state"] = "failed"
            migrated["status_message"] = migrated.get("status_message") or "Legacy job state could not be resumed."

        migrated.setdefault("product_id", None)
        migrated.setdefault("subtypes", [])
        migrated.setdefault("mode", migrated.get("mode"))
        migrated.setdefault("destination", migrated.get("destination", DownloadDestination.LOCAL.value))
        migrated.setdefault("payload_access_status", migrated.get("payload_access_status", PayloadAccessStatus.METADATA_ONLY.value))
        migrated.setdefault("licence_state", migrated.get("payload_access_status", PayloadAccessStatus.METADATA_ONLY.value))
        migrated.setdefault("provenance", migrated.get("provenance", []))
        migrated.setdefault("outputs", [])
        migrated.setdefault("included_products", [])
        migrated.setdefault("package_manifest", None)
        migrated.setdefault("download_url", None)
        migrated.setdefault("filename", None)
        migrated.setdefault("content_type", None)
        migrated.setdefault("size_bytes", None)
        migrated.setdefault("download_kind", None)
        migrated.setdefault("is_browser_download_ready", False)
        migrated.setdefault("date_from", None)
        migrated.setdefault("date_to", None)
        migrated.setdefault("scope", None)
        migrated.setdefault("site_id", None)
        migrated.setdefault("selected_coordinate", None)
        migrated.setdefault("destination_path", None)
        migrated.setdefault("local_artifact_path", migrated.get("local_artifact_path"))

        local_path_value = migrated.get("local_artifact_path")
        if local_path_value and not migrated["outputs"]:
            local_path = Path(str(local_path_value))
            if local_path.exists():
                output_kind = DownloadKind.METADATA if migrated.get("mode") == DownloadMode.METADATA.value else DownloadKind.PAYLOAD
                output = self._output_for_file(str(migrated.get("id")), local_path, output_kind, PayloadAccessStatus(migrated["licence_state"]))
                migrated["outputs"] = [output.model_dump(mode="json")]
                migrated["download_url"] = output.download_url
                migrated["filename"] = output.filename
                migrated["content_type"] = output.content_type
                migrated["size_bytes"] = output.size_bytes
                migrated["download_kind"] = output.download_kind.value
                migrated["is_browser_download_ready"] = True

        return migrated


download_service = DownloadService()
