from __future__ import annotations

import logging
from datetime import datetime
from time import perf_counter

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from app.schemas.catalog import DataFamily
from app.schemas.source_pages import WorkbenchCompareResponse
from app.services.catalog_service import catalog_service
from app.services.source_page_service import source_page_service
from ._coordinates import coordinate_from_query

router = APIRouter(prefix="/products", tags=["products"])
logger = logging.getLogger(__name__)


@router.get("/workbench/default")
def get_default_workbench():
    return catalog_service.get_workbench()


@router.get("/workbench/compare", response_model=WorkbenchCompareResponse)
def get_workbench_compare(
    compare_mode: str = Query(default="cloud_mask"),
    scope: str = Query(default="germany"),
    raw_view_type: str = Query(default="natural"),
    anchor_timestamp: datetime = Query(...),
    anchor_product_id: str | None = Query(default=None),
    site_id: str | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    series_date_from: datetime | None = Query(default=None),
    series_date_to: datetime | None = Query(default=None),
    latitude: float | None = Query(default=None),
    longitude: float | None = Query(default=None),
):
    started = perf_counter()
    response = source_page_service.get_workbench_compare(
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
        selected_coordinate=coordinate_from_query(latitude, longitude),
    )
    logger.info(
        "workbench_compare_decision endpoint=primary compare_mode=%s anchor_product_id=%s match_type=%s generation_backend=%s latency_ms=%d",
        compare_mode,
        anchor_product_id or "auto",
        response.match_type,
        response.generation_backend or "none",
        int(round((perf_counter() - started) * 1000)),
    )
    return response


@router.get("/workbench/compare/benchmark", response_model=WorkbenchCompareResponse)
def get_workbench_compare_benchmark(
    compare_mode: str = Query(default="sarah3"),
    scope: str = Query(default="germany"),
    raw_view_type: str = Query(default="natural"),
    anchor_timestamp: datetime = Query(...),
    anchor_product_id: str | None = Query(default=None),
    site_id: str | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    series_date_from: datetime | None = Query(default=None),
    series_date_to: datetime | None = Query(default=None),
    latitude: float | None = Query(default=None),
    longitude: float | None = Query(default=None),
):
    started = perf_counter()
    response = source_page_service.get_workbench_compare_benchmark(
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
        selected_coordinate=coordinate_from_query(latitude, longitude),
    )
    logger.info(
        "workbench_compare_decision endpoint=benchmark compare_mode=%s anchor_product_id=%s match_type=%s generation_backend=%s latency_ms=%d",
        compare_mode,
        anchor_product_id or "auto",
        response.match_type,
        response.generation_backend or "none",
        int(round((perf_counter() - started) * 1000)),
    )
    return response


@router.get("/workbench/inferred-preview")
def get_workbench_inferred_preview(
    compare_mode: str = Query(default="cloud_mask"),
    anchor_product_id: str = Query(...),
    anchor_timestamp: datetime = Query(...),
    scope: str = Query(default="germany"),
    raw_view_type: str = Query(default="natural"),
    site_id: str | None = Query(default=None),
    latitude: float | None = Query(default=None),
    longitude: float | None = Query(default=None),
):
    content, media_type = source_page_service.get_workbench_inferred_preview(
        compare_mode=compare_mode,
        anchor_product_id=anchor_product_id,
        anchor_timestamp=anchor_timestamp,
        scope=scope,
        raw_view_type=raw_view_type,
        site_id=site_id,
        selected_coordinate=coordinate_from_query(latitude, longitude),
    )
    return Response(content=content, media_type=media_type, headers={"Cache-Control": "public, max-age=300"})


@router.get("/{product_id}")
def get_product(product_id: str):
    try:
        return catalog_service.get_product(product_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Product not found") from exc


@router.get("/{product_id}/preview")
def get_product_preview(
    product_id: str,
    family: DataFamily = Query(default=DataFamily.SEVIRI),
    frame: int = Query(default=0, ge=0, le=7),
):
    try:
        content, media_type = catalog_service.get_preview(product_id, family=family, frame=frame)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Product not found") from exc

    return Response(content=content, media_type=media_type, headers={"Cache-Control": "public, max-age=300"})


@router.get("/{product_id}/timeline")
def get_product_timeline(product_id: str):
    try:
        return catalog_service.get_product(product_id).timeline_frames
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Product not found") from exc
