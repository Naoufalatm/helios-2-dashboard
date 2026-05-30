from __future__ import annotations

from fastapi import APIRouter

from app.services.catalog_service import catalog_service

router = APIRouter(prefix="/strategy", tags=["strategy"])


@router.get("/decision-matrix")
def decision_matrix():
    return catalog_service.decision_matrix()
