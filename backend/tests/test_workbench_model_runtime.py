from __future__ import annotations

import unittest
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from app.data.live_family_registry import LiveCollectionSource
from app.schemas.catalog import DataFamily
from app.services.live_catalog_service import LiveProductRecord
from app.services.workbench_model_runtime import SEVIRI_FULL_DISK_SOURCE, TensorCacheEntry, WorkbenchModelRuntime


class _FakeDataset:
    def __init__(self, values: np.ndarray) -> None:
        self.values = values


class _FakeOnnxValue:
    def __init__(self, name: str) -> None:
        self.name = name


class _FakeOnnxSession:
    def get_inputs(self):
        return [_FakeOnnxValue("tensor")]

    def get_outputs(self):
        return [
            _FakeOnnxValue("cloud_mask"),
            _FakeOnnxValue("cloud_top"),
            _FakeOnnxValue("sarah_sis"),
            _FakeOnnxValue("confidence"),
        ]

    def run(self, _output_names, _inputs):
        cloud_mask = np.full((1, 1, 256, 256), 0.8, dtype=np.float32)
        cloud_top = np.full((1, 1, 256, 256), 0.35, dtype=np.float32)
        sarah = np.full((1, 1, 256, 256), 0.55, dtype=np.float32)
        confidence = np.asarray([[0.61, 0.82, 0.73]], dtype=np.float32)
        return [cloud_mask, cloud_top, sarah, confidence]


class WorkbenchModelRuntimeTests(unittest.TestCase):
    def _record(
        self,
        product_id: str,
        timestamp: datetime,
        collection_id: str = "EO:EUM:DAT:MSG:MSG15-RSS",
    ) -> LiveProductRecord:
        source = LiveCollectionSource(collection_id=collection_id, product_type="dummy")
        return LiveProductRecord(
            product_id=product_id,
            family=DataFamily.SEVIRI,
            source=source,
            collection_title="Dummy collection",
            collection_rights=(),
            bbox=(0.0, 0.0, 1.0, 1.0),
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

    def test_germany_tensor_context_normalizes_mixed_channel_shapes_and_caches(self) -> None:
        anchor_time = datetime(2026, 4, 7, 8, 15, tzinfo=UTC)
        anchor_record = self._record("MSG-anchor", anchor_time)

        def _load_datasets(record: LiveProductRecord, dataset_names: tuple[str, ...], scope: str):
            self.assertEqual(scope, "germany")
            return {
                name: (
                    _FakeDataset(np.full((900, 1200), 22.0, dtype=np.float32))
                    if name == "HRV"
                    else _FakeDataset(np.full((68, 217), 31.0 if name == "VIS006" else 236.0 if name == "WV_062" else 252.0, dtype=np.float32))
                )
                for name in dataset_names
            }

        with TemporaryDirectory() as temp_dir:
            runtime = WorkbenchModelRuntime()
            runtime._cache_root = Path(temp_dir) / "workbench-model-cache"
            runtime._tensor_root = runtime._cache_root / "tensors"
            runtime._model_root = runtime._cache_root / "models"
            runtime._tensor_root.mkdir(parents=True, exist_ok=True)
            runtime._model_root.mkdir(parents=True, exist_ok=True)

            with (
                patch.object(runtime, "_resolve_context_record", return_value=anchor_record),
                patch("app.services.workbench_model_runtime.load_seviri_datasets", side_effect=_load_datasets) as load_mock,
            ):
                context = runtime.get_tensor_context(
                    anchor_record=anchor_record,
                    anchor_timestamp=anchor_time,
                    scope="germany",
                )
                cached = runtime.get_tensor_context(
                    anchor_record=anchor_record,
                    anchor_timestamp=anchor_time,
                    scope="germany",
                )

        self.assertEqual(context.tensor.shape, (12, 256, 256))
        self.assertEqual(context.fused_proxy.shape, (256, 256))
        self.assertGreater(float(np.mean(np.isfinite(context.fused_proxy))), 0.9)
        self.assertGreater(context.confidence, 0.0)
        self.assertIn("HRV", context.proxy_basis)
        self.assertEqual(load_mock.call_count, 1)
        self.assertIs(cached, context)

    def test_globe_tensor_context_uses_full_disk_source_and_skips_hrv(self) -> None:
        anchor_time = datetime(2026, 4, 7, 8, 15, tzinfo=UTC)
        anchor_record = self._record("MSG-anchor-globe", anchor_time)
        resolved_collections: list[str] = []
        loaded_channels: list[str] = []

        def _resolve_context_record(*, source, target_time, tolerance):
            del target_time, tolerance
            resolved_collections.append(source.collection_id)
            return anchor_record

        def _load_datasets(record: LiveProductRecord, dataset_names: tuple[str, ...], scope: str):
            self.assertEqual(record.product_id, anchor_record.product_id)
            self.assertEqual(scope, "globe")
            self.assertNotIn("HRV", dataset_names)
            loaded_channels.extend(dataset_names)
            return {name: _FakeDataset(np.full((68, 217), 240.0, dtype=np.float32)) for name in dataset_names}

        with TemporaryDirectory() as temp_dir:
            runtime = WorkbenchModelRuntime()
            runtime._cache_root = Path(temp_dir) / "workbench-model-cache"
            runtime._tensor_root = runtime._cache_root / "tensors"
            runtime._model_root = runtime._cache_root / "models"
            runtime._tensor_root.mkdir(parents=True, exist_ok=True)
            runtime._model_root.mkdir(parents=True, exist_ok=True)

            with (
                patch.object(runtime, "_resolve_context_record", side_effect=_resolve_context_record),
                patch("app.services.workbench_model_runtime.load_seviri_datasets", side_effect=_load_datasets),
            ):
                context = runtime.get_tensor_context(
                    anchor_record=anchor_record,
                    anchor_timestamp=anchor_time,
                    scope="globe",
                )

        self.assertEqual(context.tensor.shape, (9, 256, 256))
        self.assertNotIn("HRV", context.channel_names)
        self.assertTrue(all(collection == SEVIRI_FULL_DISK_SOURCE.collection_id for collection in resolved_collections))
        self.assertEqual(sorted(set(loaded_channels)), ["IR_108", "VIS006", "WV_062"])

    def test_germany_tensor_context_uses_full_disk_source_when_anchor_is_full_disk_fallback(self) -> None:
        anchor_time = datetime(2026, 4, 22, 7, 12, tzinfo=UTC)
        anchor_record = self._record(
            "MSG-anchor-germany-fallback",
            anchor_time,
            collection_id=SEVIRI_FULL_DISK_SOURCE.collection_id,
        )
        resolved_collections: list[str] = []
        requested_batches: list[tuple[str, ...]] = []

        def _resolve_context_record(*, source, target_time, tolerance):
            del target_time, tolerance
            resolved_collections.append(source.collection_id)
            return anchor_record

        def _load_datasets(record: LiveProductRecord, dataset_names: tuple[str, ...], scope: str):
            self.assertEqual(scope, "germany")
            self.assertEqual(record.product_id, anchor_record.product_id)
            requested_batches.append(dataset_names)
            self.assertNotIn("HRV", dataset_names)
            return {name: _FakeDataset(np.full((68, 217), 245.0, dtype=np.float32)) for name in dataset_names}

        with TemporaryDirectory() as temp_dir:
            runtime = WorkbenchModelRuntime()
            runtime._cache_root = Path(temp_dir) / "workbench-model-cache"
            runtime._tensor_root = runtime._cache_root / "tensors"
            runtime._model_root = runtime._cache_root / "models"
            runtime._tensor_root.mkdir(parents=True, exist_ok=True)
            runtime._model_root.mkdir(parents=True, exist_ok=True)

            with (
                patch.object(runtime, "_resolve_context_record", side_effect=_resolve_context_record),
                patch("app.services.workbench_model_runtime.load_seviri_datasets", side_effect=_load_datasets),
            ):
                context = runtime.get_tensor_context(
                    anchor_record=anchor_record,
                    anchor_timestamp=anchor_time,
                    scope="germany",
                )

        self.assertEqual(context.tensor.shape, (12, 256, 256))
        self.assertTrue(all(collection == SEVIRI_FULL_DISK_SOURCE.collection_id for collection in resolved_collections))
        self.assertEqual(len(requested_batches), 1)
        self.assertTrue(all("HRV" not in batch for batch in requested_batches))
        self.assertNotIn("HRV", context.channel_names)
        self.assertIn("VIS006", context.proxy_basis)

    def test_predict_uses_fast_proxy_when_onnx_is_unavailable(self) -> None:
        anchor_time = datetime(2026, 4, 7, 8, 15, tzinfo=UTC)
        anchor_record = self._record("MSG-anchor", anchor_time)

        def _load_datasets(record: LiveProductRecord, dataset_names: tuple[str, ...], scope: str):
            del record, scope
            return {
                name: (
                    _FakeDataset(np.full((900, 1200), 18.0, dtype=np.float32))
                    if name == "HRV"
                    else _FakeDataset(np.full((68, 217), 245.0, dtype=np.float32))
                )
                for name in dataset_names
            }

        with TemporaryDirectory() as temp_dir:
            runtime = WorkbenchModelRuntime()
            runtime._cache_root = Path(temp_dir) / "workbench-model-cache"
            runtime._tensor_root = runtime._cache_root / "tensors"
            runtime._prediction_root = runtime._cache_root / "predictions"
            runtime._model_root = runtime._cache_root / "models"
            runtime._tensor_root.mkdir(parents=True, exist_ok=True)
            runtime._prediction_root.mkdir(parents=True, exist_ok=True)
            runtime._model_root.mkdir(parents=True, exist_ok=True)

            with (
                patch.object(runtime, "_resolve_context_record", return_value=anchor_record),
                patch("app.services.workbench_model_runtime.load_seviri_datasets", side_effect=_load_datasets),
                patch("app.services.workbench_model_runtime.ort", None),
            ):
                prediction = runtime.predict(
                    compare_mode="sarah3",
                    anchor_record=anchor_record,
                    anchor_timestamp=anchor_time,
                    scope="germany",
                    confidence_floor=0.25,
                )
                cloud_mask_prediction = runtime.predict(
                    compare_mode="cloud_mask",
                    anchor_record=anchor_record,
                    anchor_timestamp=anchor_time,
                    scope="germany",
                    confidence_floor=0.25,
                )
                cloud_top_prediction = runtime.predict(
                    compare_mode="cloud_top",
                    anchor_record=anchor_record,
                    anchor_timestamp=anchor_time,
                    scope="germany",
                    confidence_floor=0.25,
                )
                cached_predictions = sorted(path.name for path in runtime._prediction_root.glob("*.npz"))

        self.assertEqual(prediction.proxy.shape, (256, 256))
        self.assertEqual(prediction.generation_backend, "fast_proxy")
        self.assertEqual(prediction.generation_method, "seviri_fast_proxy_sarah3")
        self.assertGreaterEqual(prediction.confidence, 0.25)
        self.assertGreaterEqual(prediction.generation_latency_ms, 0)
        self.assertEqual(cloud_mask_prediction.generation_method, "seviri_fast_proxy_cloud_mask")
        self.assertEqual(cloud_top_prediction.generation_method, "seviri_fast_proxy_cloud_top")
        self.assertFalse(np.allclose(cloud_mask_prediction.proxy, cloud_top_prediction.proxy))
        self.assertFalse(np.allclose(cloud_mask_prediction.proxy, prediction.proxy))
        self.assertEqual(len(cached_predictions), 3)
        self.assertTrue(any("-cloud_mask-" in name for name in cached_predictions))
        self.assertTrue(any("-cloud_top-" in name for name in cached_predictions))
        self.assertTrue(any("-sarah3-" in name for name in cached_predictions))

    def test_predict_uses_mode_specific_onnx_heads_and_confidence_vector(self) -> None:
        anchor_time = datetime(2026, 4, 7, 8, 15, tzinfo=UTC)
        anchor_record = self._record("MSG-anchor", anchor_time)

        def _load_datasets(record: LiveProductRecord, dataset_names: tuple[str, ...], scope: str):
            del record, scope
            return {
                name: (
                    _FakeDataset(np.full((900, 1200), 12.0, dtype=np.float32))
                    if name == "HRV"
                    else _FakeDataset(np.full((68, 217), 240.0, dtype=np.float32))
                )
                for name in dataset_names
            }

        with TemporaryDirectory() as temp_dir:
            runtime = WorkbenchModelRuntime()
            runtime._cache_root = Path(temp_dir) / "workbench-model-cache"
            runtime._tensor_root = runtime._cache_root / "tensors"
            runtime._prediction_root = runtime._cache_root / "predictions"
            runtime._model_root = runtime._cache_root / "models"
            runtime._tensor_root.mkdir(parents=True, exist_ok=True)
            runtime._prediction_root.mkdir(parents=True, exist_ok=True)
            runtime._model_root.mkdir(parents=True, exist_ok=True)

            with (
                patch.object(runtime, "_resolve_context_record", return_value=anchor_record),
                patch("app.services.workbench_model_runtime.load_seviri_datasets", side_effect=_load_datasets),
                patch.object(runtime, "_onnx_session", return_value=_FakeOnnxSession()),
                patch("app.services.workbench_model_runtime.ort", object()),
            ):
                cloud_mask_prediction = runtime.predict(
                    compare_mode="cloud_mask",
                    anchor_record=anchor_record,
                    anchor_timestamp=anchor_time,
                    scope="germany",
                    confidence_floor=0.2,
                )
                cloud_top_prediction = runtime.predict(
                    compare_mode="cloud_top",
                    anchor_record=anchor_record,
                    anchor_timestamp=anchor_time,
                    scope="germany",
                    confidence_floor=0.2,
                )
                sarah_prediction = runtime.predict(
                    compare_mode="sarah3",
                    anchor_record=anchor_record,
                    anchor_timestamp=anchor_time,
                    scope="germany",
                    confidence_floor=0.2,
                )

        self.assertEqual(cloud_mask_prediction.generation_backend, "onnx_model")
        self.assertEqual(cloud_top_prediction.generation_backend, "onnx_model")
        self.assertEqual(sarah_prediction.generation_backend, "onnx_model")
        self.assertAlmostEqual(cloud_mask_prediction.confidence, 0.61, places=2)
        self.assertAlmostEqual(cloud_top_prediction.confidence, 0.82, places=2)
        self.assertAlmostEqual(sarah_prediction.confidence, 0.73, places=2)
        self.assertAlmostEqual(float(np.mean(cloud_mask_prediction.proxy)), 0.8, places=3)
        self.assertAlmostEqual(float(np.mean(cloud_top_prediction.proxy)), 0.35, places=3)
        self.assertAlmostEqual(float(np.mean(sarah_prediction.proxy)), 0.55, places=3)

    def test_corrupt_tensor_cache_rebuilds_cleanly(self) -> None:
        anchor_time = datetime(2026, 4, 7, 8, 15, tzinfo=UTC)
        anchor_record = self._record("MSG-anchor", anchor_time)

        with TemporaryDirectory() as temp_dir:
            runtime = WorkbenchModelRuntime()
            runtime._cache_root = Path(temp_dir) / "workbench-model-cache"
            runtime._tensor_root = runtime._cache_root / "tensors"
            runtime._prediction_root = runtime._cache_root / "predictions"
            runtime._model_root = runtime._cache_root / "models"
            runtime._tensor_root.mkdir(parents=True, exist_ok=True)
            runtime._prediction_root.mkdir(parents=True, exist_ok=True)
            runtime._model_root.mkdir(parents=True, exist_ok=True)
            corrupt_path = runtime._tensor_cache_path(anchor_record.product_id, "germany")
            corrupt_path.write_bytes(b"broken")
            rebuilt = TensorCacheEntry(
                tensor=np.ones((12, 256, 256), dtype=np.float32),
                fused_proxy=np.ones((256, 256), dtype=np.float32),
                confidence=0.61,
                proxy_basis="recovered",
                channel_names=tuple(["IR_108"] * 12),
                scope="germany",
                anchor_timestamp=anchor_time,
                tensor_version=runtime._tensor_version,
            )

            with patch.object(runtime, "_build_tensor_context", return_value=rebuilt):
                context = runtime.get_tensor_context(
                    anchor_record=anchor_record,
                    anchor_timestamp=anchor_time,
                    scope="germany",
                )
                rebuilt_size = corrupt_path.stat().st_size

        self.assertEqual(context.scope, "germany")
        self.assertGreater(rebuilt_size, len(b"broken"))

    def test_corrupt_prediction_cache_rebuilds_cleanly(self) -> None:
        anchor_time = datetime(2026, 4, 7, 8, 15, tzinfo=UTC)
        anchor_record = self._record("MSG-anchor", anchor_time)
        context = TensorCacheEntry(
            tensor=np.ones((12, 256, 256), dtype=np.float32),
            fused_proxy=np.ones((256, 256), dtype=np.float32),
            confidence=0.55,
            proxy_basis="recovered",
            channel_names=tuple(["IR_108"] * 12),
            scope="germany",
            anchor_timestamp=anchor_time,
            tensor_version="seviri-256-v1",
        )

        with TemporaryDirectory() as temp_dir:
            runtime = WorkbenchModelRuntime()
            runtime._cache_root = Path(temp_dir) / "workbench-model-cache"
            runtime._tensor_root = runtime._cache_root / "tensors"
            runtime._prediction_root = runtime._cache_root / "predictions"
            runtime._model_root = runtime._cache_root / "models"
            runtime._tensor_root.mkdir(parents=True, exist_ok=True)
            runtime._prediction_root.mkdir(parents=True, exist_ok=True)
            runtime._model_root.mkdir(parents=True, exist_ok=True)
            corrupt_path = runtime._prediction_cache_path(
                anchor_record.product_id,
                "germany",
                "cloud_mask",
                runtime._fast_proxy_model_version("cloud_mask"),
            )
            corrupt_path.write_bytes(b"broken")

            with (
                patch.object(runtime, "get_tensor_context", return_value=context),
                patch.object(runtime, "_onnx_session", return_value=None),
                patch.object(
                    runtime,
                    "_build_fast_proxy_prediction",
                    return_value=(
                        np.full((256, 256), 0.42, dtype=np.float32),
                        0.71,
                        "seviri_fast_proxy_cloud_mask",
                        runtime._fast_proxy_model_version("cloud_mask"),
                    ),
                ),
            ):
                prediction = runtime.predict(
                    compare_mode="cloud_mask",
                    anchor_record=anchor_record,
                    anchor_timestamp=anchor_time,
                    scope="germany",
                    confidence_floor=0.2,
                )
                rebuilt_size = corrupt_path.stat().st_size

        self.assertEqual(prediction.generation_backend, "fast_proxy")
        self.assertAlmostEqual(prediction.confidence, 0.71, places=2)
        self.assertGreater(rebuilt_size, len(b"broken"))


if __name__ == "__main__":
    unittest.main()
