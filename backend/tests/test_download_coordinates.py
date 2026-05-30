from __future__ import annotations

import unittest

from pydantic import ValidationError

from app.schemas.downloads import DownloadRequest


class DownloadCoordinateTests(unittest.TestCase):
    def test_download_request_accepts_coordinate_pair(self) -> None:
        request = DownloadRequest(family="seviri", latitude=52.52, longitude=13.405)

        self.assertEqual(request.latitude, 52.52)
        self.assertEqual(request.longitude, 13.405)

    def test_download_request_rejects_partial_coordinate(self) -> None:
        with self.assertRaises(ValidationError) as raised:
            DownloadRequest(family="seviri", latitude=52.52)

        self.assertIn("Both latitude and longitude", str(raised.exception))

    def test_download_request_rejects_coordinate_outside_germany_range(self) -> None:
        with self.assertRaises(ValidationError) as raised:
            DownloadRequest(family="seviri", latitude=52.52, longitude=16.0)

        self.assertIn("Germany range", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
