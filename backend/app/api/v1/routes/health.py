from __future__ import annotations

from fastapi import APIRouter

from app.services.catalog_service import catalog_service

router = APIRouter(tags=["health"])


@router.get("/health")
async def health():
    return await catalog_service.health()
