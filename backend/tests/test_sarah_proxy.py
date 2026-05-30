from __future__ import annotations

import io
import unittest
from datetime import UTC, datetime

import numpy as np
from PIL import Image

from app.core.spatial import EUROPE_CONTEXT_BBOX, VALIDATED_GERMANY_RENDER_BBOX
from app.schemas.catalog import FrameMetric, PayloadAccessStatus
from app.schemas.source_pages import SequenceFrame
from app.services.compare_fallbacks.base import resize_rgba_image
from app.services.compare_fallbacks.sarah_proxy import _colorize_sis, generate_sarah_proxy


class SarahProxyTests(unittest.TestCase):
    def test_generate_sarah_proxy_germany_has_no_outline_overlay(self) -> None:
        timestamp = datetime(2026, 4, 7, 12, 0, tzinfo=UTC)
        frame = SequenceFrame(
            index=0,
            product_id="sarah-proxy",
            timestamp=timestamp,
            label="12:00 UTC",
            frame_timestamp_utc=timestamp,
            selected_timestamp_utc=timestamp,
            product_timestamp_utc=timestamp,
            label_timestamp_utc=timestamp,
            preview_url="/api/v1/products/workbench/inferred-preview?compare_mode=sarah3",
            access_status=PayloadAccessStatus.DOWNLOADABLE,
            metrics=FrameMetric(scene_note="Proxy"),
            scope="germany",
            preview_bbox=EUROPE_CONTEXT_BBOX,
            default_view_bbox=VALIDATED_GERMANY_RENDER_BBOX,
            max_view_bbox=EUROPE_CONTEXT_BBOX,
            zoom_enabled=True,
        )
        proxy = np.array(
            [
                [0.15, 0.25, 0.35],
                [0.45, 0.55, 0.65],
                [0.75, 0.85, 0.95],
            ],
            dtype=np.float32,
        )
        solar_factor = 0.9
        sis_values = np.where(
            np.isfinite(proxy),
            np.clip(900.0 * solar_factor * (1.0 - 0.82 * proxy), 0.0, 900.0),
            np.nan,
        )
        expected = resize_rgba_image(_colorize_sis(sis_values), size=(1240, 800))

        result = generate_sarah_proxy(
            proxy=proxy,
            preview_url=frame.preview_url,
            frame=frame,
            proxy_basis="test-proxy",
            nearest_note="Nearest note.",
            legend=[],
            solar_factor=solar_factor,
            site_series=[],
            selected_series_timestamp_utc=timestamp,
            nearest_series_timestamp_utc=timestamp,
            generation_method="seviri_fast_proxy_sarah3",
            generation_backend="fast_proxy",
            generation_latency_ms=12,
            model_confidence=0.8,
            model_version="test-v1",
        )

        with Image.open(io.BytesIO(result.preview_content)) as decoded:
            rendered = np.asarray(decoded.convert("RGBA"), dtype=np.uint8)

        self.assertEqual(rendered.shape, expected.shape)
        self.assertTrue(np.array_equal(rendered, expected))


if __name__ == "__main__":
    unittest.main()
