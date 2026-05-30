from __future__ import annotations

from fastapi import APIRouter, Query

from app.schemas.catalog import SearchResponse
from app.services.catalog_service import catalog_service

router = APIRouter(prefix="/catalog", tags=["catalog"])


@router.get("/collections")
def list_collections():
    return catalog_service.list_collections()


@router.get("/search", response_model=SearchResponse)
def search_catalog(
    q: str | None = Query(default=None),
    family: list[str] | None = Query(default=None),
    availability: str | None = Query(default=None),
    keep_status: str | None = Query(default=None),
    roi: str | None = Query(default="germany"),
):
    return catalog_service.search(q, family, availability, keep_status, roi)
