from __future__ import annotations

from pydantic import BaseModel


class SelectedCoordinate(BaseModel):
    latitude: float
    longitude: float
    label: str = "Custom coordinate"
