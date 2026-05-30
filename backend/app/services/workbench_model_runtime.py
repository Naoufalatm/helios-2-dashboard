from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Lock
from time import perf_counter

import numpy as np

try:
    import cv2  # type: ignore[import-not-found]
except Exception:  # pragma: no cover - optional acceleration path
    cv2 = None

try:
    import onnxruntime as ort  # type: ignore[import-not-found]
except Exception:  # pragma: no cover - optional acceleration path
    ort = None

from PIL import Image

from app.core.config import settings
from app.data.live_family_registry import LIVE_FAMILY_REGISTRY, LiveCollectionSource
from app.schemas.catalog import DataFamily
from app.services.cache_recovery import ManagedArtifactCache
from app.services.live_catalog_service import LiveProductRecord, live_catalog_service
from app.services.seviri_renderers import load_seviri_datasets

SEVIRI_FULL_DISK_SOURCE = LIVE_FAMILY_REGISTRY[DataFamily.SEVIRI].search_sources[0]
SEVIRI_RSS_SOURCE = LIVE_FAMILY_REGISTRY[DataFamily.SEVIRI].search_sources[1]
_MB = 1024 * 1024


@dataclass(frozen=True)
class TensorCacheEntry:
    tensor: np.ndarray
    fused_proxy: np.ndarray
    confidence: float
    proxy_basis: str
    channel_names: tuple[str, ...]
    scope: str
    anchor_timestamp: datetime
    tensor_version: str


@dataclass(frozen=True)
class PredictionCacheEntry:
    proxy: np.ndarray
    confidence: float
    version: str
    generation_backend: str
    generation_method: str


@dataclass(frozen=True)
class RuntimePrediction:
    proxy: np.ndarray
    confidence: float
    version: str
    proxy_basis: str
    generation_backend: str
    generation_method: str
    generation_latency_ms: int


class WorkbenchModelRuntime:
    def __init__(self) -> None:
        self._lock = Lock()
        self._tensor_cache: dict[str, TensorCacheEntry] = {}
        self._prediction_cache: dict[str, PredictionCacheEntry] = {}
        self._sessions: dict[str, object] = {}
        self._tensor_version = "seviri-256-v1"
        self._fast_proxy_version = "seviri-fast-proxy-v2"
        self._target_shape = (256, 256)
        self._cache_root = settings.artifact_root / "workbench-model-cache"
        self._tensor_root = self._cache_root / "tensors"
        self._prediction_root = self._cache_root / "predictions"
        self._model_root = self._cache_root / "models"
        self._tensor_cache_manager = ManagedArtifactCache(
            root_getter=lambda: self._tensor_root,
            min_free_bytes=512 * _MB,
            min_valid_files=32,
            namespace="workbench",
        )
        self._prediction_cache_manager = ManagedArtifactCache(
            root_getter=lambda: self._prediction_root,
            min_free_bytes=512 * _MB,
            min_valid_files=64,
            namespace="workbench",
        )
        self._tensor_root.mkdir(parents=True, exist_ok=True)
        self._prediction_root.mkdir(parents=True, exist_ok=True)
        self._model_root.mkdir(parents=True, exist_ok=True)

    def predict(
        self,
        *,
        compare_mode: str,
        anchor_record: LiveProductRecord,
        anchor_timestamp: datetime,
        scope: str,
        confidence_floor: float,
    ) -> RuntimePrediction:
        started = perf_counter()
        context = self.get_tensor_context(
            anchor_record=anchor_record,
            anchor_timestamp=anchor_timestamp,
            scope=scope,
        )
        session = self._onnx_session(scope)
        onnx_version = self._onnx_version(scope)
        if session is not None:
            cached = self._load_prediction_cache(
                product_id=anchor_record.product_id,
                scope=scope,
                compare_mode=compare_mode,
                version=onnx_version,
            )
            if cached is not None:
                return self._runtime_prediction_from_cache(cached, context.proxy_basis, started)

            prediction = self._predict_with_onnx(
                compare_mode=compare_mode,
                context=context,
                confidence_floor=confidence_floor,
                session=session,
            )
            if prediction is not None:
                proxy, confidence, generation_method, version = prediction
                cached = PredictionCacheEntry(
                    proxy=proxy.astype(np.float32),
                    confidence=round(float(confidence), 2),
                    version=version,
                    generation_backend="onnx_model",
                    generation_method=generation_method,
                )
                self._store_prediction_cache(
                    product_id=anchor_record.product_id,
                    scope=scope,
                    compare_mode=compare_mode,
                    entry=cached,
                )
                return self._runtime_prediction_from_cache(cached, context.proxy_basis, started)

        fast_proxy_version = self._fast_proxy_model_version(compare_mode)
        cached = self._load_prediction_cache(
            product_id=anchor_record.product_id,
            scope=scope,
            compare_mode=compare_mode,
            version=fast_proxy_version,
        )
        if cached is not None:
            return self._runtime_prediction_from_cache(cached, context.proxy_basis, started)

        proxy, confidence, generation_method, version = self._build_fast_proxy_prediction(
            compare_mode=compare_mode,
            context=context,
            confidence_floor=confidence_floor,
        )
        cached = PredictionCacheEntry(
            proxy=proxy.astype(np.float32),
            confidence=round(float(confidence), 2),
            version=version,
            generation_backend="fast_proxy",
            generation_method=generation_method,
        )
        self._store_prediction_cache(
            product_id=anchor_record.product_id,
            scope=scope,
            compare_mode=compare_mode,
            entry=cached,
        )
        return self._runtime_prediction_from_cache(cached, context.proxy_basis, started)

    def get_tensor_context(
        self,
        *,
        anchor_record: LiveProductRecord,
        anchor_timestamp: datetime,
        scope: str,
    ) -> TensorCacheEntry:
        key = self._tensor_cache_key(anchor_record.product_id, scope)
        with self._lock:
            cached = self._tensor_cache.get(key)
        if cached is not None:
            return cached

        disk_path = self._tensor_cache_manager.resolve_existing(
            canonical_name=self._tensor_cache_path(anchor_record.product_id, scope).name,
            legacy_globs=(),
            validator=lambda path: self._validate_tensor_cache_path(path, scope=scope),
            product_id=anchor_record.product_id,
        )
        if disk_path is not None:
            entry = self._read_tensor_cache_entry(disk_path)
            with self._lock:
                self._tensor_cache[key] = entry
            return entry

        entry = self._build_tensor_context(anchor_record=anchor_record, anchor_timestamp=anchor_timestamp, scope=scope)
        self._tensor_cache_manager.ensure_headroom(
            patterns=("*.npz",),
            validator=lambda path: self._validate_tensor_cache_path(path, scope=None),
            error_message="Workbench tensor cache could not restore enough free disk space.",
        )
        disk_path = self._tensor_cache_path(anchor_record.product_id, scope)
        self._tensor_cache_manager.write_atomic(
            disk_path,
            writer=lambda path: self._write_tensor_cache_entry(path, entry),
            product_id=anchor_record.product_id,
        )
        self._validate_tensor_cache_path(disk_path, scope=scope)
        with self._lock:
            self._tensor_cache[key] = entry
        return entry

    def _runtime_prediction_from_cache(
        self,
        entry: PredictionCacheEntry,
        proxy_basis: str,
        started: float,
    ) -> RuntimePrediction:
        return RuntimePrediction(
            proxy=entry.proxy,
            confidence=round(float(entry.confidence), 2),
            version=entry.version,
            proxy_basis=proxy_basis,
            generation_backend=entry.generation_backend,
            generation_method=entry.generation_method,
            generation_latency_ms=int(round((perf_counter() - started) * 1000)),
        )

    def _load_prediction_cache(
        self,
        *,
        product_id: str,
        scope: str,
        compare_mode: str,
        version: str,
    ) -> PredictionCacheEntry | None:
        key = self._prediction_cache_key(product_id, scope, compare_mode, version)
        with self._lock:
            cached = self._prediction_cache.get(key)
        if cached is not None:
            return cached

        path = self._prediction_cache_manager.resolve_existing(
            canonical_name=self._prediction_cache_path(product_id, scope, compare_mode, version).name,
            legacy_globs=(),
            validator=lambda candidate: self._validate_prediction_cache_path(candidate, version=version),
            product_id=product_id,
        )
        if path is None:
            return None

        entry = self._read_prediction_cache_entry(path)
        with self._lock:
            self._prediction_cache[key] = entry
        return entry

    def _store_prediction_cache(
        self,
        *,
        product_id: str,
        scope: str,
        compare_mode: str,
        entry: PredictionCacheEntry,
    ) -> None:
        key = self._prediction_cache_key(product_id, scope, compare_mode, entry.version)
        path = self._prediction_cache_path(product_id, scope, compare_mode, entry.version)
        self._prediction_cache_manager.ensure_headroom(
            patterns=("*.npz",),
            validator=lambda candidate: self._validate_prediction_cache_path(candidate, version=None),
            error_message="Workbench prediction cache could not restore enough free disk space.",
        )
        self._prediction_cache_manager.write_atomic(
            path,
            writer=lambda candidate: self._write_prediction_cache_entry(candidate, entry),
            product_id=product_id,
        )
        self._validate_prediction_cache_path(path, version=entry.version)
        with self._lock:
            self._prediction_cache[key] = entry

    def _build_tensor_context(
        self,
        *,
        anchor_record: LiveProductRecord,
        anchor_timestamp: datetime,
        scope: str,
    ) -> TensorCacheEntry:
        source = self._context_source(anchor_record=anchor_record, scope=scope)
        use_anchor_only_context = scope == "germany" and source.collection_id == SEVIRI_FULL_DISK_SOURCE.collection_id
        target_times = [anchor_timestamp - timedelta(minutes=30), anchor_timestamp - timedelta(minutes=15), anchor_timestamp]
        time_weights = [0.2, 0.3, 0.5]
        tolerance = timedelta(minutes=12 if scope == "germany" else 20)
        base_channels: list[tuple[str, float]] = [("IR_108", 0.42), ("WV_062", 0.23), ("VIS006", 0.12)]
        use_hrv_channel = self._should_use_hrv_channel(scope=scope, source=source)
        if scope == "germany":
            base_channels.append(("HRV", 0.23))
        requested_channel_names = tuple(
            dataset_name for dataset_name, _weight in base_channels if dataset_name != "HRV" or use_hrv_channel
        )

        solar_factor = self._solar_factor(anchor_timestamp)
        visible_multiplier = 0.18 + (0.82 * solar_factor)
        records: list[LiveProductRecord] = []
        for index, target_time in enumerate(target_times):
            if index == len(target_times) - 1 or use_anchor_only_context:
                records.append(anchor_record)
                continue
            resolved = self._resolve_context_record(source=source, target_time=target_time, tolerance=tolerance)
            records.append(resolved or anchor_record)

        tensor_planes: list[np.ndarray] = []
        valid_planes: list[np.ndarray] = []
        weight_planes: list[np.ndarray] = []
        expected_weight = 0.0
        used_weight = 0.0
        valid_coverages: list[float] = []
        available_channels: list[str] = []
        channel_labels: list[str] = []
        loaded_dataset_cache: dict[str, dict[str, object]] = {}

        for time_weight, record in zip(time_weights, records, strict=False):
            loaded_datasets = loaded_dataset_cache.get(record.product_id)
            if loaded_datasets is None:
                try:
                    loaded_datasets = load_seviri_datasets(record, requested_channel_names, scope=scope)
                except Exception:
                    loaded_datasets = {}
                loaded_dataset_cache[record.product_id] = loaded_datasets
            for dataset_name, channel_weight in base_channels:
                effective_weight = channel_weight
                if dataset_name in {"VIS006", "HRV"}:
                    effective_weight *= visible_multiplier
                expected_weight += time_weight * effective_weight
                channel_label = dataset_name
                if dataset_name == "HRV" and not use_hrv_channel:
                    channel_label = "HRV_MISSING"
                channel_labels.append(channel_label)

                try:
                    if dataset_name == "HRV" and not use_hrv_channel:
                        raise RuntimeError("HRV is intentionally skipped for Germany full-disc fallback tensors.")
                    dataset = loaded_datasets.get(dataset_name)
                    if dataset is None:
                        raise RuntimeError(f"{dataset_name} was not loaded for {record.product_id}.")
                    values = np.asarray(dataset.values, dtype=np.float32)
                    if values.ndim == 3:
                        values = values[0]
                    resized = self._resize_to_grid(values)
                    normalized = self._normalize_channel(resized, dataset_name)
                except Exception:
                    normalized = np.full(self._target_shape, np.nan, dtype=np.float32)

                valid = np.isfinite(normalized)
                plane_weight = np.full(self._target_shape, time_weight * effective_weight, dtype=np.float32)
                plane_weight[~valid] = 0.0
                tensor_planes.append(np.nan_to_num(normalized, nan=0.0).astype(np.float32))
                valid_planes.append(valid.astype(np.float32))
                weight_planes.append(plane_weight)
                if np.any(valid):
                    used_weight += time_weight * effective_weight
                    valid_coverages.append(float(np.mean(valid)))
                    if dataset_name not in available_channels:
                        available_channels.append(dataset_name)

        if not tensor_planes:
            raise RuntimeError("The SEVIRI workbench runtime could not build a model input stack.")

        tensor = np.stack(tensor_planes, axis=0)
        valid_stack = np.stack(valid_planes, axis=0)
        weight_stack = np.stack(weight_planes, axis=0)
        weighted_sum = np.sum(tensor * weight_stack, axis=0)
        weight_sum = np.sum(weight_stack, axis=0)
        fused_proxy = np.where(weight_sum > 0, weighted_sum / np.maximum(weight_sum, 1e-6), np.nan)
        fused_proxy = np.clip(fused_proxy, 0.0, 1.0).astype(np.float32)

        valid_pixels = float(np.mean(np.isfinite(fused_proxy)))
        coverage_score = sum(valid_coverages) / len(valid_coverages) if valid_coverages else 0.0
        contribution_score = used_weight / max(expected_weight, 1e-6)
        confidence = min(0.95, 0.28 + (0.42 * contribution_score) + (0.22 * coverage_score) + (0.08 * valid_pixels))
        confidence = round(confidence, 2)
        proxy_basis = (
            f"256x256 SEVIRI tensor stack using {', '.join(available_channels) if available_channels else 'fallback channels'} "
            f"across T-30, T-15, and T0"
        )

        return TensorCacheEntry(
            tensor=tensor,
            fused_proxy=fused_proxy,
            confidence=confidence,
            proxy_basis=proxy_basis,
            channel_names=tuple(channel_labels),
            scope=scope,
            anchor_timestamp=anchor_timestamp.astimezone(UTC),
            tensor_version=self._tensor_version,
        )

    def _context_source(self, *, anchor_record: LiveProductRecord, scope: str) -> LiveCollectionSource:
        if scope == "germany" and anchor_record.source.collection_id == SEVIRI_FULL_DISK_SOURCE.collection_id:
            return SEVIRI_FULL_DISK_SOURCE
        if scope == "germany":
            return SEVIRI_RSS_SOURCE
        return SEVIRI_FULL_DISK_SOURCE

    def _should_use_hrv_channel(self, *, scope: str, source: LiveCollectionSource) -> bool:
        if scope != "germany":
            return False
        return source.collection_id != SEVIRI_FULL_DISK_SOURCE.collection_id

    def _build_fast_proxy_prediction(
        self,
        *,
        compare_mode: str,
        context: TensorCacheEntry,
        confidence_floor: float,
    ) -> tuple[np.ndarray, float, str, str]:
        proxy = self._mode_specific_fast_proxy(compare_mode=compare_mode, context=context)
        confidence = min(
            0.97,
            max(
                confidence_floor,
                context.confidence + {"cloud_mask": 0.03, "cloud_top": 0.04, "sarah3": 0.02}[compare_mode],
            ),
        )
        return (
            proxy,
            confidence,
            f"seviri_fast_proxy_{compare_mode}",
            self._fast_proxy_model_version(compare_mode),
        )

    def _mode_specific_fast_proxy(self, *, compare_mode: str, context: TensorCacheEntry) -> np.ndarray:
        recent_ir = self._latest_channel(context, "IR_108")
        recent_wv = self._latest_channel(context, "WV_062")
        weighted_ir = self._weighted_channel(context, "IR_108")
        weighted_wv = self._weighted_channel(context, "WV_062")
        visible_detail = self._visible_detail(context)

        if compare_mode == "cloud_mask":
            temporal_contrast = np.abs(recent_ir - weighted_ir)
            proxy = (
                0.46 * recent_ir
                + 0.24 * recent_wv
                + 0.20 * visible_detail
                + 0.10 * temporal_contrast
            )
            proxy = np.clip((proxy - 0.14) / 0.72, 0.0, 1.0)
            return proxy.astype(np.float32)

        if compare_mode == "cloud_top":
            deep_cloud_core = np.maximum(recent_ir, (0.82 * recent_wv) + (0.18 * weighted_wv))
            temporal_peak = np.maximum.reduce([recent_ir, weighted_ir, recent_wv])
            proxy = (
                0.58 * deep_cloud_core
                + 0.24 * recent_wv
                + 0.12 * temporal_peak
                + 0.06 * visible_detail
            )
            proxy = np.clip(np.power(np.clip(proxy, 0.0, 1.0), 1.12), 0.0, 1.0)
            return proxy.astype(np.float32)

        solar_factor = self._solar_factor(context.anchor_timestamp)
        cloud_opacity = np.clip((0.62 * weighted_ir) + (0.23 * weighted_wv) + (0.15 * visible_detail), 0.0, 1.0)
        proxy = np.clip((1.0 - (0.84 * cloud_opacity)) * (0.08 + (0.92 * solar_factor)), 0.0, 1.0)
        return proxy.astype(np.float32)

    def _latest_channel(self, context: TensorCacheEntry, dataset_name: str) -> np.ndarray:
        stack = self._channel_stack(context, dataset_name)
        if stack.size == 0:
            return np.zeros(self._target_shape, dtype=np.float32)
        return np.asarray(stack[-1], dtype=np.float32)

    def _weighted_channel(self, context: TensorCacheEntry, dataset_name: str) -> np.ndarray:
        stack = self._channel_stack(context, dataset_name)
        if stack.size == 0:
            return np.zeros(self._target_shape, dtype=np.float32)
        weights = np.linspace(1.0, float(stack.shape[0]), stack.shape[0], dtype=np.float32)
        weights /= np.sum(weights)
        return np.tensordot(weights, stack, axes=(0, 0)).astype(np.float32)

    def _visible_detail(self, context: TensorCacheEntry) -> np.ndarray:
        visible = self._weighted_channel(context, "VIS006")
        if "HRV" not in context.channel_names:
            return visible
        return np.clip((0.55 * visible) + (0.45 * self._weighted_channel(context, "HRV")), 0.0, 1.0).astype(np.float32)

    def _channel_stack(self, context: TensorCacheEntry, dataset_name: str) -> np.ndarray:
        indices = [index for index, label in enumerate(context.channel_names) if label == dataset_name]
        if not indices:
            return np.empty((0, *self._target_shape), dtype=np.float32)
        return np.asarray(context.tensor[np.asarray(indices, dtype=np.int64)], dtype=np.float32)

    def _predict_with_onnx(
        self,
        *,
        compare_mode: str,
        context: TensorCacheEntry,
        confidence_floor: float,
        session=None,
    ) -> tuple[np.ndarray, float, str, str] | None:
        if ort is None:
            return None

        if session is None:
            session = self._onnx_session(context.scope)
        if session is None:
            return None

        try:
            input_name = session.get_inputs()[0].name
            outputs = session.run(None, {input_name: context.tensor[None, :, :, :].astype(np.float32)})
            output_names = [item.name for item in session.get_outputs()]
        except Exception:
            return None

        named_outputs = {name: value for name, value in zip(output_names, outputs, strict=False)}
        mode_key = {
            "cloud_mask": "cloud_mask",
            "cloud_top": "cloud_top",
            "sarah3": "sarah_sis",
        }[compare_mode]
        prediction = named_outputs.get(mode_key)
        confidence_output = named_outputs.get("confidence")
        if prediction is None or confidence_output is None:
            return None

        proxy = np.asarray(prediction, dtype=np.float32)
        if proxy.ndim == 4:
            proxy = proxy[0, 0]
        elif proxy.ndim == 3:
            proxy = proxy[0]
        proxy = np.clip(proxy, 0.0, 1.0)

        confidence_values = np.asarray(confidence_output, dtype=np.float32).reshape(-1)
        confidence_index = {"cloud_mask": 0, "cloud_top": 1, "sarah3": 2}[compare_mode]
        confidence = float(confidence_values[min(confidence_index, len(confidence_values) - 1)])
        if confidence < confidence_floor:
            return None
        return proxy, confidence, f"seviri_multitask_onnx_{compare_mode}", self._onnx_version(context.scope)

    def _onnx_session(self, scope: str):
        if ort is None:
            return None
        with self._lock:
            cached = self._sessions.get(scope)
        if cached is not None:
            return cached

        model_path = self._model_path(scope)
        if not model_path.exists():
            return None

        available = ort.get_available_providers()
        providers = [provider for provider in ("OpenVINOExecutionProvider", "CPUExecutionProvider") if provider in available]
        if not providers:
            return None

        try:
            session = ort.InferenceSession(str(model_path), providers=providers)
        except Exception:
            return None

        with self._lock:
            self._sessions[scope] = session
        return session

    def _resolve_context_record(
        self,
        *,
        source,
        target_time: datetime,
        tolerance: timedelta,
    ) -> LiveProductRecord | None:
        candidates = live_catalog_service._search_records(
            source,
            dtstart=target_time - tolerance,
            dtend=target_time + tolerance,
            count=12,
        )
        if not candidates:
            expanded = max(tolerance * 4, timedelta(hours=4))
            candidates = live_catalog_service._search_records(
                source,
                dtstart=target_time - expanded,
                dtend=target_time + expanded,
                count=24,
            )
        if not candidates:
            return None
        return min(candidates, key=lambda item: abs((item.sensing_time.astimezone(UTC) - target_time).total_seconds()))

    def _resize_to_grid(self, values: np.ndarray) -> np.ndarray:
        clean = np.asarray(values, dtype=np.float32)
        if clean.shape == self._target_shape:
            return clean

        finite_mask = np.isfinite(clean).astype(np.uint8)
        filled = np.nan_to_num(clean, nan=0.0).astype(np.float32)
        height, width = self._target_shape

        if cv2 is not None:
            resized = cv2.resize(filled, (width, height), interpolation=cv2.INTER_AREA).astype(np.float32)
            resized_mask = cv2.resize(finite_mask, (width, height), interpolation=cv2.INTER_NEAREST)
            resized[resized_mask == 0] = np.nan
            return resized

        image = Image.fromarray(filled)
        resized = np.asarray(image.resize((width, height), Image.Resampling.BOX), dtype=np.float32).copy()
        mask_image = Image.fromarray((finite_mask * 255).astype(np.uint8))
        resized_mask = np.asarray(mask_image.resize((width, height), Image.Resampling.NEAREST), dtype=np.uint8).copy()
        resized[resized_mask == 0] = np.nan
        return resized

    def _normalize_channel(self, values: np.ndarray, dataset_name: str) -> np.ndarray:
        if dataset_name == "WV_062":
            return np.clip((246.0 - values) / 28.0, 0.0, 1.0)
        if dataset_name in {"HRV", "VIS006"}:
            return np.clip(values / 75.0, 0.0, 1.0)
        return np.clip((284.0 - values) / 36.0, 0.0, 1.0)

    def _read_tensor_cache_entry(self, path: Path) -> TensorCacheEntry:
        with np.load(path, allow_pickle=False) as payload:
            return TensorCacheEntry(
                tensor=np.asarray(payload["tensor"], dtype=np.float32),
                fused_proxy=np.asarray(payload["fused_proxy"], dtype=np.float32),
                confidence=float(payload["confidence"][0]),
                proxy_basis=str(payload["proxy_basis"][0]),
                channel_names=tuple(str(item) for item in payload["channel_names"].tolist()),
                scope=str(payload["scope"][0]),
                anchor_timestamp=datetime.fromisoformat(str(payload["anchor_timestamp"][0])).astimezone(UTC),
                tensor_version=str(payload["tensor_version"][0]),
            )

    def _write_tensor_cache_entry(self, path: Path, entry: TensorCacheEntry) -> None:
        with path.open("wb") as handle:
            np.savez(
                handle,
                tensor=entry.tensor.astype(np.float32),
                fused_proxy=entry.fused_proxy.astype(np.float32),
                confidence=np.array([entry.confidence], dtype=np.float32),
                proxy_basis=np.array([entry.proxy_basis]),
                channel_names=np.array(entry.channel_names),
                scope=np.array([entry.scope]),
                anchor_timestamp=np.array([entry.anchor_timestamp.isoformat()]),
                tensor_version=np.array([entry.tensor_version]),
            )

    def _validate_tensor_cache_path(self, path: Path, *, scope: str | None) -> None:
        entry = self._read_tensor_cache_entry(path)
        if entry.tensor.ndim != 3 or entry.tensor.shape[0] <= 0 or entry.tensor.shape[1:] != self._target_shape:
            raise RuntimeError(f"Tensor cache {path.name} had the wrong tensor shape.")
        if entry.fused_proxy.shape != self._target_shape:
            raise RuntimeError(f"Tensor cache {path.name} had the wrong fused proxy shape.")
        if not np.isfinite(entry.confidence):
            raise RuntimeError(f"Tensor cache {path.name} had a non-finite confidence score.")
        if not entry.proxy_basis:
            raise RuntimeError(f"Tensor cache {path.name} was missing a proxy basis.")
        if not entry.channel_names:
            raise RuntimeError(f"Tensor cache {path.name} was missing channel labels.")
        if entry.tensor_version != self._tensor_version:
            raise RuntimeError(f"Tensor cache {path.name} did not match {self._tensor_version}.")
        if scope is not None and entry.scope != scope:
            raise RuntimeError(f"Tensor cache {path.name} did not match scope {scope}.")

    def _read_prediction_cache_entry(self, path: Path) -> PredictionCacheEntry:
        with np.load(path, allow_pickle=False) as payload:
            return PredictionCacheEntry(
                proxy=np.asarray(payload["proxy"], dtype=np.float32),
                confidence=float(payload["confidence"][0]),
                version=str(payload["version"][0]),
                generation_backend=str(payload["generation_backend"][0]),
                generation_method=str(payload["generation_method"][0]),
            )

    def _write_prediction_cache_entry(self, path: Path, entry: PredictionCacheEntry) -> None:
        with path.open("wb") as handle:
            np.savez(
                handle,
                proxy=entry.proxy.astype(np.float32),
                confidence=np.array([entry.confidence], dtype=np.float32),
                version=np.array([entry.version]),
                generation_backend=np.array([entry.generation_backend]),
                generation_method=np.array([entry.generation_method]),
            )

    def _validate_prediction_cache_path(self, path: Path, *, version: str | None) -> None:
        entry = self._read_prediction_cache_entry(path)
        if entry.proxy.shape != self._target_shape:
            raise RuntimeError(f"Prediction cache {path.name} had the wrong proxy shape.")
        if not np.isfinite(entry.confidence):
            raise RuntimeError(f"Prediction cache {path.name} had a non-finite confidence score.")
        if not entry.generation_backend or not entry.generation_method:
            raise RuntimeError(f"Prediction cache {path.name} was missing generation metadata.")
        if version is not None and entry.version != version:
            raise RuntimeError(f"Prediction cache {path.name} did not match {version}.")

    def _tensor_cache_key(self, product_id: str, scope: str) -> str:
        return f"{self._safe_name(product_id)}:{scope}:{self._tensor_version}"

    def _cache_subdir(self, name: str) -> Path:
        path = self._cache_root / name
        path.mkdir(parents=True, exist_ok=True)
        if name == "tensors":
            self._tensor_root = path
        elif name == "predictions":
            self._prediction_root = path
        elif name == "models":
            self._model_root = path
        return path

    def _tensor_cache_path(self, product_id: str, scope: str) -> Path:
        return self._cache_subdir("tensors") / f"{self._safe_name(product_id)}-{scope}-{self._tensor_version}.npz"

    def _prediction_cache_key(self, product_id: str, scope: str, compare_mode: str, version: str) -> str:
        return f"{self._safe_name(product_id)}:{scope}:{compare_mode}:{version}"

    def _prediction_cache_path(self, product_id: str, scope: str, compare_mode: str, version: str) -> Path:
        safe_version = self._safe_name(version)
        return self._cache_subdir("predictions") / f"{self._safe_name(product_id)}-{scope}-{compare_mode}-{safe_version}.npz"

    def _model_path(self, scope: str) -> Path:
        return self._cache_subdir("models") / f"seviri-multitask-{scope}.onnx"

    def _onnx_version(self, scope: str) -> str:
        return f"seviri-multitask-onnx-{scope}-v1"

    def _fast_proxy_model_version(self, compare_mode: str) -> str:
        return f"{self._fast_proxy_version}-{compare_mode}"

    def _safe_name(self, value: str) -> str:
        return value.replace(":", "_").replace("/", "_").replace("\\", "_").replace(".", "_").replace(" ", "_")

    def _solar_factor(self, timestamp: datetime) -> float:
        hour = timestamp.hour + (timestamp.minute / 60)
        return max(0.0, np.cos((hour - 12.0) * np.pi / 12.0))


workbench_model_runtime = WorkbenchModelRuntime()
