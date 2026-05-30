from __future__ import annotations

from fastapi import HTTPException

from app.core.spatial import GermanyCoordinate, validate_germany_coordinate


def coordinate_from_query(
    latitude: float | None,
    longitude: float | None,
) -> GermanyCoordinate | None:
    try:
        return validate_germany_coordinate(latitude, longitude)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
