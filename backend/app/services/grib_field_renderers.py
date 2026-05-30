from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import rasterio
import xarray as xr
from PIL import Image
from rasterio.enums import Resampling
from rasterio.warp import transform_bounds
from rasterio.windows import Window, from_bounds

from app.core.config import settings
from app.core.spatial import EUROPE_CONTEXT_BBOX
from app.services.cache_recovery import ManagedArtifactCache
from app.services.eumetsat_client import eumetsat_client
from app.services.live_catalog_service import LiveProductRecord

_MB = 1024 * 1024


SCIENCE_PAYLOAD_CACHE = ManagedArtifactCache(
    root_getter=lambda: settings.artifact_root / "science-payload-cache",
    min_free_bytes=512 * _MB,
    min_valid_files=48,
    namespace="science-payload",
    max_cached_files=48,
)


def grib_driver_available() -> bool:
    try:
        with rasterio.Env() as env:
            return bool(env.drivers().get("GRIB"))
    except Exception:
        return False


@dataclass(frozen=True)
class CloudMaskSummary:
    clear_water_fraction: float
    clear_land_fraction: float
    cloud_fraction: float
    no_data_fraction: float
    dominant_class_label: str


@dataclass(frozen=True)
class CthSummary:
    min_m: float | None
    mean_m: float | None
    median_m: float | None
    max_m: float | None
    low_fraction: float
    mid_fraction: float
    high_fraction: float


@dataclass(frozen=True)
class _CfgribPayload:
    data_vars: dict[str, np.ndarray]
    latitude: np.ndarray
    longitude: np.ndarray


class _BaseGribRenderer:
    cache_folder = "science-payload-cache"
    max_dimension = 1400
    cache_patterns: tuple[str, ...] = ("*.grb",)

    def __init__(self) -> None:
        self._cache_root = None
        self._grib_driver_available: bool | None = None

    def _grib_path(self, record: LiveProductRecord) -> Path:
        for link in record.entry_links:
            title = str(link.get("title") or "")
            href = str(link.get("href") or "")
            if not href or not title.lower().endswith(".grb"):
                continue
            canonical_name = f"{SCIENCE_PAYLOAD_CACHE.safe_name(record.product_id)}.grb"
            legacy_globs = (
                f"{record.product_id}*.grb",
                f"{SCIENCE_PAYLOAD_CACHE.safe_name(record.product_id)}*.grb",
            )
            return SCIENCE_PAYLOAD_CACHE.ensure_valid_file(
                canonical_name=canonical_name,
                legacy_globs=legacy_globs,
                patterns=self.cache_patterns,
                validator=self._validate_grib_path,
                writer=lambda path: eumetsat_client.download_to_path(href, path),
                product_id=record.product_id,
                companion_resolver=self._grib_companions,
                error_message=f"GRIB payload cache recovery failed for {record.product_id}.",
            )
        raise RuntimeError(f"No GRIB payload entry was available for {record.product_id}.")

    def render_cached_product(self, product_id: str, *, scope: str) -> Image.Image:
        path = self._cached_grib_path(product_id)
        return self._render_image_from_path(path, scope=scope)

    def summarize_cached_product(self, product_id: str, *, scope: str):
        path = self._cached_grib_path(product_id)
        return self._summarize_from_path(path, scope=scope)

    def _supports_rasterio_grib(self) -> bool:
        if self._grib_driver_available is None:
            self._grib_driver_available = grib_driver_available()
        return self._grib_driver_available

    def _cached_grib_path(self, product_id: str) -> Path:
        cached = SCIENCE_PAYLOAD_CACHE.resolve_existing(
            canonical_name=f"{SCIENCE_PAYLOAD_CACHE.safe_name(product_id)}.grb",
            legacy_globs=(
                f"{product_id}*.grb",
                f"{SCIENCE_PAYLOAD_CACHE.safe_name(product_id)}*.grb",
            ),
            validator=self._validate_grib_path,
            product_id=product_id,
            companion_resolver=self._grib_companions,
        )
        if cached is None:
            raise RuntimeError(f"No valid GRIB science cache was available for {product_id}.")
        return cached

    def _validate_grib_path(self, path: Path) -> None:
        summary = self._summarize_from_path(path, scope="globe")
        if summary is None:
            raise RuntimeError(f"GRIB payload {path.name} did not expose a usable payload.")

    def _grib_companions(self, path: Path) -> tuple[Path, ...]:
        root = path.parent
        idx_paths = tuple(root.glob(f"{path.name}*.idx"))
        return (SCIENCE_PAYLOAD_CACHE.part_path(path), *idx_paths)

    def _render_image_from_path(self, path: Path, *, scope: str) -> Image.Image:
        raise NotImplementedError

    def _summarize_from_path(self, path: Path, *, scope: str):
        raise NotImplementedError

    def _window_for_scope(self, dataset: rasterio.DatasetReader, scope: str) -> Window | None:
        if scope != "germany":
            return None
        lon_min, lat_min, lon_max, lat_max = EUROPE_CONTEXT_BBOX
        projected = transform_bounds(
            "EPSG:4326",
            dataset.crs,
            lon_min,
            lat_min,
            lon_max,
            lat_max,
            densify_pts=21,
        )
        window = from_bounds(*projected, transform=dataset.transform)
        full_window = Window(0, 0, dataset.width, dataset.height)
        return window.intersection(full_window).round_offsets().round_lengths()

    def _output_shape(self, dataset: rasterio.DatasetReader, window: Window | None) -> tuple[int, int]:
        width = int(round(window.width)) if window is not None else dataset.width
        height = int(round(window.height)) if window is not None else dataset.height
        scale = min(1.0, self.max_dimension / max(width, height))
        return max(1, int(round(height * scale))), max(1, int(round(width * scale)))

    def _output_shape_for_array(self, values: np.ndarray) -> tuple[int, int]:
        height, width = values.shape
        scale = min(1.0, self.max_dimension / max(width, height))
        return max(1, int(round(height * scale))), max(1, int(round(width * scale)))

    def _read_band(
        self,
        dataset: rasterio.DatasetReader,
        *,
        band: int,
        scope: str,
        resampling: Resampling,
    ) -> np.ndarray:
        window = self._window_for_scope(dataset, scope)
        out_height, out_width = self._output_shape(dataset, window)
        return dataset.read(
            band,
            window=window,
            out_shape=(out_height, out_width),
            resampling=resampling,
        )

    def _open_cfgrib_dataset(self, path: Path) -> xr.Dataset:
        return xr.open_dataset(path, engine="cfgrib", backend_kwargs={"indexpath": ""})

    def _load_cfgrib_payload(self, path: Path) -> _CfgribPayload:
        dataset = self._open_cfgrib_dataset(path)
        try:
            if not dataset.data_vars:
                raise RuntimeError(f"No data variables were exposed by cfgrib for {path.name}.")
            latitude = np.asarray(dataset["latitude"].values, dtype=np.float64)
            longitude = np.asarray(dataset["longitude"].values, dtype=np.float64)
            size = self._square_dimension(latitude.size)
            data_vars = {
                name: self._reshape_square(np.asarray(variable.values, dtype=np.float32), size)
                for name, variable in dataset.data_vars.items()
            }
            return _CfgribPayload(
                data_vars=data_vars,
                latitude=self._reshape_square(latitude, size),
                longitude=self._reshape_square(longitude, size),
            )
        finally:
            dataset.close()

    def _square_dimension(self, value_count: int) -> int:
        size = int(round(math.sqrt(value_count)))
        if size * size != value_count:
            raise RuntimeError(f"Expected a square flattened GRIB grid, got {value_count} values.")
        return size

    def _reshape_square(self, values: np.ndarray, size: int) -> np.ndarray:
        return np.asarray(values).reshape((size, size))

    def _scope_slices(self, latitude: np.ndarray, longitude: np.ndarray, scope: str) -> tuple[slice, slice]:
        if scope != "germany":
            return slice(None), slice(None)
        lon_min, lat_min, lon_max, lat_max = EUROPE_CONTEXT_BBOX
        mask = (
            np.isfinite(latitude)
            & np.isfinite(longitude)
            & (longitude >= lon_min)
            & (longitude <= lon_max)
            & (latitude >= lat_min)
            & (latitude <= lat_max)
        )
        if not np.any(mask):
            return slice(None), slice(None)
        rows = np.where(mask.any(axis=1))[0]
        cols = np.where(mask.any(axis=0))[0]
        return slice(int(rows[0]), int(rows[-1]) + 1), slice(int(cols[0]), int(cols[-1]) + 1)

    def _resize_classes(self, values: np.ndarray, out_shape: tuple[int, int]) -> np.ndarray:
        if values.shape == out_shape:
            return values.astype(np.uint8)
        image = Image.fromarray(np.asarray(values, dtype=np.uint8), mode="L")
        resized = image.resize((out_shape[1], out_shape[0]), Image.Resampling.NEAREST)
        return np.asarray(resized, dtype=np.uint8)

    def _resize_float_grid(
        self,
        values: np.ndarray,
        out_shape: tuple[int, int],
        *,
        resampling: Image.Resampling,
    ) -> np.ndarray:
        array = np.asarray(values, dtype=np.float32)
        if array.shape == out_shape:
            return array.astype(np.float32)
        valid = np.isfinite(array)
        fill = float(np.nanmedian(array[valid])) if np.any(valid) else 0.0
        image = Image.fromarray(np.where(valid, array, fill).astype(np.float32), mode="F")
        resized = np.asarray(image.resize((out_shape[1], out_shape[0]), resampling), dtype=np.float32)
        mask_resampling = (
            Image.Resampling.NEAREST
            if resampling == Image.Resampling.NEAREST
            else Image.Resampling.BILINEAR
        )
        valid_mask = Image.fromarray((valid.astype(np.uint8) * 255), mode="L")
        resized_mask = np.asarray(
            valid_mask.resize((out_shape[1], out_shape[0]), mask_resampling),
            dtype=np.uint8,
        )
        return np.where(resized_mask > 0, resized, np.nan).astype(np.float32)


class CloudMaskGribRenderer(_BaseGribRenderer):
    cache_patterns = ("*MSGCLMK*.grb",)
    _palette = {
        0: (32, 72, 110, 255),
        1: (153, 131, 92, 255),
        2: (230, 241, 248, 255),
        3: (13, 23, 35, 150),
    }
    _dominant_label = {
        0: "Clear water",
        1: "Clear land",
        2: "Cloud",
        3: "No data",
    }

    def render_image(self, record: LiveProductRecord, *, scope: str) -> Image.Image:
        classes = self._classes(record, scope=scope)
        rgba = np.zeros((classes.shape[0], classes.shape[1], 4), dtype=np.uint8)
        for class_value, color in self._palette.items():
            rgba[classes == class_value] = color
        return Image.fromarray(rgba, mode="RGBA")

    def _render_image_from_path(self, path: Path, *, scope: str) -> Image.Image:
        classes = self._classes_from_path(path, scope=scope)
        rgba = np.zeros((classes.shape[0], classes.shape[1], 4), dtype=np.uint8)
        for class_value, color in self._palette.items():
            rgba[classes == class_value] = color
        return Image.fromarray(rgba, mode="RGBA")

    def summarize(self, record: LiveProductRecord, *, scope: str) -> CloudMaskSummary:
        classes = self._classes(record, scope=scope)
        total = max(classes.size, 1)
        counts = {value: int(np.count_nonzero(classes == value)) for value in range(4)}
        valid_counts = {value: counts[value] for value in (0, 1, 2)}
        dominant_class = max(valid_counts, key=valid_counts.get) if sum(valid_counts.values()) else 3
        return CloudMaskSummary(
            clear_water_fraction=counts[0] / total,
            clear_land_fraction=counts[1] / total,
            cloud_fraction=counts[2] / total,
            no_data_fraction=counts[3] / total,
            dominant_class_label=self._dominant_label[dominant_class],
        )

    def _summarize_from_path(self, path: Path, *, scope: str) -> CloudMaskSummary:
        classes = self._classes_from_path(path, scope=scope)
        total = max(classes.size, 1)
        counts = {value: int(np.count_nonzero(classes == value)) for value in range(4)}
        valid_counts = {value: counts[value] for value in (0, 1, 2)}
        dominant_class = max(valid_counts, key=valid_counts.get) if sum(valid_counts.values()) else 3
        return CloudMaskSummary(
            clear_water_fraction=counts[0] / total,
            clear_land_fraction=counts[1] / total,
            cloud_fraction=counts[2] / total,
            no_data_fraction=counts[3] / total,
            dominant_class_label=self._dominant_label[dominant_class],
        )

    def _classes(self, record: LiveProductRecord, *, scope: str) -> np.ndarray:
        path = self._grib_path(record)
        return self._classes_from_path(path, scope=scope)

    def _classes_from_path(self, path: Path, *, scope: str) -> np.ndarray:
        raster_error: Exception | None = None
        if self._supports_rasterio_grib():
            try:
                with rasterio.open(path) as dataset:
                    values = self._read_band(
                        dataset,
                        band=1,
                        scope=scope,
                        resampling=Resampling.nearest,
                    )
                return np.rint(values).astype(np.uint8)
            except Exception as exc:
                raster_error = exc

        try:
            payload = self._load_cfgrib_payload(path)
            values = next(iter(payload.data_vars.values()))
            row_slice, col_slice = self._scope_slices(payload.latitude, payload.longitude, scope)
            cropped = values[row_slice, col_slice]
            out_shape = self._output_shape_for_array(cropped)
            return self._resize_classes(np.rint(cropped).astype(np.uint8), out_shape)
        except Exception as fallback_exc:
            if raster_error is not None:
                raise RuntimeError(
                    f"Cloud Mask GRIB decode failed for {record.product_id} with both rasterio and cfgrib."
                ) from fallback_exc
            raise


class CthGribRenderer(_BaseGribRenderer):
    cache_patterns = ("*MSGCLTH*.grb",)
    _cth_colors = np.array(
        [
            [26, 52, 84],
            [44, 98, 142],
            [76, 165, 193],
            [157, 202, 145],
            [232, 188, 106],
            [246, 232, 198],
        ],
        dtype=float,
    )
    _germany_presentation_width = 1264
    _germany_background = (8, 19, 33, 255)

    def render_image(self, record: LiveProductRecord, *, scope: str) -> Image.Image:
        values, quality = self._cth_values(record, scope=scope)
        rgba = self._colorize(values, quality)
        image = Image.fromarray(rgba, mode="RGBA")
        return self._presentation_image(image, scope=scope)

    def _render_image_from_path(self, path: Path, *, scope: str) -> Image.Image:
        values, quality = self._cth_values_from_path(path, scope=scope)
        rgba = self._colorize(values, quality)
        image = Image.fromarray(rgba, mode="RGBA")
        return self._presentation_image(image, scope=scope)

    def summarize(self, record: LiveProductRecord, *, scope: str) -> CthSummary:
        values, _ = self._cth_values(record, scope=scope)
        valid = values[np.isfinite(values)]
        if valid.size == 0:
            return CthSummary(
                min_m=None,
                mean_m=None,
                median_m=None,
                max_m=None,
                low_fraction=0.0,
                mid_fraction=0.0,
                high_fraction=0.0,
            )
        return CthSummary(
            min_m=float(np.min(valid)),
            mean_m=float(np.mean(valid)),
            median_m=float(np.median(valid)),
            max_m=float(np.max(valid)),
            low_fraction=float(np.mean(valid < 2000)),
            mid_fraction=float(np.mean((valid >= 2000) & (valid < 6000))),
            high_fraction=float(np.mean(valid >= 6000)),
        )

    def _summarize_from_path(self, path: Path, *, scope: str) -> CthSummary:
        values, _ = self._cth_values_from_path(path, scope=scope)
        valid = values[np.isfinite(values)]
        if valid.size == 0:
            return CthSummary(
                min_m=None,
                mean_m=None,
                median_m=None,
                max_m=None,
                low_fraction=0.0,
                mid_fraction=0.0,
                high_fraction=0.0,
            )
        return CthSummary(
            min_m=float(np.min(valid)),
            mean_m=float(np.mean(valid)),
            median_m=float(np.median(valid)),
            max_m=float(np.max(valid)),
            low_fraction=float(np.mean(valid < 2000)),
            mid_fraction=float(np.mean((valid >= 2000) & (valid < 6000))),
            high_fraction=float(np.mean(valid >= 6000)),
        )

    def _cth_values(self, record: LiveProductRecord, *, scope: str) -> tuple[np.ndarray, np.ndarray | None]:
        path = self._grib_path(record)
        return self._cth_values_from_path(path, scope=scope)

    def _cth_values_from_path(self, path: Path, *, scope: str) -> tuple[np.ndarray, np.ndarray | None]:
        raster_error: Exception | None = None
        if self._supports_rasterio_grib():
            try:
                with rasterio.open(path) as dataset:
                    values = self._read_band(
                        dataset,
                        band=1,
                        scope=scope,
                        resampling=Resampling.bilinear,
                    ).astype(np.float32)
                    quality = None
                    if dataset.count >= 2:
                        quality = self._read_band(
                            dataset,
                            band=2,
                            scope=scope,
                            resampling=Resampling.nearest,
                        ).astype(np.float32)

                    valid = np.isfinite(values)
                    nodata = dataset.nodatavals[0]
                    if nodata is not None:
                        valid &= values != float(nodata)
                    if quality is not None:
                        quality_nodata = dataset.nodatavals[1] if len(dataset.nodatavals) > 1 else None
                        if quality_nodata is not None:
                            valid &= quality != float(quality_nodata)
                        valid &= quality <= 1.0

                return np.where(valid, values, np.nan), quality
            except Exception as exc:
                raster_error = exc

        try:
            payload = self._load_cfgrib_payload(path)
            values = payload.data_vars.get("ctoph")
            if values is None:
                values = next(iter(payload.data_vars.values()))
            quality = payload.data_vars.get("ctophqi")
            row_slice, col_slice = self._scope_slices(payload.latitude, payload.longitude, scope)
            cropped_values = values[row_slice, col_slice]
            cropped_quality = quality[row_slice, col_slice] if quality is not None else None
            out_shape = self._output_shape_for_array(cropped_values)
            resized_values = self._resize_float_grid(
                cropped_values,
                out_shape,
                resampling=Image.Resampling.BILINEAR,
            )
            resized_quality = (
                self._resize_float_grid(
                    cropped_quality,
                    out_shape,
                    resampling=Image.Resampling.NEAREST,
                )
                if cropped_quality is not None
                else None
            )
            valid = np.isfinite(resized_values)
            if resized_quality is not None:
                valid &= np.isfinite(resized_quality)
                valid &= resized_quality <= 1.0
            return np.where(valid, resized_values, np.nan), resized_quality
        except Exception as fallback_exc:
            if raster_error is not None:
                raise RuntimeError(
                    f"Cloud Top Height GRIB decode failed for {record.product_id} with both rasterio and cfgrib."
                ) from fallback_exc
            raise

    def _colorize(self, values: np.ndarray, quality: np.ndarray | None) -> np.ndarray:
        clipped = np.clip(values, 0.0, 16000.0)
        normalized = np.where(np.isfinite(clipped), clipped / 16000.0, np.nan)
        positions = np.linspace(0.0, 1.0, len(self._cth_colors))
        channels = [
            np.interp(np.nan_to_num(normalized, nan=0.0), positions, self._cth_colors[:, channel])
            for channel in range(3)
        ]
        rgb = np.stack(channels, axis=-1).astype(np.uint8)
        alpha = np.where(np.isfinite(values), 255, 0).astype(np.uint8)
        if quality is not None:
            alpha = np.where((quality == 1.0) & np.isfinite(values), 210, alpha).astype(np.uint8)
        return np.dstack([rgb, alpha])

    def _presentation_image(self, image: Image.Image, *, scope: str) -> Image.Image:
        if scope != "germany":
            return image

        aspect_ratio = image.width / max(image.height, 1)
        if image.width < 128 or aspect_ratio < 1.6:
            return image

        target_width = max(image.width, self._germany_presentation_width)
        target_height = max(1, int(round(target_width * image.height / max(image.width, 1))))
        prepared = (
            image.resize((target_width, target_height), Image.Resampling.BILINEAR)
            if image.size != (target_width, target_height)
            else image.copy()
        )
        canvas = Image.new("RGBA", prepared.size, self._germany_background)
        canvas.alpha_composite(prepared)
        return canvas


CLOUD_MASK_GRIB_RENDERER = CloudMaskGribRenderer()
CTH_GRIB_RENDERER = CthGribRenderer()
