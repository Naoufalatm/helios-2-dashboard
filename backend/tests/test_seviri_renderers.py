from __future__ import annotations

import os
import re
import unittest
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from app.core.config import settings
from app.data.live_family_registry import LiveCollectionSource
from app.schemas.catalog import DataFamily
from app.services.live_catalog_service import LiveProductRecord
from app.services.seviri_renderers import SEVIRI_NATIVE_CACHE, _cached_native_path, _ensure_native_path, _validate_native_path
from scripts.clean_artifact_cache import _clean_seviri_native_cache


class _FakeDataset:
    def __init__(self) -> None:
        self.values = np.ones((2, 2), dtype=np.float32)


class _FakeScene:
    def __init__(self, *, reader: str, filenames: list[str]) -> None:
        self._datasets: dict[str, _FakeDataset] = {}
        self._filenames = filenames
        if reader != "seviri_l1b_native":
            raise RuntimeError("Unexpected reader")
        name = Path(filenames[0]).name
        if re.search(r"\d{14}_\d{9}Z-NA\.nat$", name):
            raise RuntimeError("No supported files found")

    def load(self, datasets: list[str]) -> None:
        for dataset in datasets:
            self._datasets[dataset] = _FakeDataset()

    def __getitem__(self, key: str) -> _FakeDataset:
        return self._datasets[key]


class SeviriRendererCacheTests(unittest.TestCase):
    def _record(self, product_id: str, title: str) -> LiveProductRecord:
        timestamp = datetime(2026, 4, 16, 12, 59, tzinfo=UTC)
        source = LiveCollectionSource(collection_id="EO:EUM:DAT:MSG:MSG15-RSS", product_type="seviri")
        return LiveProductRecord(
            product_id=product_id,
            family=DataFamily.SEVIRI,
            source=source,
            collection_title="SEVIRI",
            collection_rights=(),
            bbox=(0.0, 0.0, 1.0, 1.0),
            identifier=product_id,
            raw_title=product_id,
            sensing_start=timestamp,
            sensing_time=timestamp,
            publication_time=timestamp,
            product_type_code="seviri",
            product_size_bytes=1,
            download_url="https://example.invalid/native",
            metadata_url=None,
            entry_links=({"title": title, "href": "https://example.invalid/native"},),
            feature={},
        )

    def test_validate_native_path_accepts_dotted_name_and_rejects_underscore_variant(self) -> None:
        with TemporaryDirectory() as tempdir:
            root = Path(tempdir)
            dotted = root / "MSG4-SEVI-MSG15-0100-NA-20260416125916.876000000Z-NA.nat"
            underscored = root / "MSG4-SEVI-MSG15-0100-NA-20260416125916_876000000Z-NA.nat"
            dotted.write_bytes(b"native")
            underscored.write_bytes(b"native")

            with patch("app.services.seviri_renderers.Scene", _FakeScene):
                _validate_native_path(dotted, dataset_name="IR_108")
                with self.assertRaisesRegex(RuntimeError, "No supported files found"):
                    _validate_native_path(underscored, dataset_name="IR_108")

    def test_ensure_native_path_preserves_original_entry_title_for_cache_name(self) -> None:
        product_id = "MSG4-SEVI-MSG15-0100-NA-20260416125916.876000000Z-NA"
        record = self._record(product_id, "nested/MSG4-SEVI-MSG15-0100-NA-20260416125916.876000000Z-NA.nat")

        with TemporaryDirectory() as tempdir:
            artifact_root = Path(tempdir)

            def _download(_source_url: str, destination: Path) -> Path:
                destination.write_bytes(b"native")
                return destination

            with (
                patch.object(settings, "artifact_root", artifact_root),
                patch("app.services.seviri_renderers.eumetsat_client.download_to_path", side_effect=_download) as download_mock,
                patch("app.services.seviri_renderers._validate_native_path", return_value=None),
            ):
                resolved = _ensure_native_path(record, dataset_name="IR_108")

        self.assertEqual(resolved.name, "MSG4-SEVI-MSG15-0100-NA-20260416125916.876000000Z-NA.nat")
        download_mock.assert_called_once()

    def test_cached_native_path_invalidates_legacy_underscore_name_and_keeps_dotted_name(self) -> None:
        product_id = "MSG4-SEVI-MSG15-0100-NA-20260416125916.876000000Z-NA"

        with TemporaryDirectory() as tempdir:
            artifact_root = Path(tempdir)
            cache_root = artifact_root / "seviri-native-cache"
            cache_root.mkdir(parents=True, exist_ok=True)
            dotted = cache_root / f"{product_id}.nat"
            legacy = cache_root / f"{SEVIRI_NATIVE_CACHE.safe_name(product_id)}.nat"
            dotted.write_bytes(b"dotted")
            legacy.write_bytes(b"legacy")
            os.utime(dotted, (10, 10))
            os.utime(legacy, (20, 20))

            def _validate(path: Path, *, dataset_name: str) -> None:
                del dataset_name
                if path.name == legacy.name:
                    raise RuntimeError("No supported files found")

            with (
                patch.object(settings, "artifact_root", artifact_root),
                patch("app.services.seviri_renderers._validate_native_path", side_effect=_validate),
            ):
                resolved = _cached_native_path(product_id, dataset_name="IR_108")

            self.assertEqual(resolved, dotted)
            self.assertFalse(legacy.exists())

    def test_clean_seviri_native_cache_removes_parts_and_bad_legacy_finals(self) -> None:
        product_id = "MSG4-SEVI-MSG15-0100-NA-20260416125916.876000000Z-NA"

        with TemporaryDirectory() as tempdir:
            artifact_root = Path(tempdir)
            cache_root = artifact_root / "seviri-native-cache"
            cache_root.mkdir(parents=True, exist_ok=True)
            dotted = cache_root / f"{product_id}.nat"
            legacy = cache_root / f"{SEVIRI_NATIVE_CACHE.safe_name(product_id)}.nat"
            part = cache_root / f"{product_id}.nat.orphan.part"
            dotted.write_bytes(b"dotted")
            legacy.write_bytes(b"legacy")
            part.write_bytes(b"part")

            def _validate(path: Path, *, dataset_name: str) -> None:
                del dataset_name
                if path.name == legacy.name:
                    raise RuntimeError("No supported files found")

            with (
                patch.object(settings, "artifact_root", artifact_root),
                patch("scripts.clean_artifact_cache._validate_native_path", side_effect=_validate),
            ):
                _clean_seviri_native_cache()

            self.assertTrue(dotted.exists())
            self.assertFalse(legacy.exists())
            self.assertFalse(part.exists())


if __name__ == "__main__":
    unittest.main()
