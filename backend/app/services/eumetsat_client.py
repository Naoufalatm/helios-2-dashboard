from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from app.core.config import settings
from app.schemas.catalog import PayloadAccessStatus
from app.services.eumetsat_auth_service import eumetsat_auth_service


class EumetsatClient:
    def __init__(self) -> None:
        self._access_cache: dict[str, PayloadAccessStatus] = {}

    @property
    def browse_base_url(self) -> str:
        return "https://api.eumetsat.int/data/browse/1.0.0"

    def search_products(
        self,
        collection_id: str,
        *,
        dtstart: str | None = None,
        dtend: str | None = None,
        count: int = 10,
        start_index: int = 0,
        product_id: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "pi": collection_id,
            "format": "json",
            "c": count,
        }
        if start_index:
            params["si"] = start_index
        if dtstart:
            params["dtstart"] = dtstart
        if dtend:
            params["dtend"] = dtend
        if product_id:
            params["id"] = product_id

        response = httpx.get(
            settings.helios_data_store_base_url,
            params=params,
            headers={"Accept": "application/json"},
            timeout=settings.live_request_timeout_seconds,
        )
        response.raise_for_status()
        return response.json()

    def fetch_collection_detail(self, collection_id: str) -> dict[str, Any]:
        url = f"{self.browse_base_url}/collections/{quote(collection_id, safe='')}"
        response = httpx.get(
            url,
            params={"format": "json"},
            headers={"Accept": "application/json"},
            timeout=settings.live_request_timeout_seconds,
        )
        response.raise_for_status()
        return response.json()

    def fetch_metadata_json(self, metadata_url: str) -> dict[str, Any]:
        response = httpx.get(
            metadata_url,
            headers={"Accept": "application/json"},
            timeout=settings.live_request_timeout_seconds,
        )
        response.raise_for_status()
        return response.json()

    def check_download_access(self, download_url: str, cache_key: str) -> PayloadAccessStatus:
        if cache_key in self._access_cache:
            return self._access_cache[cache_key]

        token = eumetsat_auth_service.get_access_token()
        try:
            response = httpx.get(
                download_url,
                headers={"Authorization": f"Bearer {token}", "Range": "bytes=0-0"},
                timeout=settings.live_request_timeout_seconds,
                follow_redirects=True,
            )
            if response.status_code in {200, 206}:
                status = PayloadAccessStatus.DOWNLOADABLE
            elif response.status_code in {401, 403}:
                status = PayloadAccessStatus.RESTRICTED
            else:
                status = PayloadAccessStatus.METADATA_ONLY
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in {401, 403}:
                status = PayloadAccessStatus.RESTRICTED
            else:
                status = PayloadAccessStatus.METADATA_ONLY
        except httpx.HTTPError:
            status = PayloadAccessStatus.METADATA_ONLY

        self._access_cache[cache_key] = status
        return status

    def download_to_path(self, source_url: str, destination: Path) -> Path:
        destination.parent.mkdir(parents=True, exist_ok=True)
        token = eumetsat_auth_service.get_access_token()
        with httpx.stream(
            "GET",
            source_url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=None,
            follow_redirects=True,
        ) as response:
            response.raise_for_status()
            with destination.open("wb") as handle:
                for chunk in response.iter_bytes():
                    handle.write(chunk)
        return destination

    def fetch_wms_preview(
        self,
        *,
        layer: str,
        time_value: str,
        bbox: tuple[float, float, float, float],
        width: int = 960,
        height: int = 540,
    ) -> bytes:
        response = httpx.get(
            settings.helios_eumetview_wms_url,
            params={
                "service": "WMS",
                "request": "GetMap",
                "version": "1.1.1",
                "layers": layer,
                "styles": "",
                "srs": "EPSG:4326",
                "bbox": ",".join(str(value) for value in bbox),
                "width": width,
                "height": height,
                "format": "image/png",
                "transparent": "true",
                "time": time_value,
            },
            timeout=settings.live_request_timeout_seconds,
        )
        response.raise_for_status()
        return response.content


eumetsat_client = EumetsatClient()
