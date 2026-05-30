from __future__ import annotations

import unittest

from fastapi import HTTPException

from app.api.v1.routes._coordinates import coordinate_from_query


class ApiCoordinateTests(unittest.TestCase):
    def test_coordinate_from_query_accepts_empty_pair(self) -> None:
        self.assertIsNone(coordinate_from_query(None, None))

    def test_coordinate_from_query_returns_coordinate(self) -> None:
        coordinate = coordinate_from_query(52.52, 13.405)

        self.assertEqual(coordinate.latitude, 52.52)
        self.assertEqual(coordinate.longitude, 13.405)

    def test_coordinate_from_query_raises_422_for_invalid_coordinate(self) -> None:
        with self.assertRaises(HTTPException) as raised:
            coordinate_from_query(52.52, 16.0)

        self.assertEqual(raised.exception.status_code, 422)
        self.assertIn("Germany range", str(raised.exception.detail))


if __name__ == "__main__":
    unittest.main()
