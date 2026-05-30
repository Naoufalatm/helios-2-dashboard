from __future__ import annotations

import unittest

from app.core.spatial import (
    VALIDATED_GERMANY_RENDER_BBOX,
    germany_point_view_bbox,
    validate_germany_coordinate,
)


class SpatialCoordinateTests(unittest.TestCase):
    def test_validate_coordinate_accepts_germany_point(self) -> None:
        coordinate = validate_germany_coordinate("52.52", "13.405")

        self.assertIsNotNone(coordinate)
        self.assertEqual(coordinate.latitude, 52.52)
        self.assertEqual(coordinate.longitude, 13.405)
        self.assertEqual(coordinate.cache_key, "52.5200:13.4050")

    def test_validate_coordinate_requires_latitude_and_longitude_together(self) -> None:
        with self.assertRaisesRegex(ValueError, "Both latitude and longitude"):
            validate_germany_coordinate(52.52, None)

    def test_validate_coordinate_rejects_out_of_range_values(self) -> None:
        with self.assertRaisesRegex(ValueError, "Germany range"):
            validate_germany_coordinate(52.52, 16.0)

    def test_point_view_bbox_stays_inside_validated_germany_bounds(self) -> None:
        coordinate = validate_germany_coordinate(55.1, 15.5)
        self.assertIsNotNone(coordinate)

        bbox = germany_point_view_bbox(coordinate)
        lon_min, lat_min, lon_max, lat_max = bbox
        bounds_lon_min, bounds_lat_min, bounds_lon_max, bounds_lat_max = VALIDATED_GERMANY_RENDER_BBOX

        self.assertGreaterEqual(lon_min, bounds_lon_min)
        self.assertGreaterEqual(lat_min, bounds_lat_min)
        self.assertLessEqual(lon_max, bounds_lon_max)
        self.assertLessEqual(lat_max, bounds_lat_max)
        self.assertAlmostEqual(lon_max - lon_min, 3.0)
        self.assertAlmostEqual(lat_max - lat_min, 2.4)


if __name__ == "__main__":
    unittest.main()
