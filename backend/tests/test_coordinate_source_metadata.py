from __future__ import annotations

import unittest
from contextlib import nullcontext
from datetime import UTC, datetime
from unittest.mock import patch

import numpy as np
import xarray as xr

from app.core.spatial import GermanyCoordinate, germany_point_view_bbox
from app.data.live_family_registry import LiveCollectionSource
from app.schemas.catalog import DataFamily
from app.services.live_catalog_service import LiveProductRecord
from app.services.source_page_service import source_page_service


class _DummyRenderer:
    def pipeline_id_for_scope(self, scope: str) -> str:
        return f"dummy-{scope}"


class CoordinateSourceMetadataTests(unittest.TestCase):
    def setUp(self) -> None:
        source_page_service._sarah_site_series_cache.clear()
        source_page_service._sarah_window_series_cache.clear()

    def _record(self, product_id: str, timestamp: datetime, family: DataFamily = DataFamily.SEVIRI) -> LiveProductRecord:
        source = LiveCollectionSource(collection_id="dummy", product_type="dummy")
        return LiveProductRecord(
            product_id=product_id,
            family=family,
            source=source,
            collection_title="Dummy collection",
            collection_rights=(),
            bbox=(5.5, 47.0, 15.5, 55.1),
            identifier=product_id,
            raw_title=product_id,
            sensing_start=timestamp,
            sensing_time=timestamp,
            publication_time=timestamp,
            product_type_code="dummy",
            product_size_bytes=1,
            download_url="https://example.invalid/payload",
            metadata_url=None,
            entry_links=(),
            feature={},
        )

    def test_sequence_response_echoes_coordinate_and_centers_germany_view(self) -> None:
        timestamp = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)
        coordinate = GermanyCoordinate(latitude=52.52, longitude=13.405)
        record = self._record("MSG-coordinate-test", timestamp)

        with (
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_resolve_window", return_value=type("Window", (), {
                "start": timestamp,
                "end": timestamp,
                "latest": True,
            })()),
            patch.object(source_page_service, "_sequence_records", return_value=([record], None)),
            patch.object(source_page_service, "_access_status", return_value="downloadable"),
            patch.dict("app.services.source_page_service.SEVIRI_RENDERERS", {"natural": _DummyRenderer()}, clear=False),
        ):
            response = source_page_service.get_seviri_sequence(
                view_type="natural",
                scope="germany",
                count=4,
                selected_coordinate=coordinate,
            )

        self.assertEqual(response.selected_coordinate.latitude, coordinate.latitude)
        self.assertEqual(response.selected_coordinate.longitude, coordinate.longitude)
        self.assertEqual(response.default_view_bbox, germany_point_view_bbox(coordinate))
        self.assertEqual(response.frames[0].selected_coordinate.label, coordinate.label)
        self.assertEqual(response.frames[0].default_view_bbox, germany_point_view_bbox(coordinate))

    def test_sarah_timeseries_uses_custom_coordinate_as_nearest_grid_cell(self) -> None:
        timestamp = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)
        coordinate = GermanyCoordinate(latitude=52.52, longitude=13.405)
        record = self._record("SISin2026040112000042310001I1MA", timestamp, DataFamily.SARAH3)
        dataset = xr.Dataset(
            {
                "sis": (
                    ("time", "lat", "lon"),
                    np.array([[[111.0, 222.0], [333.0, 444.0]]], dtype=np.float32),
                )
            },
            coords={
                "time": np.array(["2026-04-01T12:00:00"], dtype="datetime64[ns]"),
                "lat": np.array([52.49, 52.53], dtype=np.float32),
                "lon": np.array([13.39, 13.41], dtype=np.float32),
            },
        )

        with (
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_search_sarah_records", return_value=[record]),
            patch.object(source_page_service, "_open_sarah_dataset", return_value=nullcontext(dataset)),
        ):
            response = source_page_service.get_sarah_timeseries(
                site_id="buttenwiesen",
                start=datetime(2026, 4, 1, 11, 0, tzinfo=UTC),
                end=datetime(2026, 4, 1, 13, 0, tzinfo=UTC),
                selected_coordinate=coordinate,
            )

        self.assertEqual(response.selected_site, coordinate.site_id)
        self.assertEqual(response.selected_coordinate.label, coordinate.label)
        self.assertEqual(response.series_values, [444.0])
        self.assertEqual(response.site_presets[0].id, coordinate.site_id)


if __name__ == "__main__":
    unittest.main()
