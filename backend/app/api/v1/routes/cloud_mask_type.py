from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Query
from fastapi.responses import Response

from app.schemas.source_pages import SourceSequenceResponse
from app.services.source_page_service import source_page_service
from ._coordinates import coordinate_from_query

router = APIRouter(prefix="/cloud-mask-type", tags=["cloud-mask-type"])


@router.get("/sequence", response_model=SourceSequenceResponse)
def get_cloud_mask_type_sequence(
    mode: str | None = Query(default=None),
    product_mode: str | None = Query(default=None),
    scope: str = Query(default="germany"),
    count: int = Query(default=10, ge=4, le=24),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    latest: bool = Query(default=True),
    end: datetime | None = Query(default=None),
    latitude: float | None = Query(default=None),
    longitude: float | None = Query(default=None),
):
    return source_page_service.get_cloud_mask_type_sequence(
        product_mode=mode or product_mode or "mask",
        scope=scope,
        count=count,
        date_from=date_from,
        date_to=date_to or end,
        latest=latest,
        selected_coordinate=coordinate_from_query(latitude, longitude),
    )


@router.get("/frame/{product_id}")
def get_cloud_mask_type_frame(
    product_id: str,
    mode: str | None = Query(default=None),
    product_mode: str | None = Query(default=None),
    scope: str = Query(default="germany"),
):
    content, media_type = source_page_service.get_cloud_mask_type_frame(
        product_id=product_id,
        product_mode=mode or product_mode or "mask",
        scope=scope,
    )
    return Response(content=content, media_type=media_type, headers={"Cache-Control": "public, max-age=300"})
