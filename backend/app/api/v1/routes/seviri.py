from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Query
from fastapi.responses import Response

from app.schemas.source_pages import SourceSequenceResponse
from app.services.source_page_service import source_page_service
from ._coordinates import coordinate_from_query

router = APIRouter(prefix="/seviri", tags=["seviri"])


@router.get("/sequence", response_model=SourceSequenceResponse)
def get_seviri_sequence(
    view_type: str = Query(default="natural"),
    scope: str = Query(default="germany"),
    count: int = Query(default=10, ge=4, le=24),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    time_of_day: str | None = Query(default=None),
    latest: bool = Query(default=True),
    end: datetime | None = Query(default=None),
    latitude: float | None = Query(default=None),
    longitude: float | None = Query(default=None),
):
    return source_page_service.get_seviri_sequence(
        view_type=view_type,
        scope=scope,
        count=count,
        date_from=date_from,
        date_to=date_to or end,
        time_of_day=time_of_day,
        latest=latest,
        selected_coordinate=coordinate_from_query(latitude, longitude),
    )


@router.get("/frame/{product_id}")
def get_seviri_frame(
    product_id: str,
    view_type: str = Query(default="natural"),
    scope: str = Query(default="germany"),
):
    content, media_type = source_page_service.get_seviri_frame(product_id=product_id, view_type=view_type, scope=scope)
    return Response(content=content, media_type=media_type, headers={"Cache-Control": "public, max-age=300"})
