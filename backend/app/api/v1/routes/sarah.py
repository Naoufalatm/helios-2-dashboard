from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Query
from fastapi.responses import Response

from app.schemas.source_pages import SarahMapResponse, SarahTimeseriesResponse
from app.services.source_page_service import source_page_service
from ._coordinates import coordinate_from_query

router = APIRouter(prefix="/sarah", tags=["sarah"])


@router.get("/map", response_model=SarahMapResponse)
def get_sarah_map(
    site_id: str | None = Query(default=None),
    site: str | None = Query(default=None),
    region_mode: str | None = Query(default=None),
    spatial_mode: str | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    latest: bool = Query(default=True),
    frame_timestamp: datetime | None = Query(default=None),
    time: datetime | None = Query(default=None),
    variable: str = Query(default="sis"),
    latitude: float | None = Query(default=None),
    longitude: float | None = Query(default=None),
):
    return source_page_service.get_sarah_map(
        site_id=site_id or site or "buttenwiesen",
        spatial_mode=region_mode or spatial_mode or "site",
        date_from=date_from,
        date_to=date_to,
        latest=latest,
        frame_timestamp=frame_timestamp or time,
        variable=variable,
        selected_coordinate=coordinate_from_query(latitude, longitude),
    )


@router.get("/map/preview/{product_id}")
def get_sarah_map_preview(
    product_id: str,
    site_id: str | None = Query(default=None),
    site: str | None = Query(default=None),
    region_mode: str | None = Query(default=None),
    spatial_mode: str | None = Query(default=None),
    timestamp: datetime = Query(...),
    latitude: float | None = Query(default=None),
    longitude: float | None = Query(default=None),
):
    content, media_type = source_page_service.get_sarah_map_preview(
        product_id=product_id,
        site_id=site_id or site or "buttenwiesen",
        spatial_mode=region_mode or spatial_mode or "site",
        timestamp=timestamp,
        selected_coordinate=coordinate_from_query(latitude, longitude),
    )
    return Response(content=content, media_type=media_type, headers={"Cache-Control": "public, max-age=300"})


@router.get("/timeseries", response_model=SarahTimeseriesResponse)
def get_sarah_timeseries(
    site_id: str | None = Query(default=None),
    site: str | None = Query(default=None),
    region_mode: str | None = Query(default=None),
    spatial_mode: str | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    start: datetime | None = Query(default=None),
    end: datetime | None = Query(default=None),
    selected_timestamp: datetime | None = Query(default=None),
    frame_timestamp: datetime | None = Query(default=None),
    time: datetime | None = Query(default=None),
    latest: bool | None = Query(default=None),
    variable: str = Query(default="sis"),
    latitude: float | None = Query(default=None),
    longitude: float | None = Query(default=None),
):
    return source_page_service.get_sarah_timeseries(
        site_id=site_id or site or "buttenwiesen",
        start=date_from or start,
        end=date_to or end,
        variable=variable,
        selected_timestamp=selected_timestamp or frame_timestamp or time,
        spatial_mode=region_mode or spatial_mode,
        latest_mode=latest,
        selected_coordinate=coordinate_from_query(latitude, longitude),
    )
