from __future__ import annotations

import math
from dataclasses import dataclass

VALIDATED_GERMANY_RENDER_BBOX: tuple[float, float, float, float] = (5.5, 47.0, 15.5, 55.1)
VALIDATED_GERMANY_RENDER_BBOX_LABEL = "5.5E to 15.5E / 47.0N to 55.1N"

EUROPE_CONTEXT_BBOX: tuple[float, float, float, float] = (-12.0, 34.0, 33.0, 63.0)
EUROPE_CONTEXT_BBOX_LABEL = "12.0W to 33.0E / 34.0N to 63.0N"

# Used only for broader Germany-centered context products such as regional SARAH map views.
BROADER_GERMANY_CONTEXT_BBOX: tuple[float, float, float, float] = (1.0, 44.0, 19.0, 57.0)

GERMANY_COORDINATE_RANGE_LABEL = "longitude 5.5 to 15.5 and latitude 47.0 to 55.1"


@dataclass(frozen=True)
class GermanyCoordinate:
    latitude: float
    longitude: float

    @property
    def label(self) -> str:
        return f"{self.latitude:.4f}N, {self.longitude:.4f}E"

    @property
    def cache_key(self) -> str:
        return f"{self.latitude:.4f}:{self.longitude:.4f}"

    @property
    def site_id(self) -> str:
        lat_text = f"{self.latitude:.4f}".replace(".", "_").replace("-", "m")
        lon_text = f"{self.longitude:.4f}".replace(".", "_").replace("-", "m")
        return f"custom-{lat_text}-{lon_text}"


def validate_germany_coordinate(
    latitude: float | int | str | None,
    longitude: float | int | str | None,
) -> GermanyCoordinate | None:
    if latitude is None and longitude is None:
        return None
    if latitude is None or longitude is None:
        raise ValueError("Both latitude and longitude are required for a custom Germany coordinate.")

    try:
        parsed_latitude = float(latitude)
        parsed_longitude = float(longitude)
    except (TypeError, ValueError) as exc:
        raise ValueError("Latitude and longitude must be numeric decimal degrees.") from exc

    if not math.isfinite(parsed_latitude) or not math.isfinite(parsed_longitude):
        raise ValueError("Latitude and longitude must be finite numeric values.")

    lon_min, lat_min, lon_max, lat_max = VALIDATED_GERMANY_RENDER_BBOX
    if not (lat_min <= parsed_latitude <= lat_max and lon_min <= parsed_longitude <= lon_max):
        raise ValueError(f"Coordinate must stay inside Germany range: {GERMANY_COORDINATE_RANGE_LABEL}.")

    return GermanyCoordinate(latitude=parsed_latitude, longitude=parsed_longitude)


def point_centered_bbox(
    coordinate: GermanyCoordinate,
    *,
    half_lon_span: float,
    half_lat_span: float,
    bounds: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    lon_min, lat_min, lon_max, lat_max = bounds
    width = min(max(half_lon_span * 2.0, 1e-6), lon_max - lon_min)
    height = min(max(half_lat_span * 2.0, 1e-6), lat_max - lat_min)
    left = coordinate.longitude - (width / 2.0)
    bottom = coordinate.latitude - (height / 2.0)
    left = min(max(left, lon_min), lon_max - width)
    bottom = min(max(bottom, lat_min), lat_max - height)
    return (left, bottom, left + width, bottom + height)


def germany_point_view_bbox(coordinate: GermanyCoordinate) -> tuple[float, float, float, float]:
    return point_centered_bbox(
        coordinate,
        half_lon_span=1.5,
        half_lat_span=1.2,
        bounds=VALIDATED_GERMANY_RENDER_BBOX,
    )


def coordinate_site_context_bbox(coordinate: GermanyCoordinate) -> tuple[float, float, float, float]:
    return point_centered_bbox(
        coordinate,
        half_lon_span=3.0,
        half_lat_span=2.5,
        bounds=EUROPE_CONTEXT_BBOX,
    )
