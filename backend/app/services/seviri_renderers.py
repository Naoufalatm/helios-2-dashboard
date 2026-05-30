from __future__ import annotations

import io
from abc import ABC, abstractmethod
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image
from pyresample import create_area_def
from satpy import Scene

from app.core.config import settings
from app.core.spatial import EUROPE_CONTEXT_BBOX, VALIDATED_GERMANY_RENDER_BBOX
from app.services.cache_recovery import ManagedArtifactCache
from app.services.eumetsat_client import eumetsat_client
from app.services.live_catalog_service import LiveProductRecord

_MB = 1024 * 1024
_GB = 1024 * 1024 * 1024
_GERMANY_RESAMPLE_RADIUS_METERS = 16_000

SEVIRI_NATIVE_CACHE = ManagedArtifactCache(
    root_getter=lambda: settings.artifact_root / "seviri-native-cache",
    min_free_bytes=1 * _GB,
    min_valid_files=4,
    namespace="seviri",
    max_cached_files=8,
)
SEVIRI_RENDER_CACHE = ManagedArtifactCache(
    root_getter=lambda: settings.artifact_root / "seviri-render-cache",
    min_free_bytes=512 * _MB,
    min_valid_files=16,
    namespace="seviri",
    max_cached_files=24,
)


class _SeviriRenderer(ABC):
    pipeline_id = "seviri-generic"

    def __init__(self) -> None:
        self._cache_root = None

    @property
    @abstractmethod
    def dataset_name(self) -> str:
        raise NotImplementedError

    @property
    def output_width(self) -> int:
        return 1480

    @property
    def germany_shape(self) -> tuple[int, int]:
        return 800, 1240

    @property
    def germany_render_mode(self) -> str:
        return "crop"

    def pipeline_id_for_scope(self, scope: str) -> str:
        return f"{self.pipeline_id}-germany-crop" if scope == "germany" else f"{self.pipeline_id}-full-disc"

    def render(self, record: LiveProductRecord, *, scope: str) -> bytes:
        return self._render_for_product(
            product_id=record.product_id,
            scope=scope,
            source_supplier=lambda: _ensure_native_path(record, dataset_name=self.dataset_name),
        )

    def render_cached_product(self, product_id: str, *, scope: str) -> bytes:
        return self._render_for_product(
            product_id=product_id,
            scope=scope,
            source_supplier=lambda: _cached_native_path(product_id, dataset_name=self.dataset_name),
        )

    def _render_for_product(self, *, product_id: str, scope: str, source_supplier) -> bytes:
        cache_name = self._render_cache_name(product_id, scope)
        cached = SEVIRI_RENDER_CACHE.resolve_existing(
            canonical_name=cache_name,
            legacy_globs=(cache_name,),
            validator=lambda path: self._validate_render_cache_path(path, scope=scope),
            product_id=product_id,
        )
        if cached is not None:
            return cached.read_bytes()

        source_path = source_supplier()
        rendered_path = SEVIRI_RENDER_CACHE.ensure_valid_file(
            canonical_name=cache_name,
            legacy_globs=(cache_name,),
            patterns=("*.png",),
            validator=lambda path: self._validate_render_cache_path(path, scope=scope),
            writer=lambda path: self._render_to_cache(source_path, path, scope=scope),
            product_id=product_id,
            error_message=f"SEVIRI render cache recovery failed for {product_id}.",
        )
        return rendered_path.read_bytes()

    def _render_to_cache(self, source_path: Path, destination: Path, *, scope: str) -> None:
        scene = Scene(reader="seviri_l1b_native", filenames=[str(source_path)])
        scene.load([self.dataset_name])
        if scope == "germany":
            scene = self._prepare_germany_scene(scene)
        temp_path = destination.with_suffix(".tmp.png")
        prepared = self._render_scene(scene, temp_path)
        prepared = self._normalize_germany_output(prepared, scope=scope)
        self._validate_rendered_output(prepared, scope=scope)
        if prepared.width > self.output_width:
            ratio = self.output_width / prepared.width
            prepared = prepared.resize(
                (self.output_width, max(1, int(prepared.height * ratio))),
                Image.Resampling.LANCZOS,
            )
        buffer = io.BytesIO()
        prepared.save(buffer, format="PNG", optimize=True)
        destination.write_bytes(buffer.getvalue())
        temp_path.unlink(missing_ok=True)

    def _render_cache_name(self, product_id: str, scope: str) -> str:
        return f"{self._safe_name(product_id)}-{self.pipeline_id_for_scope(scope)}.png"

    def _validate_render_cache_path(self, path: Path, *, scope: str) -> None:
        with Image.open(path) as image:
            prepared = image.convert("RGBA")
            if prepared.width <= 0 or prepared.height <= 0:
                raise RuntimeError(f"SEVIRI render cache {path.name} had no visible dimensions.")
            self._validate_rendered_output(prepared, scope=scope)

    def _render_scene(self, scene: Scene, temp_path: Path) -> Image.Image:
        scene.save_dataset(self.dataset_name, filename=str(temp_path))
        with Image.open(temp_path) as image:
            return image.convert("RGBA").copy()

    def _colorize_field(
        self,
        values: np.ndarray,
        *,
        value_min: float,
        value_max: float,
        gamma: float = 1.0,
        color_stops: np.ndarray | None = None,
    ) -> Image.Image:
        clean = np.where(np.isfinite(values), values, np.nan)
        normalized = np.clip((clean - value_min) / max(value_max - value_min, 1e-6), 0.0, 1.0)
        if gamma != 1.0:
            normalized = np.power(normalized, gamma)

        stops = color_stops if color_stops is not None else self._viridis_stops()
        positions = np.linspace(0.0, 1.0, len(stops))
        channels = [
            np.interp(np.nan_to_num(normalized, nan=0.0), positions, stops[:, channel]) for channel in range(3)
        ]
        rgb = np.stack(channels, axis=-1).astype(np.uint8)
        alpha = np.where(np.isfinite(clean), 255, 0).astype(np.uint8)
        return Image.fromarray(np.dstack([rgb, alpha]), mode="RGBA")

    def _viridis_stops(self) -> np.ndarray:
        return np.array(
            [
                [68, 1, 84],
                [71, 44, 122],
                [59, 81, 139],
                [44, 113, 142],
                [33, 144, 141],
                [39, 173, 129],
                [92, 200, 99],
                [170, 220, 50],
                [253, 231, 37],
            ],
            dtype=float,
        )

    def _validate_germany_bbox(self) -> None:
        _validated_germany_bbox()

    def _prepare_germany_scene(self, scene: Scene) -> Scene:
        self._validate_germany_bbox()
        if self.germany_render_mode == "resample":
            return _resample_germany_scene(scene, self.germany_shape)
        return scene.crop(ll_bbox=_interactive_germany_preview_bbox())

    def _normalize_germany_output(self, image: Image.Image, *, scope: str) -> Image.Image:
        if scope != "germany" or self.germany_render_mode != "crop":
            return image
        target_height, target_width = self.germany_shape
        target_size = (target_width, target_height)
        if image.size == target_size:
            return image
        return image.resize(target_size, Image.Resampling.BILINEAR)

    def _validate_rendered_output(self, image: Image.Image, *, scope: str) -> None:
        if scope != "germany" or self.germany_render_mode != "crop":
            return
        alpha = np.asarray(image.convert("RGBA"))[:, :, 3]
        transparent_fraction = float(np.mean(alpha == 0))
        if transparent_fraction > 0.18:
            raise RuntimeError(
                "The Germany SEVIRI render contains too much transparent area and does not match the validated RSS crop output."
            )

    def _safe_name(self, value: str) -> str:
        return value.replace(":", "_").replace("/", "_").replace("\\", "_").replace(".", "_").replace(" ", "_")


class SeviriIRRenderer(_SeviriRenderer):
    pipeline_id = "seviri-ir108-enhanced"
    dataset_name = "IR_108"

    def _render_scene(self, scene: Scene, temp_path: Path) -> Image.Image:
        dataset = scene[self.dataset_name]
        values = np.asarray(dataset.values, dtype=np.float32)
        return self._colorize_field(
            values,
            value_min=218.0,
            value_max=298.0,
            gamma=0.94,
            color_stops=np.array(
                [
                    [48, 11, 77],
                    [63, 22, 107],
                    [49, 65, 138],
                    [35, 109, 143],
                    [32, 150, 141],
                    [78, 188, 115],
                    [169, 220, 58],
                    [247, 236, 92],
                ],
                dtype=float,
            ),
        )


class SeviriWVRenderer(_SeviriRenderer):
    pipeline_id = "seviri-wv062-enhanced"
    dataset_name = "WV_062"

    def _render_scene(self, scene: Scene, temp_path: Path) -> Image.Image:
        dataset = scene[self.dataset_name]
        values = np.asarray(dataset.values, dtype=np.float32)
        return self._colorize_field(
            values,
            value_min=218.0,
            value_max=250.0,
            gamma=0.88,
            color_stops=np.array(
                [
                    [41, 14, 84],
                    [52, 37, 122],
                    [44, 82, 143],
                    [40, 126, 150],
                    [44, 168, 141],
                    [101, 204, 115],
                    [201, 228, 80],
                    [248, 241, 120],
                ],
                dtype=float,
            ),
        )


class SeviriNaturalColorRenderer(_SeviriRenderer):
    pipeline_id = "seviri-natural-color-native"
    dataset_name = "natural_color"


class SeviriHRVRenderer(_SeviriRenderer):
    pipeline_id = "seviri-hrv-enhanced"
    dataset_name = "HRV"

    @property
    def germany_render_mode(self) -> str:
        return "resample"

    def _render_scene(self, scene: Scene, temp_path: Path) -> Image.Image:
        dataset = scene[self.dataset_name]
        values = np.asarray(dataset.values, dtype=np.float32)
        return self._colorize_field(
            values,
            value_min=0.0,
            value_max=78.0,
            gamma=0.78,
            color_stops=np.array(
                [
                    [22, 28, 68],
                    [33, 53, 112],
                    [33, 96, 146],
                    [39, 144, 149],
                    [61, 184, 132],
                    [149, 214, 100],
                    [241, 230, 112],
                ],
                dtype=float,
            ),
        )


SEVIRI_RENDERERS = {
    "ir": SeviriIRRenderer(),
    "wv": SeviriWVRenderer(),
    "natural": SeviriNaturalColorRenderer(),
    "hrv": SeviriHRVRenderer(),
}


def _validated_germany_bbox() -> tuple[float, float, float, float]:
    lon_min, lat_min, lon_max, lat_max = settings.germany_bbox
    expected = VALIDATED_GERMANY_RENDER_BBOX
    if any(abs(value - reference) > 1e-6 for value, reference in zip((lon_min, lat_min, lon_max, lat_max), expected, strict=True)):
        raise RuntimeError("The configured Germany bbox does not match the validated RSS workflow footprint.")
    return settings.germany_bbox


@lru_cache(maxsize=4)
def _germany_area_def(shape: tuple[int, int]):
    return create_area_def(
        "helios_germany_standardized",
        {"proj": "latlong", "datum": "WGS84"},
        area_extent=_validated_germany_bbox(),
        shape=shape,
        units="degrees",
    )


@lru_cache(maxsize=4)
def _europe_area_def(shape: tuple[int, int]):
    return create_area_def(
        "helios_europe_context",
        {"proj": "latlong", "datum": "WGS84"},
        area_extent=_interactive_germany_preview_bbox(),
        shape=shape,
        units="degrees",
    )


def _ensure_native_path(record: LiveProductRecord, *, dataset_name: str) -> Path:
    for link in record.entry_links:
        title = str(link.get("title") or "")
        href = str(link.get("href") or "")
        if not title.lower().endswith(".nat") or not href:
            continue
        canonical_name = _native_cache_name(record.product_id, title)
        legacy_globs = _native_cache_legacy_globs(record.product_id)
        return SEVIRI_NATIVE_CACHE.ensure_valid_file(
            canonical_name=canonical_name,
            legacy_globs=legacy_globs,
            patterns=("*.nat",),
            validator=lambda path: _validate_native_path(path, dataset_name=dataset_name),
            writer=lambda path: eumetsat_client.download_to_path(href, path),
            product_id=record.product_id,
            error_message=f"SEVIRI native cache recovery failed for {record.product_id}.",
        )
    raise RuntimeError("No native SEVIRI payload entry was available for rendering.")


def _cached_native_path(product_id: str, *, dataset_name: str) -> Path:
    cached = SEVIRI_NATIVE_CACHE.resolve_existing(
        canonical_name=_native_cache_name(product_id),
        legacy_globs=_native_cache_legacy_globs(product_id),
        validator=lambda path: _validate_native_path(path, dataset_name=dataset_name),
        product_id=product_id,
    )
    if cached is None:
        raise RuntimeError(f"No valid SEVIRI native cache was available for {product_id}.")
    return cached


def _validate_native_path(path: Path, *, dataset_name: str) -> None:
    scene = Scene(reader="seviri_l1b_native", filenames=[str(path)])
    scene.load([dataset_name])
    values = np.asarray(scene[dataset_name].values, dtype=np.float32)
    if values.size <= 0:
        raise RuntimeError(f"SEVIRI native cache {path.name} had no {dataset_name} payload.")
    if not np.any(np.isfinite(values)):
        raise RuntimeError(f"SEVIRI native cache {path.name} contained no finite {dataset_name} values.")


def load_seviri_datasets(record: LiveProductRecord, dataset_names: tuple[str, ...], *, scope: str) -> dict[str, object]:
    requested = tuple(dict.fromkeys(dataset_names))
    if not requested:
        return {}

    native_path = _ensure_native_path(record, dataset_name=requested[0])
    resolved: dict[str, object] = {}
    non_hrv_names = [name for name in requested if name != "HRV"]
    if non_hrv_names:
        scene = Scene(reader="seviri_l1b_native", filenames=[str(native_path)])
        scene.load(non_hrv_names)
        if scope == "germany":
            scene = scene.crop(ll_bbox=_interactive_germany_preview_bbox())
        for name in non_hrv_names:
            resolved[name] = scene[name]
    if "HRV" in requested:
        scene = Scene(reader="seviri_l1b_native", filenames=[str(native_path)])
        scene.load(["HRV"])
        if scope == "germany":
            scene = _resample_germany_scene(scene, (800, 1240))
        resolved["HRV"] = scene["HRV"]
    return resolved


def load_seviri_dataset(record: LiveProductRecord, dataset_name: str, *, scope: str):
    return load_seviri_datasets(record, (dataset_name,), scope=scope)[dataset_name]


def _resample_germany_scene(scene: Scene, shape: tuple[int, int]) -> Scene:
    return scene.resample(
        _europe_area_def(shape),
        radius_of_influence=_GERMANY_RESAMPLE_RADIUS_METERS,
    )


def _interactive_germany_preview_bbox() -> tuple[float, float, float, float]:
    return EUROPE_CONTEXT_BBOX


def _native_cache_name(product_id: str, title: str | None = None) -> str:
    if title:
        candidate = Path(title).name
        if candidate.lower().endswith(".nat"):
            return candidate
    return f"{product_id}.nat"


def _native_cache_legacy_globs(product_id: str) -> tuple[str, ...]:
    return (
        f"{product_id}.nat",
        f"{product_id}*.nat",
        f"{SEVIRI_NATIVE_CACHE.safe_name(product_id)}*.nat",
    )
