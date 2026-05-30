from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

import httpx

from app.core.config import settings
from app.data.helios_catalog import COLLECTIONS, DECISION_MATRIX
from app.data.helios_products import PRODUCT_DETAILS, PRODUCTS
from app.data.helios_workbench import WORKBENCH
from app.schemas.catalog import (
    DataFamily,
    HealthResponse,
    KeepStatus,
    PayloadAccessStatus,
    ProductDetail,
    ProductSummary,
    SearchInsight,
    SearchResponse,
    WorkbenchBundle,
)
from app.schemas.downloads import DownloadMode
from app.services.eumetsat_auth_service import eumetsat_auth_service
from app.services.live_catalog_service import DownloadDescriptor, live_catalog_service


class CatalogService:
    def __init__(self) -> None:
        self.products = PRODUCTS

    def list_collections(self):
        if settings.catalog_mode == "live":
            return live_catalog_service.list_collections()
        return COLLECTIONS

    def decision_matrix(self):
        return DECISION_MATRIX

    def get_product(self, product_id: str) -> ProductDetail:
        if settings.catalog_mode == "live":
            return live_catalog_service.get_product(product_id)

        if settings.catalog_mode == "proxy" and settings.proxy_product_detail_url:
            return self._proxy_get_product(product_id)

        product = PRODUCT_DETAILS.get(product_id)
        if not product:
            raise KeyError(product_id)
        return product

    def get_download_descriptor(self, product_id: str, mode: DownloadMode) -> DownloadDescriptor:
        if settings.catalog_mode == "live":
            return live_catalog_service.get_download_descriptor(product_id, mode)

        product = self.get_product(product_id)
        if mode == DownloadMode.METADATA:
            return DownloadDescriptor(
                file_name=f"{product.id}.json",
                access_status=PayloadAccessStatus.DOWNLOADABLE,
                metadata_payload=product.model_dump(mode="json"),
                note="Metadata export generated from the normalized product detail.",
            )

        return DownloadDescriptor(
            file_name=f"{product.id}.json",
            access_status=product.payload_access_status,
            metadata_payload=product.model_dump(mode="json"),
            note=product.licensing_note,
        )

    def search(
        self,
        query: str | None,
        families: list[str] | None,
        availability: str | None,
        keep_status: str | None,
        roi: str | None,
    ) -> SearchResponse:
        if settings.catalog_mode == "live":
            return live_catalog_service.search(query, families, availability, keep_status, roi)

        if settings.catalog_mode == "proxy":
            proxied = self._proxy_search(query)
            if proxied is not None:
                return proxied

        results: Iterable[ProductSummary] = self.products

        if query:
            normalized_query = query.lower()
            results = [
                product
                for product in results
                if normalized_query in product.title.lower()
                or normalized_query in product.interpretation_summary.lower()
                or normalized_query in product.source_collection.lower()
            ]

        if families:
            family_set = {family.lower() for family in families}
            results = [product for product in results if product.data_family.value in family_set]

        if availability:
            results = [product for product in results if product.payload_access_status.value == availability]

        if keep_status:
            results = [product for product in results if product.keep_status.value == keep_status]

        if roi and roi.lower() == "germany":
            results = [product for product in results if product.germany_supported]

        result_list = sorted(results, key=lambda product: product.sensing_time, reverse=True)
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
                coverage_note="All curated version-1 families cover Germany or support Germany-centered subsetting.",
            ),
            results=result_list,
        )

    def get_workbench(self) -> WorkbenchBundle:
        if settings.catalog_mode == "live":
            return live_catalog_service.get_workbench()
        return WORKBENCH

    def get_preview(self, product_id: str, family: DataFamily | None = None, frame: int = 0) -> tuple[bytes, str]:
        if settings.catalog_mode == "live":
            return live_catalog_service.get_preview(product_id, family=family, frame=frame)

        product = self.get_product(product_id)
        preview_family = family or product.data_family
        return self._preview_svg(product_id, preview_family, frame).encode("utf-8"), "image/svg+xml"

    async def health(self) -> HealthResponse:
        proxy_configured = bool(settings.proxy_health_url or settings.proxy_search_url)
        search_status = "demo-ready"
        live_mode_configured = settings.catalog_mode == "live"
        token_status = "not_checked"
        upstream_reachable = False
        preview_ready = False
        storage_ready = False
        preview_generation = "inline-svg"

        if settings.catalog_mode == "proxy" and settings.proxy_health_url:
            try:
                async with httpx.AsyncClient(timeout=settings.proxy_timeout_seconds) as client:
                    response = await client.get(settings.proxy_health_url)
                    response.raise_for_status()
                search_status = "proxy-ok"
            except httpx.HTTPError:
                search_status = "proxy-unreachable"

        if settings.catalog_mode == "live":
            preview_generation = "eumetview-wms+server-fallback"
            token_status = eumetsat_auth_service.token_status()
            live_mode_configured = eumetsat_auth_service.is_configured() and bool(
                settings.helios_data_store_base_url and settings.helios_eumetview_wms_url
            )

            try:
                eumetsat_auth_service.get_access_token()
                token_status = "ok"
            except Exception:
                token_status = "error"

            try:
                live_catalog_service.search(
                    query=None,
                    families=[DataFamily.SEVIRI.value],
                    availability=None,
                    keep_status=KeepStatus.CORE.value,
                    roi="germany",
                )
                upstream_reachable = True
            except Exception:
                upstream_reachable = False

            try:
                async with httpx.AsyncClient(timeout=settings.live_request_timeout_seconds) as client:
                    response = await client.get(
                        settings.helios_eumetview_wms_url,
                        params={"service": "WMS", "request": "GetCapabilities"},
                    )
                    response.raise_for_status()
                preview_ready = True
            except httpx.HTTPError:
                preview_ready = False

            try:
                settings.artifact_root.mkdir(parents=True, exist_ok=True)
                storage_ready = settings.artifact_root.exists()
            except OSError:
                storage_ready = False

            if token_status == "ok" and upstream_reachable:
                search_status = "live-ok"
            elif token_status == "error":
                search_status = "live-token-error"
            else:
                search_status = "live-upstream-error"

        return HealthResponse(
            app_name=settings.app_name,
            mode=settings.catalog_mode,
            server_time=datetime.now(UTC),
            proxy_configured=proxy_configured,
            preview_generation=preview_generation,
            search_status=search_status,
            environment_loaded=True,
            live_mode_configured=live_mode_configured,
            token_status=token_status,
            upstream_reachable=upstream_reachable,
            preview_ready=preview_ready,
            storage_ready=storage_ready,
        )

    def _proxy_search(self, query: str | None) -> SearchResponse | None:
        if settings.catalog_mode != "proxy" or not settings.proxy_search_url:
            return None

        params = {"q": query} if query else None
        response = httpx.get(settings.proxy_search_url, params=params, timeout=settings.proxy_timeout_seconds)
        response.raise_for_status()
        payload = response.json()

        if "results" in payload:
            return SearchResponse.model_validate(payload)

        raw_items = payload.get("features", payload.get("items", []))
        normalized = [self._normalize_proxy_item(item) for item in raw_items]
        latest_timestamp = max((item.sensing_time for item in normalized), default=None)
        return SearchResponse(
            query=query,
            filters_applied={"proxy": settings.proxy_search_url},
            insight=SearchInsight(
                result_count=len(normalized),
                latest_timestamp=latest_timestamp,
                germany_ready_count=sum(1 for item in normalized if item.germany_supported),
                restricted_count=sum(
                    1 for item in normalized if item.payload_access_status != PayloadAccessStatus.DOWNLOADABLE
                ),
                coverage_note="Proxy response normalized into the Helios product contract.",
            ),
            results=normalized,
        )

    def _proxy_get_product(self, product_id: str) -> ProductDetail:
        if not settings.proxy_product_detail_url:
            raise KeyError(product_id)

        detail_url = settings.proxy_product_detail_url.format(product_id=product_id)
        response = httpx.get(detail_url, timeout=settings.proxy_timeout_seconds)
        response.raise_for_status()
        payload = response.json()
        return ProductDetail.model_validate(payload)

    def _preview_svg(self, product_id: str, family: DataFamily, frame: int) -> str:
        primary, secondary, accent = self._safe_color(family)
        cloud_blobs = []
        for idx in range(6):
            offset = (frame * 18) + (idx * 46)
            cx = 90 + (offset % 460)
            cy = 80 + ((offset * 2) % 220)
            radius = 42 + (idx * 7)
            opacity = 0.18 + (idx * 0.08)
            cloud_blobs.append(
                f"<circle cx='{cx}' cy='{cy}' r='{radius}' fill='{accent}' opacity='{opacity:.2f}' />"
            )

        if family == DataFamily.CLOUD_MASK:
            overlay = """
              <rect x='64' y='86' width='170' height='120' rx='26' fill='#8dc18c' opacity='0.62' />
              <rect x='236' y='52' width='220' height='152' rx='32' fill='#d5f4b7' opacity='0.54' />
              <rect x='180' y='164' width='198' height='92' rx='28' fill='#6b9b52' opacity='0.72' />
            """
        elif family == DataFamily.CLOUD_TOP:
            overlay = """
              <path d='M70 210 C130 120, 235 60, 328 100 S470 220, 518 140' stroke='#ffd5c6' stroke-width='18' fill='none' opacity='0.72' />
              <path d='M60 236 C150 140, 264 96, 366 144 S492 244, 544 182' stroke='#ff9868' stroke-width='22' fill='none' opacity='0.52' />
            """
        elif family == DataFamily.SARAH3:
            overlay = """
              <path d='M54 232 L126 196 L188 168 L264 184 L336 214 L412 236 L492 244 L546 220' fill='none' stroke='#ffe08a' stroke-width='8' stroke-linecap='round' />
              <path d='M54 232 L126 196 L188 168 L264 184 L336 214 L412 236 L492 244 L546 220 L546 310 L54 310 Z' fill='url(#chartFill)' opacity='0.65' />
            """
        else:
            overlay = """
              <path d='M42 220 C128 110, 218 96, 324 136 S520 204, 560 152' stroke='#d5f7ff' stroke-width='28' fill='none' opacity='0.42' />
              <path d='M24 260 C112 164, 228 150, 334 188 S492 260, 574 220' stroke='#f0fbff' stroke-width='20' fill='none' opacity='0.32' />
            """

        return f"""
        <svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 600 320' role='img' aria-label='{product_id} preview'>
          <defs>
            <linearGradient id='bg' x1='0%' x2='100%' y1='0%' y2='100%'>
              <stop offset='0%' stop-color='{primary}' />
              <stop offset='100%' stop-color='{secondary}' />
            </linearGradient>
            <linearGradient id='chartFill' x1='0%' x2='0%' y1='0%' y2='100%'>
              <stop offset='0%' stop-color='#fff2bc' stop-opacity='0.92' />
              <stop offset='100%' stop-color='#fff2bc' stop-opacity='0.05' />
            </linearGradient>
          </defs>
          <rect width='600' height='320' rx='32' fill='url(#bg)' />
          <rect x='22' y='22' width='556' height='276' rx='26' fill='rgba(255,255,255,0.06)' stroke='rgba(255,255,255,0.14)' />
          {''.join(cloud_blobs)}
          {overlay}
          <text x='36' y='52' fill='rgba(255,255,255,0.84)' font-size='16' font-family='system-ui'>Helios quicklook</text>
          <text x='36' y='80' fill='white' font-size='26' font-family='system-ui' font-weight='700'>{family.value.replace('_', ' ').title()}</text>
          <text x='36' y='286' fill='rgba(255,255,255,0.78)' font-size='15' font-family='system-ui'>Frame {frame + 1} · Germany-ready ROI context</text>
        </svg>
        """.strip()

    def _safe_color(self, family: DataFamily) -> tuple[str, str, str]:
        palettes = {
            DataFamily.SEVIRI: ("#0d2230", "#2a7080", "#eef6fb"),
            DataFamily.CLOUD_MASK: ("#12261c", "#4f8c63", "#d9f0d8"),
            DataFamily.CLOUD_TOP: ("#231914", "#c96b42", "#fde7dd"),
            DataFamily.SARAH3: ("#2b210f", "#d69b30", "#fff3d3"),
        }
        return palettes.get(family, ("#102030", "#46758a", "#eef4f7"))

    def _normalize_proxy_item(self, item: dict[str, Any]) -> ProductSummary:
        properties = item.get("properties", item)
        product_id = properties.get("id") or properties.get("product_id") or "proxy-product"
        family = self._infer_family(properties)
        title = properties.get("title") or properties.get("name") or product_id
        sensing = self._parse_dt(properties.get("sensing_time") or properties.get("startTime")) or datetime.now(UTC)
        publication = self._parse_dt(properties.get("publication_time") or properties.get("updated")) or sensing
        access = properties.get("payload_access_status") or "metadata_only"
        bbox = tuple(properties.get("bbox", settings.germany_bbox))

        return ProductSummary(
            id=product_id,
            title=title,
            data_family=family,
            product_type=properties.get("product_type", "External product"),
            source_collection=properties.get("source_collection", properties.get("collection", "proxy")),
            sensing_time=sensing,
            publication_time=publication,
            bbox=bbox,  # type: ignore[arg-type]
            germany_supported=properties.get("germany_supported", True),
            germany_coverage_note=properties.get(
                "germany_coverage_note",
                "Proxy result assumed to support Germany unless stated otherwise.",
            ),
            file_format=properties.get("file_format", "External"),
            payload_access_status=PayloadAccessStatus(access),
            preview_url=properties.get("preview_url", ""),
            download_job_endpoint="/api/v1/downloads/jobs",
            interpretation_summary=properties.get(
                "interpretation_summary",
                "Normalized from upstream proxy metadata.",
            ),
            model_role=properties.get("model_role", "raw_input"),
            keep_status=properties.get("keep_status", "core"),
            resolution=properties.get("resolution", "Unknown"),
            time_coverage=properties.get("time_coverage", "Unknown"),
            spatial_coverage=properties.get("spatial_coverage", "Unknown"),
            licensing_note=properties.get(
                "licensing_note",
                "Proxy did not provide a detailed licence note; inspect the upstream metadata.",
            ),
            why_selected=properties.get("why_selected", "Provided by upstream proxy."),
            why_not_others=properties.get("why_not_others", "Not specified by upstream proxy."),
        )

    def _infer_family(self, item: dict[str, Any]) -> DataFamily:
        source = " ".join(
            filter(
                None,
                [
                    str(item.get("title", "")),
                    str(item.get("collection", "")),
                    str(item.get("source_collection", "")),
                    str(item.get("product_type", "")),
                ],
            )
        ).lower()
        if "sarah" in source:
            return DataFamily.SARAH3
        if "mask" in source or "cloud type" in source:
            return DataFamily.CLOUD_MASK
        if "top" in source or "ctth" in source or "claas" in source:
            return DataFamily.CLOUD_TOP
        return DataFamily.SEVIRI

    def _parse_dt(self, value: Any) -> datetime | None:
        if not value or not isinstance(value, str):
            return None
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None


catalog_service = CatalogService()
