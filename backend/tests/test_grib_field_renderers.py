from __future__ import annotations

import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import numpy as np
import xarray as xr

from app.data.live_family_registry import LiveCollectionSource
from app.schemas.catalog import DataFamily
from app.services.grib_field_renderers import CloudMaskGribRenderer, CthGribRenderer
from app.services.live_catalog_service import LiveProductRecord


class GribFieldRendererFallbackTests(unittest.TestCase):
    def _record(self, product_id: str, family: DataFamily, collection_id: str) -> LiveProductRecord:
        timestamp = datetime(2026, 4, 7, 8, 15, tzinfo=UTC)
        source = LiveCollectionSource(collection_id=collection_id, product_type="dummy")
        return LiveProductRecord(
            product_id=product_id,
            family=family,
            source=source,
            collection_title="Dummy collection",
            collection_rights=(),
            bbox=(-70.0, -70.0, 70.0, 70.0),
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

    def _cloud_mask_dataset(self) -> xr.Dataset:
        latitude = np.array(
            [
                [35.0, 35.0, 35.0, 35.0],
                [45.0, 45.0, 45.0, 45.0],
                [55.0, 55.0, 55.0, 55.0],
                [65.0, 65.0, 65.0, 65.0],
            ],
            dtype=np.float32,
        )
        longitude = np.array(
            [
                [-15.0, 0.0, 10.0, 35.0],
                [-15.0, 0.0, 10.0, 35.0],
                [-15.0, 0.0, 10.0, 35.0],
                [-15.0, 0.0, 10.0, 35.0],
            ],
            dtype=np.float32,
        )
        values = np.array(
            [
                [3.0, 0.0, 1.0, 3.0],
                [3.0, 2.0, 2.0, 3.0],
                [3.0, 2.0, 2.0, 3.0],
                [3.0, 3.0, 3.0, 3.0],
            ],
            dtype=np.float32,
        )
        return xr.Dataset(
            {
                "p260537": ("values", values.reshape(-1)),
            },
            coords={
                "latitude": ("values", latitude.reshape(-1)),
                "longitude": ("values", longitude.reshape(-1)),
                "time": np.array(["2026-04-07T08:15:00"], dtype="datetime64[ns]"),
            },
        )

    def _cth_dataset(self) -> xr.Dataset:
        latitude = np.array(
            [
                [35.0, 35.0, 35.0, 35.0],
                [45.0, 45.0, 45.0, 45.0],
                [55.0, 55.0, 55.0, 55.0],
                [65.0, 65.0, 65.0, 65.0],
            ],
            dtype=np.float32,
        )
        longitude = np.array(
            [
                [-15.0, 0.0, 10.0, 35.0],
                [-15.0, 0.0, 10.0, 35.0],
                [-15.0, 0.0, 10.0, 35.0],
                [-15.0, 0.0, 10.0, 35.0],
            ],
            dtype=np.float32,
        )
        values = np.array(
            [
                [np.nan, 1000.0, 1500.0, np.nan],
                [np.nan, 3000.0, 8000.0, np.nan],
                [np.nan, np.nan, 9000.0, np.nan],
                [np.nan, np.nan, np.nan, np.nan],
            ],
            dtype=np.float32,
        )
        quality = np.array(
            [
                [np.nan, 0.0, 0.0, np.nan],
                [np.nan, 0.0, 1.0, np.nan],
                [np.nan, np.nan, 0.0, np.nan],
                [np.nan, np.nan, np.nan, np.nan],
            ],
            dtype=np.float32,
        )
        return xr.Dataset(
            {
                "ctoph": ("values", values.reshape(-1)),
                "ctophqi": ("values", quality.reshape(-1)),
            },
            coords={
                "latitude": ("values", latitude.reshape(-1)),
                "longitude": ("values", longitude.reshape(-1)),
                "time": np.array(["2026-04-07T08:15:00"], dtype="datetime64[ns]"),
            },
        )

    def test_cloud_mask_renderer_falls_back_to_cfgrib_when_native_grib_driver_is_missing(self) -> None:
        renderer = CloudMaskGribRenderer()
        record = self._record("MSG-clm", DataFamily.CLOUD_MASK, "EO:EUM:DAT:MSG:CLM")

        with (
            patch.object(renderer, "_supports_rasterio_grib", return_value=False),
            patch.object(renderer, "_grib_path", return_value=Path("dummy.grb")),
            patch.object(renderer, "_open_cfgrib_dataset", side_effect=lambda _path: self._cloud_mask_dataset()),
        ):
            rendered = renderer.render_image(record, scope="germany")
            summary = renderer.summarize(record, scope="germany")

        self.assertEqual(rendered.size, (2, 3))
        self.assertEqual(rendered.getpixel((0, 0)), (32, 72, 110, 255))
        self.assertEqual(summary.dominant_class_label, "Cloud")
        self.assertAlmostEqual(summary.cloud_fraction, 4 / 6, places=3)

    def test_cth_renderer_falls_back_to_cfgrib_when_native_grib_driver_is_missing(self) -> None:
        renderer = CthGribRenderer()
        record = self._record("MSG-cth", DataFamily.CLOUD_TOP, "EO:EUM:DAT:MSG:CTH")

        with (
            patch.object(renderer, "_supports_rasterio_grib", return_value=False),
            patch.object(renderer, "_grib_path", return_value=Path("dummy.grb")),
            patch.object(renderer, "_open_cfgrib_dataset", side_effect=lambda _path: self._cth_dataset()),
        ):
            rendered = renderer.render_image(record, scope="germany")
            summary = renderer.summarize(record, scope="germany")

        self.assertEqual(rendered.size, (2, 3))
        self.assertEqual(rendered.getpixel((1, 1))[3], 210)
        self.assertEqual(summary.min_m, 1000.0)
        self.assertEqual(summary.max_m, 9000.0)
        self.assertAlmostEqual(summary.low_fraction, 0.4, places=3)
        self.assertAlmostEqual(summary.mid_fraction, 0.2, places=3)
        self.assertAlmostEqual(summary.high_fraction, 0.4, places=3)

    def test_cth_renderer_normalizes_live_germany_frames_to_a_large_opaque_canvas(self) -> None:
        renderer = CthGribRenderer()
        record = self._record("MSG-cth-wide", DataFamily.CLOUD_TOP, "EO:EUM:DAT:MSG:CTH")
        values = np.full((198, 421), 4200.0, dtype=np.float32)
        values[:24, :24] = np.nan
        quality = np.zeros_like(values)

        with patch.object(renderer, "_cth_values", return_value=(values, quality)):
            rendered = renderer.render_image(record, scope="germany")

        self.assertEqual(rendered.size[0], 1264)
        self.assertGreaterEqual(rendered.size[1], 590)
        self.assertEqual(rendered.getpixel((0, 0))[3], 255)
        self.assertEqual(rendered.getbbox(), (0, 0, rendered.size[0], rendered.size[1]))


if __name__ == "__main__":
    unittest.main()
