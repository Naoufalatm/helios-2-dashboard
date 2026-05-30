from __future__ import annotations

import io
import os
import unittest
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import xarray as xr
from PIL import Image

from app.core.config import settings
from app.core.spatial import (
    BROADER_GERMANY_CONTEXT_BBOX,
    EUROPE_CONTEXT_BBOX,
    VALIDATED_GERMANY_RENDER_BBOX,
    VALIDATED_GERMANY_RENDER_BBOX_LABEL,
)
from app.data.helios_catalog import GERMANY_BBOX
from app.data.live_family_registry import LiveCollectionSource
from app.schemas.catalog import DataFamily
from app.schemas.source_pages import (
    AvailabilityNote,
    AvailabilityState,
    SarahMapResponse,
    SarahTimeseriesPoint,
    SarahTimeseriesResponse,
    SourceInterpretation,
    ViewerLegendItem,
    ViewerStat,
)
from app.services.grib_field_renderers import CloudMaskSummary, CthSummary
from app.services.live_catalog_service import LiveProductRecord
from app.services.seviri_renderers import SeviriHRVRenderer, SeviriIRRenderer, _validated_germany_bbox
from app.services.cache_recovery import ManagedArtifactCache
from app.services.source_page_service import (
    SEVIRI_FULL_DISK_SOURCE,
    SEVIRI_RSS_SOURCE,
    _AlignedRecord,
    _InferredCompareContext,
    _ResolvedWindow,
    source_page_service,
)


class _DummyRenderer:
    def __init__(self, prefix: str) -> None:
        self.prefix = prefix

    def pipeline_id_for_scope(self, scope: str) -> str:
        return f"{self.prefix}-{scope}"


class SourcePageServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        source_page_service._sarah_site_series_cache.clear()
        source_page_service._sarah_window_series_cache.clear()

    def _record(
        self,
        product_id: str,
        timestamp: datetime,
        collection_id: str = "dummy",
        bbox: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
    ) -> LiveProductRecord:
        source = LiveCollectionSource(collection_id=collection_id, product_type="dummy")
        return LiveProductRecord(
            product_id=product_id,
            family=DataFamily.SEVIRI,
            source=source,
            collection_title="Dummy collection",
            collection_rights=(),
            bbox=bbox,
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

    def _inferred_context(
        self,
        *,
        compare_mode: str,
        anchor_record: LiveProductRecord,
        anchor_timestamp: datetime,
        scope: str,
        preview_url: str,
        note: str,
        units: str | None,
        field_name: str,
        render_type: str,
        color_scale_name: str,
        generation_method: str,
        generation_backend: str = "fast_proxy",
        generation_latency_ms: int = 18,
        model_confidence: float = 0.74,
        model_version: str = "seviri-multitask-baseline-v0",
        legend: list[ViewerLegendItem] | None = None,
        stats: list[ViewerStat] | None = None,
    ) -> tuple[bytes, _InferredCompareContext]:
        preview = io.BytesIO()
        Image.new("RGBA", (32, 32), (255, 255, 255, 255)).save(preview, format="PNG")
        inferred_frame = source_page_service._build_inferred_frame(
            compare_mode=compare_mode,
            anchor_record=anchor_record,
            anchor_timestamp=anchor_timestamp,
            scope=scope,
            preview_url=preview_url,
            note=note,
            units=units,
            field_name=field_name,
            render_type=render_type,
            color_scale_name=color_scale_name,
        )
        return (
            preview.getvalue(),
            _InferredCompareContext(
                preview_url=preview_url,
                preview_content=preview.getvalue(),
                frame=inferred_frame,
                legend=legend or [],
                stats=stats or [],
                summary="Derived comparison",
                provenance_note="Inferred fallback used.",
                availability=AvailabilityNote(state=AvailabilityState.LIMITED, title="Inferred", body="Inferred"),
                generation_method=generation_method,
                generation_backend=generation_backend,
                generation_latency_ms=generation_latency_ms,
                model_confidence=model_confidence,
                model_version=model_version,
                units=units,
            ),
        )

    def _sarah_dataset(self) -> xr.Dataset:
        return xr.Dataset(
            {
                "sis": (
                    ("time", "lat", "lon"),
                    np.array(
                        [
                            [[120.0, 150.0], [180.0, 210.0]],
                            [[320.0, 350.0], [380.0, 410.0]],
                        ],
                        dtype=np.float32,
                    ),
                )
            },
            coords={
                "time": np.array(["2026-04-01T12:00:00", "2026-04-01T12:30:00"], dtype="datetime64[ns]"),
                "lat": np.array([48.55, 48.65], dtype=np.float32),
                "lon": np.array([10.65, 10.75], dtype=np.float32),
            },
        )

    def test_seviri_view_and_scope_choose_validated_collection_and_pipeline(self) -> None:
        timestamp = datetime(2026, 4, 3, 20, 0, tzinfo=UTC)
        record = self._record("MSG-test", timestamp)
        window = _ResolvedWindow(start=timestamp, end=timestamp, latest=True)
        combinations = [
            ("ir", "germany", "EO:EUM:DAT:MSG:MSG15-RSS", "ir-renderer-germany"),
            ("ir", "globe", "EO:EUM:DAT:MSG:HRSEVIRI", "ir-renderer-globe"),
            ("wv", "germany", "EO:EUM:DAT:MSG:MSG15-RSS", "wv-renderer-germany"),
            ("wv", "globe", "EO:EUM:DAT:MSG:HRSEVIRI", "wv-renderer-globe"),
            ("natural", "germany", "EO:EUM:DAT:MSG:MSG15-RSS", "natural-renderer-germany"),
            ("natural", "globe", "EO:EUM:DAT:MSG:HRSEVIRI", "natural-renderer-globe"),
            ("hrv", "germany", "EO:EUM:DAT:MSG:MSG15-RSS", "hrv-renderer-germany"),
            ("hrv", "globe", "EO:EUM:DAT:MSG:HRSEVIRI", "hrv-renderer-globe"),
        ]

        with (
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_resolve_window", return_value=window),
            patch.object(source_page_service, "_sequence_records", return_value=([record], None)),
            patch.object(source_page_service, "_access_status", return_value="downloadable"),
        ):
            for view_type, scope, expected_collection, expected_pipeline in combinations:
                renderer = _DummyRenderer(f"{view_type}-renderer")
                with self.subTest(view_type=view_type, scope=scope):
                    with patch.dict(
                        "app.services.source_page_service.SEVIRI_RENDERERS",
                        {view_type: renderer},
                        clear=False,
                    ):
                        response = source_page_service.get_seviri_sequence(
                            view_type=view_type,
                            scope=scope,
                            count=4,
                            latest=True,
                        )
                    self.assertEqual(response.frames[0].source_collection_id, expected_collection)
                    self.assertEqual(response.frames[0].render_pipeline_id, expected_pipeline)

    def test_seviri_germany_sequence_falls_back_to_full_disk_when_rss_is_stale(self) -> None:
        timestamp = datetime(2026, 4, 22, 7, 12, tzinfo=UTC)
        record = self._record("MSG-full-disk", timestamp, SEVIRI_FULL_DISK_SOURCE.collection_id)
        window = _ResolvedWindow(start=timestamp, end=timestamp, latest=True)

        with (
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_resolve_window", return_value=window),
            patch.object(
                source_page_service,
                "_sequence_records",
                side_effect=[
                    ([], None),
                    ([record], "Fallback sampling note"),
                ],
            ),
            patch.object(source_page_service, "_access_status", return_value="downloadable"),
            patch.dict(
                "app.services.source_page_service.SEVIRI_RENDERERS",
                {"natural": _DummyRenderer("natural-renderer")},
                clear=False,
            ),
        ):
            response = source_page_service.get_seviri_sequence(
                view_type="natural",
                scope="germany",
                count=4,
                latest=True,
            )

        self.assertEqual(response.availability_state, AvailabilityState.LIMITED)
        self.assertTrue(response.frames)
        self.assertEqual(response.frames[0].source_collection_id, SEVIRI_FULL_DISK_SOURCE.collection_id)
        self.assertEqual(response.cadence_label, "Germany playback via full-disc fallback")
        self.assertEqual(response.coverage_label, "Germany crop from Meteosat full-disc view")
        self.assertIn("full-disc", response.availability_reason or "")
        self.assertIn("full-disc HRSEVIRI collection", response.support_note or "")
        self.assertIn("MSG15-RSS", response.quiet_note or "")

    def test_sarah_latest_map_defaults_to_daylight_peak_time(self) -> None:
        record_time = datetime(2026, 4, 1, 0, 0, tzinfo=UTC)
        record = self._record("SISin2026040100000042310001I1MA", record_time)
        dataset = xr.Dataset(
            {
                "sis": (
                    ("time", "lat", "lon"),
                    np.array(
                        [
                            [[0.0, 0.0], [0.0, 0.0]],
                            [[520.0, 610.0], [640.0, 700.0]],
                            [[0.0, 0.0], [0.0, 0.0]],
                        ],
                        dtype=np.float32,
                    ),
                )
            },
            coords={
                "time": np.array(
                    ["2026-04-01T00:00:00", "2026-04-01T12:00:00", "2026-04-01T23:30:00"],
                    dtype="datetime64[ns]",
                ),
                "lat": np.array([48.55, 48.65], dtype=np.float32),
                "lon": np.array([10.65, 10.75], dtype=np.float32),
            },
        )

        with (
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_search_sarah_records", return_value=[record]),
            patch.object(source_page_service, "_open_sarah_dataset", return_value=nullcontext(dataset)),
        ):
            response = source_page_service.get_sarah_map(
                site_id="buttenwiesen",
                spatial_mode="site",
                latest=True,
            )

        self.assertEqual(response.label_timestamp_utc, datetime(2026, 4, 1, 12, 0, tzinfo=UTC))
        self.assertEqual(response.selected_timestamp_utc, response.product_timestamp_utc)
        self.assertIn("daylight SIS timestep", response.quiet_note or "")

    def test_sarah_map_accepts_globe_mode(self) -> None:
        record_time = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)
        record = self._record("SISin2026040112000042310001I1MA", record_time)
        dataset = xr.Dataset(
            {
                "sis": (
                    ("time", "lat", "lon"),
                    np.array([[[120.0, 240.0], [360.0, 480.0]]], dtype=np.float32),
                )
            },
            coords={
                "time": np.array(["2026-04-01T12:00:00"], dtype="datetime64[ns]"),
                "lat": np.array([-40.0, 48.6], dtype=np.float64),
                "lon": np.array([-20.0, 10.7], dtype=np.float64),
            },
        )

        with (
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_search_sarah_records", return_value=[record]),
            patch.object(source_page_service, "_open_sarah_dataset", return_value=nullcontext(dataset)),
        ):
            response = source_page_service.get_sarah_map(
                site_id="buttenwiesen",
                spatial_mode="globe",
                latest=True,
            )

        self.assertEqual(response.region_mode, "globe")
        self.assertEqual(response.spatial_mode, "globe")
        self.assertEqual(response.label_timestamp_utc, datetime(2026, 4, 1, 12, 0, tzinfo=UTC))
        self.assertEqual(response.preview_bbox, (-20.0, -40.0, 10.7, 48.6))
        self.assertIsNone(response.default_view_bbox)
        self.assertIsNone(response.max_view_bbox)
        self.assertFalse(response.zoom_enabled)

    def test_ensure_sarah_nc_path_replaces_invalid_cached_dataset(self) -> None:
        record_time = datetime(2026, 4, 9, 0, 0, tzinfo=UTC)
        record = self._record("SISin2026040900000042310001I1MA", record_time)

        with TemporaryDirectory() as tempdir:
            artifact_root = Path(tempdir)
            cache_root = artifact_root / "sarah-cache"
            cache_root.mkdir(parents=True, exist_ok=True)
            dataset_path = cache_root / "SISin2026040900000042310001I1MA.nc"
            dataset_path.write_bytes(b"broken-sarah-cache")

            def _download(_source_url: str, destination: Path) -> Path:
                self._sarah_dataset().to_netcdf(destination)
                return destination

            with (
                patch.object(settings, "artifact_root", artifact_root),
                patch("app.services.source_page_service.eumetsat_client.download_to_path", side_effect=_download) as download_mock,
            ):
                resolved = source_page_service._ensure_sarah_nc_path(record)
                resolved_size = resolved.stat().st_size

        self.assertEqual(resolved.name, dataset_path.name)
        self.assertGreater(resolved_size, len(b"broken-sarah-cache"))
        download_mock.assert_called_once()

    def test_search_sarah_records_falls_back_to_valid_cache_when_live_search_times_out(self) -> None:
        with TemporaryDirectory() as tempdir:
            artifact_root = Path(tempdir)
            cache_root = artifact_root / "sarah-cache"
            cache_root.mkdir(parents=True, exist_ok=True)
            dataset_path = cache_root / "SISin2026040900000042310001I1MA.nc"
            self._sarah_dataset().to_netcdf(dataset_path)

            with (
                patch.object(settings, "artifact_root", artifact_root),
                patch(
                    "app.services.source_page_service.live_catalog_service._search_records",
                    side_effect=RuntimeError("catalog timeout"),
                ),
            ):
                records = source_page_service._search_sarah_records(
                    datetime(2026, 4, 8, 0, 0, tzinfo=UTC),
                    datetime(2026, 4, 10, 0, 0, tzinfo=UTC),
                )

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].product_id, "SISin2026040900000042310001I1MA")
        self.assertEqual(records[0].family, DataFamily.SARAH3)

    def test_prune_sarah_cache_removes_invalid_and_keeps_newest_valid_files(self) -> None:
        with TemporaryDirectory() as tempdir:
            cache_root = Path(tempdir)
            invalid_path = cache_root / "invalid.nc"
            invalid_path.write_bytes(b"invalid")
            os.utime(invalid_path, (1, 1))
            created_paths: list[Path] = []
            for index in range(10):
                path = cache_root / f"valid-{index:02d}.nc"
                path.write_bytes(f"valid-{index}".encode("ascii"))
                timestamp = 100 + index
                os.utime(path, (timestamp, timestamp))
                created_paths.append(path)

            def _validate(path: Path) -> None:
                if path == invalid_path:
                    raise RuntimeError("corrupt")

            with (
                patch.object(source_page_service, "_validate_sarah_dataset_path", side_effect=_validate),
                patch.object(ManagedArtifactCache, "disk_free_bytes", return_value=0),
            ):
                source_page_service._prune_sarah_cache(cache_root)

            remaining = {path.name for path in cache_root.glob("*.nc")}

        self.assertNotIn("invalid.nc", remaining)
        self.assertEqual(len(remaining), 7)
        self.assertNotIn("valid-00.nc", remaining)
        self.assertNotIn("valid-01.nc", remaining)
        self.assertNotIn("valid-02.nc", remaining)
        self.assertIn("valid-09.nc", remaining)
        self.assertIn("valid-08.nc", remaining)

    def test_sarah_map_returns_limited_response_when_dataset_open_fails(self) -> None:
        record_time = datetime(2026, 4, 9, 0, 0, tzinfo=UTC)
        record = self._record("SISin2026040900000042310001I1MA", record_time)

        with (
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_search_sarah_records", return_value=[record]),
            patch.object(source_page_service, "_open_sarah_dataset", side_effect=RuntimeError("corrupt netcdf")),
        ):
            response = source_page_service.get_sarah_map(
                site_id="buttenwiesen",
                spatial_mode="site",
                latest=True,
            )

        self.assertEqual(response.availability.state, AvailabilityState.LIMITED)
        self.assertEqual(response.product_id, record.product_id)
        self.assertEqual(response.preview_url, response.map_frame_url)
        self.assertTrue(response.preview_url)
        self.assertEqual(response.stats[2].value, "n/a")
        self.assertFalse(response.time_options)

    def test_seviri_frame_uses_cached_render_when_live_resolve_fails(self) -> None:
        class _CachedRenderer(_DummyRenderer):
            def render_cached_product(self, product_id: str, *, scope: str) -> bytes:
                return b"png-bytes"

        with (
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch("app.services.source_page_service.live_catalog_service._resolve_product", side_effect=RuntimeError("timeout")),
            patch.dict(
                "app.services.source_page_service.SEVIRI_RENDERERS",
                {"natural": _CachedRenderer("unused")},
                clear=False,
            ),
            patch.object(
                source_page_service,
                "_store_binary",
                side_effect=lambda key, content, media_type: (content, media_type),
            ),
        ):
            content, media_type = source_page_service.get_seviri_frame(
                product_id="MSG-test",
                view_type="natural",
                scope="germany",
            )

        self.assertEqual(media_type, "image/png")
        self.assertEqual(content, b"png-bytes")

    def test_cloud_mask_frame_uses_cached_grib_when_live_resolve_fails(self) -> None:
        image = Image.new("RGBA", (4, 4), (12, 34, 56, 255))
        with (
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch("app.services.source_page_service.live_catalog_service._resolve_product", side_effect=RuntimeError("timeout")),
            patch.object(
                source_page_service,
                "_store_binary",
                side_effect=lambda key, content, media_type: (content, media_type),
            ),
            patch(
                "app.services.source_page_service.CLOUD_MASK_GRIB_RENDERER.render_cached_product",
                return_value=image,
            ),
        ):
            content, media_type = source_page_service.get_cloud_mask_type_frame(
                product_id="MSG-clm",
                product_mode="mask",
                scope="germany",
            )

        self.assertEqual(media_type, "image/png")
        self.assertTrue(content.startswith(b"\x89PNG"))

    def test_cth_frame_uses_cached_grib_when_live_resolve_fails(self) -> None:
        image = Image.new("RGBA", (4, 4), (12, 34, 56, 255))
        with (
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch("app.services.source_page_service.live_catalog_service._resolve_product", side_effect=RuntimeError("timeout")),
            patch.object(
                source_page_service,
                "_store_binary",
                side_effect=lambda key, content, media_type: (content, media_type),
            ),
            patch(
                "app.services.source_page_service.CTH_GRIB_RENDERER.render_cached_product",
                return_value=image,
            ),
        ):
            content, media_type = source_page_service.get_cth_frame(
                product_id="MSG-cth",
                scope="germany",
            )

        self.assertEqual(media_type, "image/png")
        self.assertTrue(content.startswith(b"\x89PNG"))

    def test_sarah_map_preview_uses_cached_record_when_live_resolve_fails(self) -> None:
        record_time = datetime(2026, 4, 9, 0, 0, tzinfo=UTC)

        with TemporaryDirectory() as tempdir:
            artifact_root = Path(tempdir)
            cache_root = artifact_root / "sarah-cache"
            cache_root.mkdir(parents=True, exist_ok=True)
            dataset_path = cache_root / "SISin2026040900000042310001I1MA.nc"
            self._sarah_dataset().to_netcdf(dataset_path)

            with (
                patch("app.services.source_page_service.settings.catalog_mode", "live"),
                patch.object(settings, "artifact_root", artifact_root),
                patch(
                    "app.services.source_page_service.live_catalog_service._resolve_product",
                    side_effect=RuntimeError("catalog timeout"),
                ),
            ):
                content, media_type = source_page_service.get_sarah_map_preview(
                    product_id="SISin2026040900000042310001I1MA",
                    spatial_mode="site",
                    site_id="buttenwiesen",
                    timestamp=record_time,
                )

        self.assertEqual(media_type, "image/png")
        self.assertTrue(content.startswith(b"\x89PNG"))

    def test_render_sarah_map_germany_does_not_draw_bbox_outline(self) -> None:
        record_time = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)
        record = self._record("SISin2026040112000042310001I1MA", record_time)
        dataset = xr.Dataset(
            {
                "sis": (
                    ("time", "lat", "lon"),
                    np.array([[[120.0, 240.0], [360.0, 480.0]]], dtype=np.float32),
                )
            },
            coords={
                "time": np.array(["2026-04-01T12:00:00"], dtype="datetime64[ns]"),
                "lat": np.array([48.55, 48.65], dtype=np.float32),
                "lon": np.array([10.65, 10.75], dtype=np.float32),
            },
        )

        with (
            patch.object(source_page_service, "_open_sarah_dataset", return_value=nullcontext(dataset)),
            patch.object(source_page_service, "_draw_bbox_outline") as outline_mock,
        ):
            payload = source_page_service._render_sarah_map(
                record,
                spatial_mode="germany",
                site_id="buttenwiesen",
                timestamp=record_time,
            )

        self.assertTrue(payload.startswith(b"\x89PNG"))
        outline_mock.assert_not_called()

    def test_render_sarah_map_site_keeps_site_marker(self) -> None:
        record_time = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)
        record = self._record("SISin2026040112000042310001I1MA", record_time)
        dataset = xr.Dataset(
            {
                "sis": (
                    ("time", "lat", "lon"),
                    np.array([[[120.0, 240.0], [360.0, 480.0]]], dtype=np.float32),
                )
            },
            coords={
                "time": np.array(["2026-04-01T12:00:00"], dtype="datetime64[ns]"),
                "lat": np.array([48.55, 48.65], dtype=np.float32),
                "lon": np.array([10.65, 10.75], dtype=np.float32),
            },
        )

        with (
            patch.object(source_page_service, "_open_sarah_dataset", return_value=nullcontext(dataset)),
            patch.object(source_page_service, "_draw_marker") as marker_mock,
        ):
            payload = source_page_service._render_sarah_map(
                record,
                spatial_mode="site",
                site_id="buttenwiesen",
                timestamp=record_time,
            )

        self.assertTrue(payload.startswith(b"\x89PNG"))
        marker_mock.assert_called_once()

    def test_workbench_inferred_preview_returns_placeholder_when_generation_fails(self) -> None:
        with (
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_resolve_anchor_seviri_record", side_effect=RuntimeError("bad anchor")),
        ):
            content, media_type = source_page_service.get_workbench_inferred_preview(
                compare_mode="cloud_mask",
                anchor_product_id="MSG-anchor",
                anchor_timestamp=datetime(2026, 4, 1, 12, 0, tzinfo=UTC),
                scope="germany",
                raw_view_type="natural",
            )

        self.assertEqual(media_type, "image/svg+xml")
        self.assertIn(b"Workbench preview unavailable", content)

    def test_sarah_timeseries_tracks_selected_timestamp(self) -> None:
        record_time = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)
        record = self._record("SISin2026040112000042310001I1MA", record_time)
        dataset = xr.Dataset(
            {
                "sis": (
                    ("time", "lat", "lon"),
                    np.array(
                        [
                            [[120.0, 150.0], [180.0, 210.0]],
                            [[320.0, 350.0], [380.0, 410.0]],
                        ],
                        dtype=np.float32,
                    ),
                )
            },
            coords={
                "time": np.array(["2026-04-01T12:00:00", "2026-04-01T12:30:00"], dtype="datetime64[ns]"),
                "lat": np.array([48.55, 48.65], dtype=np.float32),
                "lon": np.array([10.65, 10.75], dtype=np.float32),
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
                selected_timestamp=datetime(2026, 4, 1, 12, 10, tzinfo=UTC),
            )

        self.assertEqual(response.selected_timestamp_utc, datetime(2026, 4, 1, 12, 10, tzinfo=UTC))
        self.assertEqual(response.product_timestamp_utc, datetime(2026, 4, 1, 12, 0, tzinfo=UTC))
        self.assertEqual(response.selected_series_timestamp_utc, datetime(2026, 4, 1, 12, 0, tzinfo=UTC))
        self.assertEqual(response.series_values, [point.value for point in response.series])
        self.assertEqual(response.match_type, "nearest")
        self.assertEqual(response.match_offset_minutes, 10)

    def test_sarah_timeseries_concatenates_deduplicates_and_caches_multi_file_windows(self) -> None:
        start = datetime(2026, 4, 1, 11, 0, tzinfo=UTC)
        end = datetime(2026, 4, 1, 13, 0, tzinfo=UTC)
        record_a = self._record("SISin2026040100000042310001I1MA", datetime(2026, 4, 1, 0, 0, tzinfo=UTC))
        record_b = self._record("SISin2026040112000042310001I1MA", datetime(2026, 4, 1, 12, 0, tzinfo=UTC))
        dataset_a = xr.Dataset(
            {
                "sis": (
                    ("time", "lat", "lon"),
                    np.array(
                        [
                            [[120.0]],
                            [[200.0]],
                        ],
                        dtype=np.float32,
                    ),
                )
            },
            coords={
                "time": np.array(["2026-04-01T11:30:00", "2026-04-01T12:00:00"], dtype="datetime64[ns]"),
                "lat": np.array([48.60], dtype=np.float32),
                "lon": np.array([10.72], dtype=np.float32),
            },
        )
        dataset_b = xr.Dataset(
            {
                "sis": (
                    ("time", "lat", "lon"),
                    np.array(
                        [
                            [[250.0]],
                            [[320.0]],
                        ],
                        dtype=np.float32,
                    ),
                )
            },
            coords={
                "time": np.array(["2026-04-01T12:00:00", "2026-04-01T12:30:00"], dtype="datetime64[ns]"),
                "lat": np.array([48.60], dtype=np.float32),
                "lon": np.array([10.72], dtype=np.float32),
            },
        )

        def _open_dataset(record: LiveProductRecord):
            return nullcontext(dataset_a if record.product_id == record_a.product_id else dataset_b)

        with (
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_search_sarah_records", return_value=[record_a, record_b]) as search_mock,
            patch.object(source_page_service, "_open_sarah_dataset", side_effect=_open_dataset) as open_mock,
        ):
            first = source_page_service.get_sarah_timeseries(
                site_id="buttenwiesen",
                start=start,
                end=end,
                selected_timestamp=datetime(2026, 4, 1, 12, 10, tzinfo=UTC),
                spatial_mode="germany",
            )
            second = source_page_service.get_sarah_timeseries(
                site_id="buttenwiesen",
                start=start,
                end=end,
                selected_timestamp=datetime(2026, 4, 1, 12, 10, tzinfo=UTC),
                spatial_mode="germany",
            )

        self.assertEqual([point.timestamp for point in first.series], [
            datetime(2026, 4, 1, 11, 30, tzinfo=UTC),
            datetime(2026, 4, 1, 12, 0, tzinfo=UTC),
            datetime(2026, 4, 1, 12, 30, tzinfo=UTC),
        ])
        self.assertEqual(first.series_values, [120.0, 250.0, 320.0])
        self.assertEqual(second.series_values, first.series_values)
        self.assertEqual(search_mock.call_count, 1)
        self.assertEqual(open_mock.call_count, 2)

    def test_sarah_timeseries_skips_bad_record_and_keeps_valid_points(self) -> None:
        start = datetime(2026, 4, 1, 11, 0, tzinfo=UTC)
        end = datetime(2026, 4, 1, 13, 0, tzinfo=UTC)
        bad_record = self._record("SISin2026040100000042310001I1MA", datetime(2026, 4, 1, 0, 0, tzinfo=UTC))
        good_record = self._record("SISin2026040112000042310001I1MA", datetime(2026, 4, 1, 12, 0, tzinfo=UTC))
        dataset = xr.Dataset(
            {
                "sis": (
                    ("time", "lat", "lon"),
                    np.array(
                        [
                            [[120.0]],
                            [[320.0]],
                        ],
                        dtype=np.float32,
                    ),
                )
            },
            coords={
                "time": np.array(["2026-04-01T12:00:00", "2026-04-01T12:30:00"], dtype="datetime64[ns]"),
                "lat": np.array([48.60], dtype=np.float32),
                "lon": np.array([10.72], dtype=np.float32),
            },
        )

        def _open_dataset(record: LiveProductRecord):
            if record.product_id == bad_record.product_id:
                raise RuntimeError("broken cache")
            return nullcontext(dataset)

        with (
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_search_sarah_records", return_value=[bad_record, good_record]),
            patch.object(source_page_service, "_open_sarah_dataset", side_effect=_open_dataset),
        ):
            response = source_page_service.get_sarah_timeseries(
                site_id="buttenwiesen",
                start=start,
                end=end,
                selected_timestamp=datetime(2026, 4, 1, 12, 10, tzinfo=UTC),
            )

        self.assertEqual(response.availability.state, AvailabilityState.READY)
        self.assertEqual(response.series_values, [120.0, 320.0])
        self.assertEqual(response.selected_series_timestamp_utc, datetime(2026, 4, 1, 12, 0, tzinfo=UTC))

    def test_workbench_compare_returns_aligned_cloud_mask_contract(self) -> None:
        anchor_time = datetime(2026, 4, 3, 20, 0, tzinfo=UTC)
        compared_time = datetime(2026, 4, 3, 20, 15, tzinfo=UTC)
        anchor_record = self._record("MSG-anchor", anchor_time, "EO:EUM:DAT:MSG:MSG15-RSS")
        compared_record = self._record("MSG-clm", compared_time, "EO:EUM:DAT:MSG:CLM")
        _, inferred = self._inferred_context(
            compare_mode="cloud_mask",
            anchor_record=anchor_record,
            anchor_timestamp=anchor_time,
            scope="germany",
            preview_url="/api/v1/products/workbench/inferred-preview?compare_mode=cloud_mask",
            note="Inferred test frame",
            units=None,
            field_name="inferred_cloud_mask",
            render_type="heuristic_cloud_mask",
            color_scale_name="inferred-cloud-mask",
            generation_method="seviri_multitask_model_cloud_mask",
            legend=[
                ViewerLegendItem(label="Predicted clearer scene", color="#20486e", description="Generated clearer class."),
                ViewerLegendItem(label="Predicted cloud field", color="#e6f1f8", description="Generated cloud class."),
            ],
            stats=[
                ViewerStat(label="Derived cloud share", value="63%"),
                ViewerStat(label="Derived clearer share", value="37%"),
            ],
        )

        with (
            patch.dict(
                "app.services.source_page_service.SEVIRI_RENDERERS",
                {"ir": _DummyRenderer("ir-renderer")},
                clear=False,
            ),
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_resolve_anchor_seviri_record", return_value=anchor_record),
            patch.object(
                source_page_service,
                "_resolve_aligned_record",
                return_value=_AlignedRecord(
                    record=compared_record,
                    timestamp=compared_time,
                    match_type="nearest",
                    match_offset_minutes=15,
                    nearest_match_reason="Nearest available EO:EUM:DAT:MSG:CLM frame 15 minute(s) away.",
                ),
            ),
            patch(
                "app.services.source_page_service.CLOUD_MASK_GRIB_RENDERER.summarize",
                return_value=CloudMaskSummary(
                    cloud_fraction=0.55,
                    clear_land_fraction=0.25,
                    clear_water_fraction=0.20,
                    no_data_fraction=0.0,
                    dominant_class_label="Cloud",
                ),
            ),
            patch.object(source_page_service, "get_cloud_mask_type_frame", return_value=(b"png", "image/png")),
            patch.object(
                source_page_service,
                "_infer_compare_artifacts",
                return_value=(inferred.preview_content, inferred),
            ),
            patch.object(source_page_service, "_access_status", return_value="downloadable"),
        ):
            response = source_page_service.get_workbench_compare(
                compare_mode="cloud_mask",
                scope="germany",
                raw_view_type="ir",
                anchor_timestamp=anchor_time,
                anchor_product_id=anchor_record.product_id,
            )

        self.assertEqual(response.anchor_view_type, "ir")
        self.assertEqual(response.anchor_scope, "germany")
        self.assertEqual(response.provenance_mode, "nearest_real_source")
        self.assertEqual(response.resolution_mode, "nearest")
        self.assertEqual(response.match_type, "nearest")
        self.assertEqual(response.match_offset_minutes, 15)
        self.assertEqual(response.source_lag_minutes, 15)
        self.assertEqual(response.official_timestamp_utc, compared_time)
        self.assertEqual(response.anchor_frame.product_id, "MSG-anchor")
        self.assertEqual(response.compared_frame.product_id if response.compared_frame else None, "MSG-clm")
        self.assertEqual(response.official_frame.product_id if response.official_frame else None, "MSG-clm")
        self.assertEqual(response.predicted_frame.product_id if response.predicted_frame else None, inferred.frame.product_id)
        self.assertTrue(any(card.eyebrow == "Alignment" for card in response.interpretation_cards))

    def test_workbench_compare_falls_back_to_inferred_when_nearest_is_too_far(self) -> None:
        anchor_time = datetime(2026, 4, 3, 20, 0, tzinfo=UTC)
        anchor_record = self._record("MSG-anchor", anchor_time, "EO:EUM:DAT:MSG:MSG15-RSS")
        far_record = self._record("MSG-clm-far", datetime(2026, 4, 4, 2, 0, tzinfo=UTC), "EO:EUM:DAT:MSG:CLM")
        fake_preview = io.BytesIO()
        Image.new("RGBA", (32, 32), (255, 255, 255, 255)).save(fake_preview, format="PNG")
        inferred_frame = source_page_service._build_inferred_frame(
            compare_mode="cloud_mask",
            anchor_record=anchor_record,
            anchor_timestamp=anchor_time,
            scope="germany",
            preview_url="/api/v1/products/workbench/inferred-preview?compare_mode=cloud_mask",
            note="Inferred test frame",
            units=None,
            field_name="inferred_cloud_mask",
            render_type="heuristic_cloud_mask",
            color_scale_name="inferred-cloud-mask",
        )

        with (
            patch.dict(
                "app.services.source_page_service.SEVIRI_RENDERERS",
                {"ir": _DummyRenderer("ir-renderer")},
                clear=False,
            ),
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_resolve_anchor_seviri_record", return_value=anchor_record),
            patch.object(
                source_page_service,
                "_resolve_aligned_record",
                return_value=_AlignedRecord(
                    record=far_record,
                    timestamp=far_record.sensing_time,
                    match_type="nearest",
                    match_offset_minutes=360,
                    nearest_match_reason="Nearest available frame is six hours away.",
                ),
            ),
            patch.object(
                source_page_service,
                "_infer_compare_artifacts",
                return_value=(
                    fake_preview.getvalue(),
                    _InferredCompareContext(
                        preview_url="/api/v1/products/workbench/inferred-preview?compare_mode=cloud_mask",
                        preview_content=fake_preview.getvalue(),
                        frame=inferred_frame,
                        legend=[],
                        stats=[],
                        summary="Derived comparison",
                        provenance_note="Inferred fallback used.",
                        availability=AvailabilityNote(state=AvailabilityState.LIMITED, title="Inferred", body="Inferred"),
                        generation_method="seviri_multitask_model_cloud_mask",
                        model_confidence=0.74,
                        model_version="seviri-multitask-baseline-v0",
                    ),
                ),
            ),
            patch.object(source_page_service, "_access_status", return_value="metadata_only"),
        ):
            response = source_page_service.get_workbench_compare(
                compare_mode="cloud_mask",
                scope="germany",
                raw_view_type="ir",
                anchor_timestamp=anchor_time,
                anchor_product_id=anchor_record.product_id,
            )

        self.assertEqual(response.provenance_mode, "generated_proxy")
        self.assertEqual(response.resolution_mode, "generated")
        self.assertEqual(response.match_type, "generated")
        self.assertEqual(response.generation_method, "seviri_multitask_model_cloud_mask")
        self.assertEqual(response.match_offset_minutes, 0)
        self.assertEqual(response.predicted_timestamp_utc, anchor_time)
        self.assertEqual(response.predicted_frame.product_id if response.predicted_frame else None, inferred_frame.product_id)
        self.assertEqual(response.model_confidence, 0.74)
        self.assertEqual(response.model_version, "seviri-multitask-baseline-v0")
        self.assertTrue(response.provenance_note)

    def test_workbench_compare_falls_back_when_official_preview_is_unavailable(self) -> None:
        anchor_time = datetime(2026, 4, 3, 20, 0, tzinfo=UTC)
        anchor_record = self._record("MSG-anchor", anchor_time, "EO:EUM:DAT:MSG:MSG15-RSS")
        compared_record = self._record("MSG-clm-exact", anchor_time, "EO:EUM:DAT:MSG:CLM")
        fake_preview = io.BytesIO()
        Image.new("RGBA", (32, 32), (255, 255, 255, 255)).save(fake_preview, format="PNG")
        inferred_frame = source_page_service._build_inferred_frame(
            compare_mode="cloud_mask",
            anchor_record=anchor_record,
            anchor_timestamp=anchor_time,
            scope="germany",
            preview_url="/api/v1/products/workbench/inferred-preview?compare_mode=cloud_mask",
            note="Inferred test frame",
            units=None,
            field_name="inferred_cloud_mask",
            render_type="heuristic_cloud_mask",
            color_scale_name="inferred-cloud-mask",
        )

        with (
            patch.dict(
                "app.services.source_page_service.SEVIRI_RENDERERS",
                {"ir": _DummyRenderer("ir-renderer")},
                clear=False,
            ),
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_resolve_anchor_seviri_record", return_value=anchor_record),
            patch.object(
                source_page_service,
                "_resolve_aligned_record",
                return_value=_AlignedRecord(
                    record=compared_record,
                    timestamp=anchor_time,
                    match_type="exact",
                    match_offset_minutes=0,
                    nearest_match_reason=None,
                ),
            ),
            patch.object(source_page_service, "get_cloud_mask_type_frame", return_value=(b"<svg />", "image/svg+xml")),
            patch.object(
                source_page_service,
                "_infer_compare_artifacts",
                return_value=(
                    fake_preview.getvalue(),
                    _InferredCompareContext(
                        preview_url="/api/v1/products/workbench/inferred-preview?compare_mode=cloud_mask",
                        preview_content=fake_preview.getvalue(),
                        frame=inferred_frame,
                        legend=[],
                        stats=[],
                        summary="Derived comparison",
                        provenance_note="Inferred fallback used.",
                        availability=AvailabilityNote(state=AvailabilityState.LIMITED, title="Inferred", body="Inferred"),
                        generation_method="seviri_multitask_model_cloud_mask",
                        generation_backend="fast_proxy",
                        generation_latency_ms=18,
                        model_confidence=0.74,
                        model_version="seviri-multitask-baseline-v0",
                    ),
                ),
            ),
            patch.object(source_page_service, "_access_status", return_value="metadata_only"),
        ):
            response = source_page_service.get_workbench_compare(
                compare_mode="cloud_mask",
                scope="germany",
                raw_view_type="ir",
                anchor_timestamp=anchor_time,
                anchor_product_id=anchor_record.product_id,
            )

        self.assertEqual(response.match_type, "generated")
        self.assertEqual(response.provenance_mode, "generated_proxy")
        self.assertEqual(response.generation_backend, "fast_proxy")
        self.assertEqual(response.official_status, "unavailable")
        self.assertEqual(response.predicted_frame.product_id if response.predicted_frame else None, inferred_frame.product_id)

    def test_workbench_compare_returns_exact_cloud_mask_contract(self) -> None:
        anchor_time = datetime(2026, 4, 3, 20, 0, tzinfo=UTC)
        anchor_record = self._record("MSG-anchor", anchor_time, "EO:EUM:DAT:MSG:MSG15-RSS")
        exact_record = self._record("MSG-clm-exact", anchor_time, "EO:EUM:DAT:MSG:CLM")
        _, inferred = self._inferred_context(
            compare_mode="cloud_mask",
            anchor_record=anchor_record,
            anchor_timestamp=anchor_time,
            scope="germany",
            preview_url="/api/v1/products/workbench/inferred-preview?compare_mode=cloud_mask",
            note="Inferred test frame",
            units=None,
            field_name="inferred_cloud_mask",
            render_type="heuristic_cloud_mask",
            color_scale_name="inferred-cloud-mask",
            generation_method="seviri_multitask_model_cloud_mask",
            legend=[
                ViewerLegendItem(label="Predicted clearer scene", color="#20486e", description="Generated clearer class."),
                ViewerLegendItem(label="Predicted cloud field", color="#e6f1f8", description="Generated cloud class."),
            ],
            stats=[
                ViewerStat(label="Derived cloud share", value="63%"),
                ViewerStat(label="Derived clearer share", value="37%"),
            ],
        )

        with (
            patch.dict(
                "app.services.source_page_service.SEVIRI_RENDERERS",
                {"ir": _DummyRenderer("ir-renderer")},
                clear=False,
            ),
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_resolve_anchor_seviri_record", return_value=anchor_record),
            patch.object(
                source_page_service,
                "_resolve_aligned_record",
                return_value=_AlignedRecord(
                    record=exact_record,
                    timestamp=anchor_time,
                    match_type="exact",
                    match_offset_minutes=0,
                    nearest_match_reason=None,
                ),
            ),
            patch.object(source_page_service, "get_cloud_mask_type_frame", return_value=(b"png", "image/png")),
            patch(
                "app.services.source_page_service.CLOUD_MASK_GRIB_RENDERER.summarize",
                return_value=CloudMaskSummary(
                    cloud_fraction=0.55,
                    clear_land_fraction=0.25,
                    clear_water_fraction=0.20,
                    no_data_fraction=0.0,
                    dominant_class_label="Cloud",
                ),
            ),
            patch.object(
                source_page_service,
                "_infer_compare_artifacts",
                return_value=(inferred.preview_content, inferred),
            ),
            patch.object(source_page_service, "_access_status", return_value="downloadable"),
        ):
            response = source_page_service.get_workbench_compare(
                compare_mode="cloud_mask",
                scope="germany",
                raw_view_type="ir",
                anchor_timestamp=anchor_time,
                anchor_product_id=anchor_record.product_id,
            )

        self.assertEqual(response.provenance_mode, "real_source")
        self.assertEqual(response.match_type, "exact")
        self.assertEqual(response.match_offset_minutes, 0)
        self.assertEqual(response.official_timestamp_utc, anchor_time)
        self.assertEqual(response.official_frame.product_id if response.official_frame else None, "MSG-clm-exact")
        self.assertEqual(response.predicted_frame.product_id if response.predicted_frame else None, inferred.frame.product_id)
        self.assertEqual([item.label for item in response.legend], [item.label for item in source_page_service._cloud_legend("mask")])
        self.assertEqual(response.predicted_legend, inferred.legend)
        agreement = next((stat for stat in response.stats if stat.label == "Cloud share delta"), None)
        self.assertIsNotNone(agreement)
        self.assertEqual(agreement.value if agreement else None, "+8 pp")

    def test_workbench_compare_keeps_official_cloud_mask_when_summary_decode_fails(self) -> None:
        anchor_time = datetime(2026, 4, 3, 20, 0, tzinfo=UTC)
        anchor_record = self._record("MSG-anchor", anchor_time, "EO:EUM:DAT:MSG:MSG15-RSS")
        exact_record = self._record("MSG-clm-exact", anchor_time, "EO:EUM:DAT:MSG:CLM")
        _, inferred = self._inferred_context(
            compare_mode="cloud_mask",
            anchor_record=anchor_record,
            anchor_timestamp=anchor_time,
            scope="germany",
            preview_url="/api/v1/products/workbench/inferred-preview?compare_mode=cloud_mask",
            note="Inferred test frame",
            units=None,
            field_name="inferred_cloud_mask",
            render_type="heuristic_cloud_mask",
            color_scale_name="inferred-cloud-mask",
            generation_method="seviri_multitask_model_cloud_mask",
        )

        with (
            patch.dict(
                "app.services.source_page_service.SEVIRI_RENDERERS",
                {"ir": _DummyRenderer("ir-renderer")},
                clear=False,
            ),
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_resolve_anchor_seviri_record", return_value=anchor_record),
            patch.object(
                source_page_service,
                "_resolve_aligned_record",
                return_value=_AlignedRecord(
                    record=exact_record,
                    timestamp=anchor_time,
                    match_type="exact",
                    match_offset_minutes=0,
                    nearest_match_reason=None,
                ),
            ),
            patch.object(source_page_service, "get_cloud_mask_type_frame", return_value=(b"png", "image/png")),
            patch(
                "app.services.source_page_service.CLOUD_MASK_GRIB_RENDERER.summarize",
                side_effect=RuntimeError("gdal_GRIB.dll is missing"),
            ),
            patch.object(
                source_page_service,
                "_infer_compare_artifacts",
                return_value=(inferred.preview_content, inferred),
            ),
            patch.object(source_page_service, "_access_status", return_value="downloadable"),
        ):
            response = source_page_service.get_workbench_compare(
                compare_mode="cloud_mask",
                scope="germany",
                raw_view_type="ir",
                anchor_timestamp=anchor_time,
                anchor_product_id=anchor_record.product_id,
            )

        self.assertEqual(response.provenance_mode, "real_source")
        self.assertEqual(response.match_type, "exact")
        self.assertEqual(response.official_frame.product_id if response.official_frame else None, exact_record.product_id)
        self.assertIsNotNone(response.predicted_frame)

    def test_workbench_compare_returns_unavailable_when_model_and_official_fail(self) -> None:
        anchor_time = datetime(2026, 4, 3, 20, 0, tzinfo=UTC)
        anchor_record = self._record("MSG-anchor", anchor_time, "EO:EUM:DAT:MSG:MSG15-RSS")

        with (
            patch.dict(
                "app.services.source_page_service.SEVIRI_RENDERERS",
                {"ir": _DummyRenderer("ir-renderer")},
                clear=False,
            ),
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_resolve_anchor_seviri_record", return_value=anchor_record),
            patch.object(source_page_service, "_resolve_aligned_record", return_value=None),
            patch.object(source_page_service, "_infer_compare_artifacts", side_effect=RuntimeError("confidence gate")),
            patch.object(source_page_service, "_access_status", return_value="metadata_only"),
        ):
            response = source_page_service.get_workbench_compare(
                compare_mode="cloud_mask",
                scope="germany",
                raw_view_type="ir",
                anchor_timestamp=anchor_time,
                anchor_product_id=anchor_record.product_id,
            )

        self.assertEqual(response.match_type, "unavailable")
        self.assertEqual(response.provenance_mode, "unavailable")
        self.assertIsNone(response.compared_frame)
        self.assertIsNone(response.predicted_frame)
        self.assertIn("could not be produced", response.compare_summary)

    def test_workbench_compare_keeps_official_cloud_top_when_generation_fails(self) -> None:
        anchor_time = datetime(2026, 4, 3, 20, 0, tzinfo=UTC)
        anchor_record = self._record("MSG-anchor", anchor_time, "EO:EUM:DAT:MSG:MSG15-RSS")
        exact_record = self._record("MSG-cth-exact", anchor_time, "EO:EUM:DAT:MSG:CTH")

        with (
            patch.dict(
                "app.services.source_page_service.SEVIRI_RENDERERS",
                {"ir": _DummyRenderer("ir-renderer")},
                clear=False,
            ),
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_resolve_anchor_seviri_record", return_value=anchor_record),
            patch.object(
                source_page_service,
                "_resolve_aligned_record",
                return_value=_AlignedRecord(
                    record=exact_record,
                    timestamp=anchor_time,
                    match_type="exact",
                    match_offset_minutes=0,
                    nearest_match_reason=None,
                ),
            ),
            patch.object(source_page_service, "get_cth_frame", return_value=(b"png", "image/png")),
            patch("app.services.source_page_service.CTH_GRIB_RENDERER.summarize", return_value=None),
            patch.object(source_page_service, "_infer_compare_artifacts", side_effect=RuntimeError("proxy render failed")),
            patch.object(source_page_service, "_access_status", return_value="downloadable"),
        ):
            response = source_page_service.get_workbench_compare(
                compare_mode="cloud_top",
                scope="germany",
                raw_view_type="ir",
                anchor_timestamp=anchor_time,
                anchor_product_id=anchor_record.product_id,
            )

        self.assertEqual(response.provenance_mode, "real_source")
        self.assertEqual(response.match_type, "exact")
        self.assertEqual(response.official_frame.product_id if response.official_frame else None, exact_record.product_id)
        self.assertIsNone(response.predicted_frame)
        self.assertIsNone(response.predicted_frame_url)
        self.assertIn("could not be produced", response.compare_summary)
        self.assertIn("proxy render failed", response.predicted_provenance_note or "")

    def test_workbench_compare_returns_official_and_generated_cloud_top_panels(self) -> None:
        anchor_time = datetime(2026, 4, 3, 20, 0, tzinfo=UTC)
        anchor_record = self._record("MSG-anchor", anchor_time, "EO:EUM:DAT:MSG:MSG15-RSS")
        exact_record = self._record("MSG-cth-exact", anchor_time, "EO:EUM:DAT:MSG:CTH")
        _, inferred = self._inferred_context(
            compare_mode="cloud_top",
            anchor_record=anchor_record,
            anchor_timestamp=anchor_time,
            scope="germany",
            preview_url="/api/v1/products/workbench/inferred-preview?compare_mode=cloud_top",
            note="Inferred CTH frame",
            units="m",
            field_name="generated_cloud_top_height",
            render_type="generated_cloud_top_proxy",
            color_scale_name="cth-height-ramp",
            generation_method="seviri_multitask_model_cloud_top",
            legend=[
                ViewerLegendItem(label="Lower cloud top", color="#1a3454", description="Generated lower cloud top."),
                ViewerLegendItem(label="Higher cloud top", color="#f1bc6a", description="Generated higher cloud top."),
            ],
            stats=[
                ViewerStat(label="Predicted median", value="2.6 km"),
                ViewerStat(label="Higher-cloud share", value="36%"),
            ],
        )

        with (
            patch.dict(
                "app.services.source_page_service.SEVIRI_RENDERERS",
                {"ir": _DummyRenderer("ir-renderer")},
                clear=False,
            ),
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_resolve_anchor_seviri_record", return_value=anchor_record),
            patch.object(
                source_page_service,
                "_resolve_aligned_record",
                return_value=_AlignedRecord(
                    record=exact_record,
                    timestamp=anchor_time,
                    match_type="exact",
                    match_offset_minutes=0,
                    nearest_match_reason=None,
                ),
            ),
            patch.object(source_page_service, "get_cth_frame", return_value=(b"png", "image/png")),
            patch(
                "app.services.source_page_service.CTH_GRIB_RENDERER.summarize",
                return_value=CthSummary(
                    min_m=800.0,
                    mean_m=2200.0,
                    median_m=2100.0,
                    max_m=5400.0,
                    low_fraction=0.25,
                    mid_fraction=0.45,
                    high_fraction=0.30,
                ),
            ),
            patch.object(
                source_page_service,
                "_infer_compare_artifacts",
                return_value=(inferred.preview_content, inferred),
            ),
            patch.object(source_page_service, "_access_status", return_value="downloadable"),
        ):
            response = source_page_service.get_workbench_compare(
                compare_mode="cloud_top",
                scope="germany",
                raw_view_type="ir",
                anchor_timestamp=anchor_time,
                anchor_product_id=anchor_record.product_id,
            )

        self.assertEqual(response.match_type, "exact")
        self.assertEqual(response.provenance_mode, "real_source")
        self.assertEqual(response.official_frame.product_id if response.official_frame else None, exact_record.product_id)
        self.assertEqual(response.predicted_frame.product_id if response.predicted_frame else None, inferred.frame.product_id)
        self.assertEqual(response.official_timestamp_utc, anchor_time)
        self.assertEqual(response.predicted_legend, inferred.legend)
        agreement = next((stat for stat in response.stats if stat.label == "Median-top delta"), None)
        self.assertIsNotNone(agreement)
        self.assertEqual(agreement.value if agreement else None, "+0.5 km")

    def test_workbench_compare_splits_fast_prediction_and_official_benchmark(self) -> None:
        anchor_time = datetime(2026, 4, 6, 12, 0, tzinfo=UTC)
        official_time = datetime(2026, 4, 5, 12, 0, tzinfo=UTC)
        anchor_record = self._record("MSG-anchor", anchor_time, "EO:EUM:DAT:MSG:MSG15-RSS")
        sarah_record = self._record("SISin2026040500000042310001I1MA", official_time, "EO:EUM:DAT:0863")
        fake_preview = io.BytesIO()
        Image.new("RGBA", (24, 24), (255, 220, 120, 255)).save(fake_preview, format="PNG")
        inferred_frame = source_page_service._build_inferred_frame(
            compare_mode="sarah3",
            anchor_record=anchor_record,
            anchor_timestamp=anchor_time,
            scope="germany",
            preview_url="/api/v1/products/workbench/inferred-preview?compare_mode=sarah3",
            note="Predicted SARAH frame",
            units="W m-2",
            field_name="predicted_sis",
            render_type="predicted_sis_proxy",
            color_scale_name="sarah-sis-ramp",
        )
        map_response = SarahMapResponse(
            page_id="sarah",
            title="SARAH-3 SIS viewer",
            summary="Official SARAH benchmark.",
            site_presets=[],
            selected_site="buttenwiesen",
            region_mode="germany",
            spatial_mode="germany",
            variable="sis",
            units="W m-2",
            available_timestamps=[official_time],
            selected_time=anchor_time,
            selected_timestamp_utc=anchor_time,
            product_timestamp_utc=official_time,
            label_timestamp_utc=official_time,
            is_exact_match=False,
            nearest_match_reason="Nearest official SARAH benchmark is one day behind the selected SEVIRI anchor.",
            selected_product_id=sarah_record.product_id,
            product_id=sarah_record.product_id,
            preview_url="/api/v1/sarah/map/preview/official",
            map_frame_url="/api/v1/sarah/map/preview/official",
            availability=AvailabilityNote(state=AvailabilityState.READY, title="SARAH ready", body="Benchmark ready."),
            interpretation=source_page_service._sarah_map_interpretation(),
            stats=[
                ViewerStat(label="Site SIS", value="320 W m-2"),
                ViewerStat(label="Map mean", value="280 W m-2"),
            ],
            legend=[],
            time_options=[],
        )
        series_response = SarahTimeseriesResponse(
            page_id="sarah",
            title="SARAH-3 SIS timeseries",
            summary="Official series",
            units="W m-2",
            selected_site="buttenwiesen",
            site_id="buttenwiesen",
            site_presets=[],
            start_time=datetime(2026, 4, 1, 0, 0, tzinfo=UTC),
            end_time=anchor_time,
            variable="sis",
            timestamps=[official_time, datetime(2026, 4, 5, 12, 30, tzinfo=UTC)],
            nearest_map_timestamps=[official_time, datetime(2026, 4, 5, 12, 30, tzinfo=UTC)],
            selected_timestamp_utc=official_time,
            product_timestamp_utc=official_time,
            label_timestamp_utc=official_time,
            is_exact_match=True,
            nearest_match_reason=None,
            availability=AvailabilityNote(state=AvailabilityState.READY, title="Series ready", body="Official series ready."),
            interpretation=source_page_service._sarah_timeseries_interpretation(),
            stats=[],
            points=[
                SarahTimeseriesPoint(timestamp=official_time, value=320.0, nearest_map_timestamp_utc=official_time, is_exact_match=True),
                SarahTimeseriesPoint(
                    timestamp=datetime(2026, 4, 5, 12, 30, tzinfo=UTC),
                    value=340.0,
                    nearest_map_timestamp_utc=datetime(2026, 4, 5, 12, 30, tzinfo=UTC),
                    is_exact_match=True,
                ),
            ],
            series=[
                SarahTimeseriesPoint(timestamp=official_time, value=320.0, nearest_map_timestamp_utc=official_time, is_exact_match=True),
                SarahTimeseriesPoint(
                    timestamp=datetime(2026, 4, 5, 12, 30, tzinfo=UTC),
                    value=340.0,
                    nearest_map_timestamp_utc=datetime(2026, 4, 5, 12, 30, tzinfo=UTC),
                    is_exact_match=True,
                ),
            ],
            values=[320.0, 340.0],
            series_values=[320.0, 340.0],
            series_start_utc=datetime(2026, 4, 1, 0, 0, tzinfo=UTC),
            series_end_utc=anchor_time,
            available_timestamps=[official_time, datetime(2026, 4, 5, 12, 30, tzinfo=UTC)],
            nearest_map_timestamp_utc=official_time,
            selected_series_timestamp_utc=official_time,
            match_type="exact",
            match_offset_minutes=0,
        )

        with (
            patch.dict(
                "app.services.source_page_service.SEVIRI_RENDERERS",
                {"ir": _DummyRenderer("ir-renderer")},
                clear=False,
            ),
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_resolve_anchor_seviri_record", return_value=anchor_record),
            patch("app.services.source_page_service.live_catalog_service._resolve_product", return_value=sarah_record),
            patch.object(source_page_service, "get_sarah_map", return_value=map_response),
            patch.object(source_page_service, "get_sarah_timeseries", return_value=series_response),
            patch.object(
                source_page_service,
                "_infer_compare_artifacts",
                return_value=(
                    fake_preview.getvalue(),
                    _InferredCompareContext(
                        preview_url="/api/v1/products/workbench/inferred-preview?compare_mode=sarah3",
                        preview_content=fake_preview.getvalue(),
                        frame=inferred_frame,
                        legend=[
                            ViewerLegendItem(label="Lower SIS", color="#184974", description="Generated lower SIS."),
                            ViewerLegendItem(label="Higher SIS", color="#f0d26b", description="Generated higher SIS."),
                        ],
                        stats=[],
                        summary="Predicted SARAH nowcast",
                        provenance_note="Predicted SARAH nowcast aligned to the selected anchor.",
                        availability=AvailabilityNote(state=AvailabilityState.READY, title="Predicted", body="Predicted ready."),
                        generation_method="seviri_multitask_model_sis",
                        generation_backend="fast_proxy",
                        generation_latency_ms=42,
                        site_series=[
                            SarahTimeseriesPoint(timestamp=anchor_time, value=410.0, nearest_map_timestamp_utc=anchor_time, is_exact_match=True),
                            SarahTimeseriesPoint(
                                timestamp=datetime(2026, 4, 6, 12, 30, tzinfo=UTC),
                                value=435.0,
                                nearest_map_timestamp_utc=datetime(2026, 4, 6, 12, 30, tzinfo=UTC),
                                is_exact_match=True,
                            ),
                        ],
                        selected_series_timestamp_utc=anchor_time,
                        nearest_series_timestamp_utc=anchor_time,
                        units="W m-2",
                        model_confidence=0.81,
                        model_version="seviri-multitask-baseline-v0",
                    ),
                ),
            ),
            patch.object(source_page_service, "_access_status", return_value="downloadable"),
            patch.object(source_page_service, "_is_current_anchor_window", return_value=True),
        ):
            response = source_page_service.get_workbench_compare(
                compare_mode="sarah3",
                scope="germany",
                raw_view_type="ir",
                anchor_timestamp=anchor_time,
                anchor_product_id=anchor_record.product_id,
                site_id="buttenwiesen",
            )
            benchmark = source_page_service.get_workbench_compare_benchmark(
                compare_mode="sarah3",
                scope="germany",
                raw_view_type="ir",
                anchor_timestamp=anchor_time,
                anchor_product_id=anchor_record.product_id,
                site_id="buttenwiesen",
            )

        self.assertEqual(response.match_type, "generated")
        self.assertEqual(response.provenance_mode, "generated_proxy")
        self.assertEqual(response.predicted_timestamp_utc, anchor_time)
        self.assertIsNone(response.official_timestamp_utc)
        self.assertIsNone(response.benchmark_lag_minutes)
        self.assertEqual(response.predicted_frame.product_id if response.predicted_frame else None, inferred_frame.product_id)
        self.assertIsNone(response.official_frame)
        self.assertEqual(response.selected_series_timestamp_utc, anchor_time)
        self.assertIsNone(response.official_selected_series_timestamp_utc)
        self.assertEqual(response.model_confidence, 0.81)
        self.assertEqual(response.generation_backend, "fast_proxy")
        self.assertEqual(response.generation_latency_ms, 42)
        self.assertEqual(response.official_status, "pending")
        self.assertTrue(response.compared_frame_url)
        self.assertEqual(len(response.predicted_site_series), 2)
        self.assertEqual(len(response.official_site_series), 0)
        self.assertEqual(
            response.predicted_legend,
            [
                ViewerLegendItem(label="Lower SIS", color="#184974", description="Generated lower SIS."),
                ViewerLegendItem(label="Higher SIS", color="#f0d26b", description="Generated higher SIS."),
            ],
        )

        self.assertEqual(benchmark.match_type, "nearest")
        self.assertEqual(benchmark.provenance_mode, "nearest_real_source")
        self.assertEqual(benchmark.official_timestamp_utc, official_time)
        self.assertEqual(benchmark.benchmark_lag_minutes, 1440)
        self.assertEqual(benchmark.compared_frame.product_id if benchmark.compared_frame else None, sarah_record.product_id)
        self.assertEqual(benchmark.official_frame.product_id if benchmark.official_frame else None, sarah_record.product_id)
        self.assertIsNone(benchmark.predicted_frame)
        self.assertEqual(benchmark.selected_series_timestamp_utc, official_time)
        self.assertEqual(benchmark.official_selected_series_timestamp_utc, official_time)
        self.assertEqual(benchmark.official_status, "ready")
        self.assertEqual(benchmark.generation_backend, "official")
        self.assertTrue(benchmark.official_frame_url)
        self.assertEqual(len(benchmark.official_site_series), 2)

    def test_seviri_germany_ir_renderer_loads_before_crop(self) -> None:
        calls: list[str] = []

        class _FakeDataset:
            values = np.array([[240.0, 250.0], [260.0, 270.0]], dtype=np.float32)

        class _FakeScene:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def load(self, datasets) -> None:
                calls.append(f"load:{datasets[0]}")

            def crop(self, ll_bbox):
                calls.append("crop")
                return self

            def resample(self, area, **kwargs):
                del area, kwargs
                calls.append("resample")
                return self

            def __getitem__(self, key):
                calls.append(f"getitem:{key}")
                return _FakeDataset()

        renderer = SeviriIRRenderer()
        with TemporaryDirectory() as temp_dir:
            destination = Path(temp_dir) / "ir-germany.png"
            with patch("app.services.seviri_renderers.Scene", _FakeScene):
                renderer._render_to_cache(Path(temp_dir) / "source.nat", destination, scope="germany")
            with Image.open(destination) as rendered:
                self.assertEqual(rendered.size, (1240, 800))

        self.assertEqual(calls[:2], ["load:IR_108", "crop"])

    def test_seviri_germany_hrv_renderer_loads_before_resample(self) -> None:
        calls: list[str] = []

        class _FakeDataset:
            values = np.array([[12.0, 18.0], [26.0, 34.0]], dtype=np.float32)

        class _FakeScene:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def load(self, datasets) -> None:
                calls.append(f"load:{datasets[0]}")

            def crop(self, ll_bbox):
                calls.append("crop")
                return self

            def resample(self, area, **kwargs):
                del area, kwargs
                calls.append("resample")
                return self

            def __getitem__(self, key):
                calls.append(f"getitem:{key}")
                return _FakeDataset()

        renderer = SeviriHRVRenderer()
        with TemporaryDirectory() as temp_dir:
            destination = Path(temp_dir) / "hrv-germany.png"
            with (
                patch("app.services.seviri_renderers.Scene", _FakeScene),
                patch("app.services.seviri_renderers._europe_area_def", return_value="area-def"),
            ):
                renderer._render_to_cache(Path(temp_dir) / "source.nat", destination, scope="germany")

        self.assertEqual(calls[:2], ["load:HRV", "resample"])

    def test_seviri_crop_renderer_rejects_large_transparent_areas(self) -> None:
        pixels = np.zeros((24, 24, 4), dtype=np.uint8)
        pixels[:, :, :3] = 255
        pixels[:, 12:, 3] = 255
        image = Image.fromarray(pixels, mode="RGBA")

        with self.assertRaises(RuntimeError):
            SeviriIRRenderer()._validate_rendered_output(image, scope="germany")

    def test_germany_bbox_is_canonical_across_config_demo_and_renderer(self) -> None:
        self.assertEqual(VALIDATED_GERMANY_RENDER_BBOX, (5.5, 47.0, 15.5, 55.1))
        self.assertEqual(settings.germany_bbox, VALIDATED_GERMANY_RENDER_BBOX)
        self.assertEqual(GERMANY_BBOX, VALIDATED_GERMANY_RENDER_BBOX)
        self.assertEqual(_validated_germany_bbox(), VALIDATED_GERMANY_RENDER_BBOX)
        self.assertNotEqual(BROADER_GERMANY_CONTEXT_BBOX, VALIDATED_GERMANY_RENDER_BBOX)

    def test_germany_bbox_label_stays_ascii_and_stable(self) -> None:
        self.assertEqual(VALIDATED_GERMANY_RENDER_BBOX_LABEL, "5.5E to 15.5E / 47.0N to 55.1N")
        self.assertNotIn("Â", VALIDATED_GERMANY_RENDER_BBOX_LABEL)

    def test_sequence_frames_expose_germany_zoom_metadata_only_for_germany_scope(self) -> None:
        timestamp = datetime(2026, 4, 7, 6, 30, tzinfo=UTC)
        record = self._record(
            "MSG-seviri",
            timestamp,
            "EO:EUM:DAT:MSG:MSG15-RSS",
            bbox=(-70.0, -60.0, 70.0, 60.0),
        )
        interpretation = source_page_service._seviri_interpretation("natural")

        with patch.object(source_page_service, "_access_status", return_value="downloadable"):
            germany_frame = source_page_service._build_sequence_frame(
                index=0,
                record=record,
                preview_url="/api/v1/seviri/preview/germany",
                interpretation=interpretation,
                source_collection_id="EO:EUM:DAT:MSG:MSG15-RSS",
                render_pipeline_id="seviri-natural-germany",
                view_type="natural",
                scope="germany",
            )
            globe_frame = source_page_service._build_sequence_frame(
                index=0,
                record=record,
                preview_url="/api/v1/seviri/preview/globe",
                interpretation=interpretation,
                source_collection_id="EO:EUM:DAT:MSG:HRSEVIRI",
                render_pipeline_id="seviri-natural-globe",
                view_type="natural",
                scope="globe",
            )

        self.assertEqual(germany_frame.preview_bbox, EUROPE_CONTEXT_BBOX)
        self.assertEqual(germany_frame.default_view_bbox, VALIDATED_GERMANY_RENDER_BBOX)
        self.assertEqual(germany_frame.max_view_bbox, EUROPE_CONTEXT_BBOX)
        self.assertTrue(germany_frame.zoom_enabled)

        self.assertEqual(globe_frame.preview_bbox, (-70.0, -60.0, 70.0, 60.0))
        self.assertIsNone(globe_frame.default_view_bbox)
        self.assertIsNone(globe_frame.max_view_bbox)
        self.assertFalse(globe_frame.zoom_enabled)

    def test_build_sequence_frame_maps_cloud_type_globe_preview_bbox_to_cleaned_quicklook(self) -> None:
        timestamp = datetime(2026, 4, 7, 6, 30, tzinfo=UTC)
        record = self._record(
            "MTG-cloud-type",
            timestamp,
            "EO:EUM:DAT:MSG:CLT",
            bbox=(-70.0, -60.0, 70.0, 60.0),
        )
        interpretation = source_page_service._cloud_interpretation("type")

        with patch.object(source_page_service, "_access_status", return_value="downloadable"):
            frame = source_page_service._build_sequence_frame(
                index=0,
                record=record,
                preview_url="/api/v1/cloud-mask-type/frame/MTG-cloud-type",
                interpretation=interpretation,
                source_collection_id="EO:EUM:DAT:MSG:CLT",
                render_pipeline_id="cloud-type-mtg-quicklook",
                scope="globe",
                field_name="cloud_type",
                render_type="categorical_quicklook",
                color_scale_name="cloud-type-classes",
            )

        self.assertIsNotNone(frame.preview_bbox)
        self.assertAlmostEqual(frame.preview_bbox[0], -61.6, places=6)
        self.assertAlmostEqual(frame.preview_bbox[1], -51.6, places=6)
        self.assertAlmostEqual(frame.preview_bbox[2], 29.4, places=6)
        self.assertAlmostEqual(frame.preview_bbox[3], 52.2, places=6)
        self.assertIsNone(frame.default_view_bbox)
        self.assertIsNone(frame.max_view_bbox)
        self.assertFalse(frame.zoom_enabled)

    def test_demo_sarah_map_exposes_germany_zoom_metadata(self) -> None:
        response = source_page_service._demo_sarah_map("buttenwiesen", "germany")

        self.assertEqual(response.preview_bbox, EUROPE_CONTEXT_BBOX)
        self.assertEqual(response.default_view_bbox, VALIDATED_GERMANY_RENDER_BBOX)
        self.assertEqual(response.max_view_bbox, EUROPE_CONTEXT_BBOX)
        self.assertTrue(response.zoom_enabled)

    def test_demo_sarah_map_exposes_broader_zoom_metadata(self) -> None:
        response = source_page_service._demo_sarah_map("buttenwiesen", "broader")

        self.assertEqual(response.preview_bbox, BROADER_GERMANY_CONTEXT_BBOX)
        self.assertEqual(response.default_view_bbox, BROADER_GERMANY_CONTEXT_BBOX)
        self.assertEqual(response.max_view_bbox, BROADER_GERMANY_CONTEXT_BBOX)
        self.assertTrue(response.zoom_enabled)

    def test_demo_sarah_map_exposes_site_zoom_metadata(self) -> None:
        response = source_page_service._demo_sarah_map("buttenwiesen", "site")
        site = source_page_service._site("buttenwiesen")
        expected_bbox = source_page_service._sarah_bbox("site", site)

        self.assertEqual(response.preview_bbox, expected_bbox)
        self.assertEqual(response.default_view_bbox, expected_bbox)
        self.assertEqual(response.max_view_bbox, expected_bbox)
        self.assertTrue(response.zoom_enabled)

    def test_demo_seviri_sequence_exposes_germany_zoom_metadata(self) -> None:
        response = source_page_service._demo_seviri_sequence("natural", "germany")

        self.assertEqual(response.preview_bbox, EUROPE_CONTEXT_BBOX)
        self.assertEqual(response.default_view_bbox, VALIDATED_GERMANY_RENDER_BBOX)
        self.assertEqual(response.max_view_bbox, EUROPE_CONTEXT_BBOX)
        self.assertTrue(response.zoom_enabled)
        self.assertTrue(response.frames)
        self.assertEqual(response.frames[0].preview_bbox, EUROPE_CONTEXT_BBOX)
        self.assertEqual(response.frames[0].default_view_bbox, VALIDATED_GERMANY_RENDER_BBOX)
        self.assertEqual(response.frames[0].max_view_bbox, EUROPE_CONTEXT_BBOX)
        self.assertTrue(response.frames[0].zoom_enabled)

    def test_demo_cloud_mask_sequence_exposes_germany_zoom_metadata(self) -> None:
        response = source_page_service._demo_cloud_sequence("mask", "germany")

        self.assertEqual(response.preview_bbox, EUROPE_CONTEXT_BBOX)
        self.assertEqual(response.default_view_bbox, VALIDATED_GERMANY_RENDER_BBOX)
        self.assertEqual(response.max_view_bbox, EUROPE_CONTEXT_BBOX)
        self.assertTrue(response.zoom_enabled)
        self.assertTrue(response.frames)
        self.assertEqual(response.frames[0].preview_bbox, EUROPE_CONTEXT_BBOX)
        self.assertEqual(response.frames[0].default_view_bbox, VALIDATED_GERMANY_RENDER_BBOX)
        self.assertEqual(response.frames[0].max_view_bbox, EUROPE_CONTEXT_BBOX)
        self.assertTrue(response.frames[0].zoom_enabled)

    def test_demo_cth_sequence_exposes_germany_zoom_metadata(self) -> None:
        response = source_page_service._demo_cth_sequence("germany")

        self.assertEqual(response.preview_bbox, EUROPE_CONTEXT_BBOX)
        self.assertEqual(response.default_view_bbox, VALIDATED_GERMANY_RENDER_BBOX)
        self.assertEqual(response.max_view_bbox, EUROPE_CONTEXT_BBOX)
        self.assertTrue(response.zoom_enabled)
        self.assertTrue(response.frames)
        self.assertEqual(response.frames[0].preview_bbox, EUROPE_CONTEXT_BBOX)
        self.assertEqual(response.frames[0].default_view_bbox, VALIDATED_GERMANY_RENDER_BBOX)
        self.assertEqual(response.frames[0].max_view_bbox, EUROPE_CONTEXT_BBOX)
        self.assertTrue(response.frames[0].zoom_enabled)

    def test_build_inferred_frame_keeps_globe_preview_bbox_from_anchor_record(self) -> None:
        anchor_time = datetime(2026, 4, 7, 8, 15, tzinfo=UTC)
        anchor_record = self._record(
            "MSG-anchor-globe",
            anchor_time,
            "EO:EUM:DAT:MSG:HRSEVIRI",
            bbox=(-70.0, -60.0, 70.0, 60.0),
        )

        frame = source_page_service._build_inferred_frame(
            compare_mode="cloud_mask",
            anchor_record=anchor_record,
            anchor_timestamp=anchor_time,
            scope="globe",
            preview_url="/api/v1/products/workbench/inferred-preview?compare_mode=cloud_mask",
            note="Predicted globe frame",
            units=None,
            field_name="generated_cloud_mask",
            render_type="heuristic_cloud_mask",
            color_scale_name="cloud-mask-discrete",
        )

        self.assertEqual(frame.preview_bbox, (-70.0, -60.0, 70.0, 60.0))
        self.assertIsNone(frame.default_view_bbox)
        self.assertIsNone(frame.max_view_bbox)
        self.assertFalse(frame.zoom_enabled)

    def test_workbench_sarah_globe_benchmark_keeps_full_extent_preview_metadata(self) -> None:
        anchor_time = datetime(2026, 4, 6, 12, 0, tzinfo=UTC)
        anchor_record = self._record(
            "MSG-anchor-globe",
            anchor_time,
            "EO:EUM:DAT:MSG:HRSEVIRI",
            bbox=(-70.0, -60.0, 70.0, 60.0),
        )
        official_record = self._record(
            "SISin2026040612000042310001I1MA",
            anchor_time,
            "EO:EUM:DAT:0863",
            bbox=(-20.0, -40.0, 10.7, 48.6),
        )
        map_response = SarahMapResponse(
            page_id="sarah",
            title="SARAH-3 SIS viewer",
            summary="Official SARAH globe benchmark.",
            site_presets=[],
            selected_site="buttenwiesen",
            region_mode="globe",
            spatial_mode="globe",
            selected_time=anchor_time,
            selected_timestamp_utc=anchor_time,
            product_timestamp_utc=anchor_time,
            label_timestamp_utc=anchor_time,
            is_exact_match=True,
            nearest_match_reason=None,
            selected_product_id=official_record.product_id,
            product_id=official_record.product_id,
            preview_url="/api/v1/sarah/map-preview",
            map_frame_url="/api/v1/sarah/map-preview",
            availability=AvailabilityNote(state=AvailabilityState.READY, title="Ready", body="Ready"),
            interpretation=source_page_service._sarah_map_interpretation(),
            support_note=None,
            quiet_note=None,
            stats=[],
            legend=[],
            time_options=[],
            preview_bbox=(-20.0, -40.0, 10.7, 48.6),
            default_view_bbox=None,
            max_view_bbox=None,
            zoom_enabled=False,
        )
        series_response = SarahTimeseriesResponse(
            page_id="sarah",
            title="SARAH-3 SIS timeseries",
            summary="Series",
            units="W m-2",
            selected_site="buttenwiesen",
            site_id="buttenwiesen",
            site_presets=[],
            start_time=anchor_time,
            end_time=anchor_time,
            availability=AvailabilityNote(state=AvailabilityState.READY, title="Ready", body="Ready"),
            interpretation=source_page_service._sarah_timeseries_interpretation(),
            stats=[],
            points=[],
            series=[],
            selected_timestamp_utc=anchor_time,
            product_timestamp_utc=anchor_time,
            label_timestamp_utc=anchor_time,
            selected_series_timestamp_utc=anchor_time,
        )

        with (
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_resolve_anchor_seviri_record", return_value=anchor_record),
            patch.object(source_page_service, "get_sarah_map", return_value=map_response),
            patch.object(source_page_service, "get_sarah_timeseries", return_value=series_response),
            patch("app.services.source_page_service.live_catalog_service._resolve_product", return_value=official_record),
            patch.object(source_page_service, "_access_status", return_value="downloadable"),
        ):
            response = source_page_service.get_workbench_compare_benchmark(
                compare_mode="sarah3",
                scope="globe",
                raw_view_type="natural",
                anchor_timestamp=anchor_time,
                anchor_product_id=anchor_record.product_id,
                site_id="buttenwiesen",
            )

        self.assertEqual(response.anchor_frame.preview_bbox, (-70.0, -60.0, 70.0, 60.0))
        self.assertFalse(response.anchor_frame.zoom_enabled)
        self.assertEqual(response.official_frame.preview_bbox if response.official_frame else None, (-20.0, -40.0, 10.7, 48.6))
        self.assertFalse(response.official_frame.zoom_enabled if response.official_frame else True)

    def test_resolve_anchor_seviri_record_realigns_globe_scope_when_product_is_rss(self) -> None:
        timestamp = datetime(2026, 4, 17, 9, 27, tzinfo=UTC)
        rss_record = self._record("MSG-rss-anchor", timestamp, "EO:EUM:DAT:MSG:MSG15-RSS")
        full_disk_record = self._record("MSG-globe-anchor", timestamp, "EO:EUM:DAT:MSG:HRSEVIRI")

        with (
            patch("app.services.source_page_service.live_catalog_service._resolve_product", return_value=rss_record),
            patch.object(
                source_page_service,
                "_resolve_aligned_record",
                return_value=_AlignedRecord(
                    record=full_disk_record,
                    timestamp=timestamp,
                    match_type="exact",
                    match_offset_minutes=0,
                    nearest_match_reason=None,
                ),
            ) as resolve_aligned_mock,
        ):
            resolved = source_page_service._resolve_anchor_seviri_record(
                product_id=rss_record.product_id,
                timestamp=timestamp,
                scope="globe",
            )

        self.assertEqual(resolved.product_id, full_disk_record.product_id)
        self.assertEqual(resolve_aligned_mock.call_args.kwargs["source"].collection_id, SEVIRI_FULL_DISK_SOURCE.collection_id)

    def test_resolve_anchor_seviri_record_realigns_germany_scope_when_product_is_full_disk(self) -> None:
        timestamp = datetime(2026, 4, 17, 9, 27, tzinfo=UTC)
        full_disk_record = self._record("MSG-globe-anchor", timestamp, "EO:EUM:DAT:MSG:HRSEVIRI")
        rss_record = self._record("MSG-rss-anchor", timestamp, "EO:EUM:DAT:MSG:MSG15-RSS")

        with (
            patch("app.services.source_page_service.live_catalog_service._resolve_product", return_value=full_disk_record),
            patch.object(
                source_page_service,
                "_resolve_aligned_record",
                return_value=_AlignedRecord(
                    record=rss_record,
                    timestamp=timestamp,
                    match_type="exact",
                    match_offset_minutes=0,
                    nearest_match_reason=None,
                ),
            ) as resolve_aligned_mock,
        ):
            resolved = source_page_service._resolve_anchor_seviri_record(
                product_id=full_disk_record.product_id,
                timestamp=timestamp,
                scope="germany",
            )

        self.assertEqual(resolved.product_id, rss_record.product_id)
        self.assertEqual(resolve_aligned_mock.call_args.kwargs["source"].collection_id, SEVIRI_RSS_SOURCE.collection_id)

    def test_resolve_anchor_seviri_record_keeps_full_disk_anchor_when_germany_rss_is_missing(self) -> None:
        timestamp = datetime(2026, 4, 22, 7, 12, tzinfo=UTC)
        full_disk_record = self._record("MSG-globe-anchor", timestamp, SEVIRI_FULL_DISK_SOURCE.collection_id)

        with (
            patch("app.services.source_page_service.live_catalog_service._resolve_product", return_value=full_disk_record),
            patch.object(source_page_service, "_resolve_aligned_record", return_value=None) as resolve_aligned_mock,
        ):
            resolved = source_page_service._resolve_anchor_seviri_record(
                product_id=full_disk_record.product_id,
                timestamp=timestamp,
                scope="germany",
            )

        self.assertEqual(resolved.product_id, full_disk_record.product_id)
        self.assertEqual(resolve_aligned_mock.call_count, 1)
        self.assertEqual(resolve_aligned_mock.call_args.kwargs["source"].collection_id, SEVIRI_RSS_SOURCE.collection_id)

    def test_workbench_compare_globe_keeps_full_extent_metadata_for_all_panels(self) -> None:
        anchor_time = datetime(2026, 4, 17, 9, 27, tzinfo=UTC)
        anchor_record = self._record(
            "MSG-anchor-globe",
            anchor_time,
            "EO:EUM:DAT:MSG:HRSEVIRI",
            bbox=(-70.0, -60.0, 70.0, 60.0),
        )
        exact_record = self._record(
            "MSG-clm-exact",
            anchor_time,
            "EO:EUM:DAT:MSG:CLM",
            bbox=(-68.0, -58.0, 68.0, 58.0),
        )
        _, inferred = self._inferred_context(
            compare_mode="cloud_mask",
            anchor_record=anchor_record,
            anchor_timestamp=anchor_time,
            scope="globe",
            preview_url="/api/v1/products/workbench/inferred-preview?compare_mode=cloud_mask",
            note="Predicted globe frame",
            units=None,
            field_name="generated_cloud_mask",
            render_type="heuristic_cloud_mask",
            color_scale_name="cloud-mask-discrete",
            generation_method="seviri_multitask_model_cloud_mask",
        )

        with (
            patch.dict(
                "app.services.source_page_service.SEVIRI_RENDERERS",
                {"natural": _DummyRenderer("natural-renderer")},
                clear=False,
            ),
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_resolve_anchor_seviri_record", return_value=anchor_record),
            patch.object(
                source_page_service,
                "_resolve_aligned_record",
                return_value=_AlignedRecord(
                    record=exact_record,
                    timestamp=anchor_time,
                    match_type="exact",
                    match_offset_minutes=0,
                    nearest_match_reason=None,
                ),
            ),
            patch.object(source_page_service, "get_cloud_mask_type_frame", return_value=(b"png", "image/png")),
            patch("app.services.source_page_service.CLOUD_MASK_GRIB_RENDERER.summarize", return_value=None),
            patch.object(
                source_page_service,
                "_infer_compare_artifacts",
                return_value=(inferred.preview_content, inferred),
            ),
            patch.object(source_page_service, "_access_status", return_value="downloadable"),
        ):
            response = source_page_service.get_workbench_compare(
                compare_mode="cloud_mask",
                scope="globe",
                raw_view_type="natural",
                anchor_timestamp=anchor_time,
                anchor_product_id=anchor_record.product_id,
            )

        self.assertEqual(response.anchor_scope, "globe")
        self.assertEqual(response.anchor_frame.preview_bbox, (-70.0, -60.0, 70.0, 60.0))
        self.assertIsNone(response.anchor_frame.default_view_bbox)
        self.assertIsNone(response.anchor_frame.max_view_bbox)
        self.assertFalse(response.anchor_frame.zoom_enabled)
        self.assertEqual(response.official_frame.preview_bbox if response.official_frame else None, (-68.0, -58.0, 68.0, 58.0))
        self.assertIsNone(response.official_frame.default_view_bbox if response.official_frame else None)
        self.assertIsNone(response.official_frame.max_view_bbox if response.official_frame else None)
        self.assertFalse(response.official_frame.zoom_enabled if response.official_frame else True)
        self.assertEqual(response.predicted_frame.preview_bbox if response.predicted_frame else None, (-70.0, -60.0, 70.0, 60.0))
        self.assertIsNone(response.predicted_frame.default_view_bbox if response.predicted_frame else None)
        self.assertIsNone(response.predicted_frame.max_view_bbox if response.predicted_frame else None)
        self.assertFalse(response.predicted_frame.zoom_enabled if response.predicted_frame else True)

    def test_live_cloud_mask_sequence_stays_available_when_summary_decode_fails(self) -> None:
        timestamp = datetime(2026, 4, 7, 6, 30, tzinfo=UTC)
        record = self._record("MSG-clm", timestamp, "EO:EUM:DAT:MSG:CLM")
        window = _ResolvedWindow(start=timestamp, end=timestamp, latest=True)

        with (
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_resolve_window", return_value=window),
            patch.object(source_page_service, "_sequence_records", return_value=([record], None)),
            patch(
                "app.services.source_page_service.CLOUD_MASK_GRIB_RENDERER.summarize",
                side_effect=RuntimeError("gdal_GRIB.dll is missing"),
            ),
            patch.object(source_page_service, "_access_status", return_value="downloadable"),
        ):
            response = source_page_service.get_cloud_mask_type_sequence(
                product_mode="mask",
                scope="germany",
                count=4,
                latest=True,
            )

        self.assertEqual(response.availability_state, AvailabilityState.LIMITED)
        self.assertTrue(response.frames)
        self.assertEqual(response.preview_bbox, EUROPE_CONTEXT_BBOX)
        self.assertEqual(response.default_view_bbox, VALIDATED_GERMANY_RENDER_BBOX)
        self.assertTrue(response.zoom_enabled)
        self.assertIn("reduced stats", response.availability_reason or "")
        cloud_stat = next(stat for stat in response.stats if stat.label == "Cloud")
        self.assertEqual(cloud_stat.value, "n/a")

    def test_live_cth_sequence_stays_available_when_summary_decode_fails(self) -> None:
        timestamp = datetime(2026, 4, 7, 6, 30, tzinfo=UTC)
        record = self._record("MSG-cth", timestamp, "EO:EUM:DAT:MSG:CTH")
        window = _ResolvedWindow(start=timestamp, end=timestamp, latest=True)

        with (
            patch("app.services.source_page_service.settings.catalog_mode", "live"),
            patch.object(source_page_service, "_resolve_window", return_value=window),
            patch.object(source_page_service, "_sequence_records", return_value=([record], None)),
            patch(
                "app.services.source_page_service.CTH_GRIB_RENDERER.summarize",
                side_effect=RuntimeError("gdal_GRIB.dll is missing"),
            ),
            patch.object(source_page_service, "_access_status", return_value="downloadable"),
        ):
            response = source_page_service.get_cth_sequence(
                scope="germany",
                count=4,
                latest=True,
            )

        self.assertEqual(response.availability_state, AvailabilityState.LIMITED)
        self.assertTrue(response.frames)
        self.assertEqual(response.preview_bbox, EUROPE_CONTEXT_BBOX)
        self.assertEqual(response.default_view_bbox, VALIDATED_GERMANY_RENDER_BBOX)
        self.assertTrue(response.zoom_enabled)
        self.assertIn("reduced stats", response.availability_reason or "")
        self.assertEqual(response.stats[0].value, "Germany")
        self.assertEqual(response.stats[1].value, "n/a")

    def test_render_cth_frame_returns_field_only_png(self) -> None:
        record_time = datetime(2026, 4, 7, 6, 30, tzinfo=UTC)
        record = self._record("MSG-cth", record_time, "EO:EUM:DAT:MSG:CTH")
        prepared = Image.new("RGBA", (96, 72), (24, 85, 132, 255))

        with patch("app.services.source_page_service.CTH_GRIB_RENDERER.render_image", return_value=prepared):
            payload = source_page_service._render_cth_frame(record, scope="germany")

        with Image.open(io.BytesIO(payload)) as rendered:
            self.assertEqual(rendered.size, prepared.size)
            self.assertEqual(rendered.convert("RGBA").getpixel((0, 0)), prepared.getpixel((0, 0)))


if __name__ == "__main__":
    unittest.main()
