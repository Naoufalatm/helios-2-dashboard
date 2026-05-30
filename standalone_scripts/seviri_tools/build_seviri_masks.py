#!/usr/bin/env python
"""Build standalone SEVIRI cloud-mask and cloud-top proxy PNGs.

Native SEVIRI `.nat` input is preferred. Image-only input is accepted as a
lower-confidence fallback and is marked that way in the manifest.
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

import numpy as np
from PIL import Image


from _bootstrap import bootstrap_backend  # noqa: E402

bootstrap_backend()

from app.core.spatial import EUROPE_CONTEXT_BBOX, validate_germany_coordinate  # noqa: E402


IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp"}
NATIVE_SUFFIXES = {".nat"}
SUPPORTED_SUFFIXES = IMAGE_SUFFIXES | NATIVE_SUFFIXES


def safe_name(value: str) -> str:
    return (
        value.replace(":", "_")
        .replace("/", "_")
        .replace("\\", "_")
        .replace(" ", "_")
        .replace(".", "_")
    )


def selected_coordinate_payload(latitude: float | None, longitude: float | None) -> dict[str, Any] | None:
    coordinate = validate_germany_coordinate(latitude, longitude)
    if coordinate is None:
        return None
    return {
        "latitude": coordinate.latitude,
        "longitude": coordinate.longitude,
        "label": coordinate.label,
    }


def normalize(values: np.ndarray, low: float | None = None, high: float | None = None) -> np.ndarray:
    clean = np.asarray(values, dtype=np.float32)
    finite = clean[np.isfinite(clean)]
    if finite.size == 0:
        return np.zeros(clean.shape, dtype=np.float32)
    if low is None:
        low = float(np.nanpercentile(finite, 2))
    if high is None:
        high = float(np.nanpercentile(finite, 98))
    if math.isclose(high, low):
        return np.zeros(clean.shape, dtype=np.float32)
    return np.clip((clean - low) / (high - low), 0.0, 1.0)


def image_proxy(path: Path) -> tuple[np.ndarray, dict[str, Any]]:
    image = Image.open(path).convert("RGB")
    resized = image.resize((min(image.width, 1024), max(1, int(image.height * min(image.width, 1024) / image.width))))
    rgb = np.asarray(resized, dtype=np.float32) / 255.0
    luminance = (0.2126 * rgb[..., 0]) + (0.7152 * rgb[..., 1]) + (0.0722 * rgb[..., 2])
    blue_excess = np.clip(rgb[..., 2] - ((rgb[..., 0] + rgb[..., 1]) / 2.0), 0.0, 1.0)
    proxy = np.clip((0.78 * luminance) + (0.22 * blue_excess), 0.0, 1.0)
    return proxy.astype(np.float32), {
        "confidence": "lower_confidence_image_fallback",
        "basis": "brightness and blue-channel proxy from rendered imagery",
    }


def native_proxy(path: Path, scope: str) -> tuple[np.ndarray, dict[str, Any]]:
    try:
        from satpy import Scene
    except Exception as exc:
        raise RuntimeError("Satpy is required for native .nat input. Install the dashboard environment first.") from exc

    scene = Scene(reader="seviri_l1b_native", filenames=[str(path)])
    datasets = ["IR_108", "WV_062", "VIS006"]
    loaded: list[np.ndarray] = []
    weights: list[float] = []
    scene.load(datasets)
    if scope == "germany":
        scene = scene.crop(ll_bbox=EUROPE_CONTEXT_BBOX)

    if "IR_108" in scene:
        ir = np.asarray(scene["IR_108"].values, dtype=np.float32)
        loaded.append(1.0 - normalize(ir, low=232.0, high=292.0))
        weights.append(0.45)
    if "WV_062" in scene:
        wv = np.asarray(scene["WV_062"].values, dtype=np.float32)
        loaded.append(1.0 - normalize(wv, low=220.0, high=260.0))
        weights.append(0.25)
    if "VIS006" in scene:
        vis = np.asarray(scene["VIS006"].values, dtype=np.float32)
        loaded.append(normalize(vis))
        weights.append(0.30 if scope == "germany" else 0.20)

    if not loaded:
        raise RuntimeError("No usable IR/WV/VIS channel was loaded from the native SEVIRI file.")

    target_shape = loaded[0].shape
    aligned = []
    for channel in loaded:
        if channel.shape != target_shape:
            channel_image = Image.fromarray((normalize(channel) * 255).astype(np.uint8))
            channel = np.asarray(channel_image.resize((target_shape[1], target_shape[0]), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
        aligned.append(channel)

    weight_array = np.asarray(weights, dtype=np.float32)
    proxy = np.average(np.stack(aligned, axis=0), axis=0, weights=weight_array)
    return np.clip(proxy, 0.0, 1.0).astype(np.float32), {
        "confidence": "native_satpy",
        "basis": "weighted IR_108/WV_062/VIS006 SEVIRI proxy",
    }


def cloud_mask_image(proxy: np.ndarray) -> Image.Image:
    valid = np.isfinite(proxy)
    cloud = proxy >= 0.50
    rgba = np.zeros((*proxy.shape, 4), dtype=np.uint8)
    rgba[..., :] = [30, 72, 99, 255]
    rgba[(proxy < 0.28) & valid] = [56, 82, 65, 255]
    rgba[(proxy >= 0.28) & (proxy < 0.50) & valid] = [136, 116, 78, 255]
    rgba[cloud & valid] = [230, 241, 248, 255]
    rgba[~valid] = [13, 23, 35, 0]
    return Image.fromarray(rgba, mode="RGBA")


def cloud_top_image(proxy: np.ndarray) -> Image.Image:
    clean = np.clip(np.nan_to_num(proxy, nan=0.0), 0.0, 1.0)
    stops = np.asarray(
        [
            [26, 52, 84],
            [48, 102, 143],
            [76, 165, 193],
            [240, 188, 106],
            [248, 229, 166],
        ],
        dtype=np.float32,
    )
    positions = np.linspace(0.0, 1.0, len(stops))
    channels = [np.interp(clean, positions, stops[:, index]) for index in range(3)]
    alpha = np.where(np.isfinite(proxy), 255, 0).astype(np.uint8)
    rgba = np.dstack([*channels, alpha]).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


def _safe_zip_target(destination: Path, member_name: str) -> Path:
    normalized_name = member_name.replace("\\", "/")
    member_path = PurePosixPath(normalized_name)
    if (
        not normalized_name
        or member_path.is_absolute()
        or any(part in {"", ".", ".."} or ":" in part for part in member_path.parts)
    ):
        raise RuntimeError(f"Unsafe zip entry rejected: {member_name}")

    resolved_destination = destination.resolve()
    target = (resolved_destination / Path(*member_path.parts)).resolve()
    try:
        target.relative_to(resolved_destination)
    except ValueError as exc:
        raise RuntimeError(f"Unsafe zip entry rejected: {member_name}") from exc
    return target


def safe_extract_zip(archive_path: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive_path) as archive:
        for member in archive.infolist():
            target = _safe_zip_target(destination, member.filename)
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, target.open("wb") as handle:
                shutil.copyfileobj(source, handle)


def collect_inputs(input_path: Path, temp_root: Path) -> list[Path]:
    if not input_path.exists():
        raise RuntimeError(f"Input path does not exist: {input_path}")
    if input_path.is_dir():
        return sorted(path for path in input_path.rglob("*") if path.is_file())
    if input_path.suffix.lower() == ".zip":
        extract_root = temp_root / "input"
        safe_extract_zip(input_path, extract_root)
        return sorted(path for path in extract_root.rglob("*") if path.is_file())
    return [input_path]


def frame_proxy(path: Path, scope: str) -> tuple[np.ndarray, dict[str, Any]]:
    if path.suffix.lower() in NATIVE_SUFFIXES:
        return native_proxy(path, scope)
    if path.suffix.lower() in IMAGE_SUFFIXES:
        return image_proxy(path)
    raise RuntimeError(f"Unsupported input type: {path.name}")


def write_outputs_to_directory(input_files: list[Path], output_dir: Path, scope: str) -> dict[str, Any]:
    supported_files = [path for path in input_files if path.suffix.lower() in SUPPORTED_SUFFIXES]
    if not supported_files:
        raise RuntimeError("No supported SEVIRI inputs found. Expected native .nat files or image files.")

    output_dir.mkdir(parents=True, exist_ok=True)
    mask_dir = output_dir / "cloud_mask"
    top_dir = output_dir / "cloud_top"
    mask_dir.mkdir(parents=True, exist_ok=True)
    top_dir.mkdir(parents=True, exist_ok=True)

    frames: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    for path in supported_files:
        frame_id = safe_name(path.stem)
        try:
            proxy, metadata = frame_proxy(path, scope)
            mask_path = mask_dir / f"{frame_id}_cloud_mask.png"
            top_path = top_dir / f"{frame_id}_cloud_top.png"
            cloud_mask_image(proxy).save(mask_path)
            cloud_top_image(proxy).save(top_path)
            frames.append(
                {
                    "input": path.name,
                    "cloud_mask": str(mask_path.relative_to(output_dir)).replace("\\", "/"),
                    "cloud_top": str(top_path.relative_to(output_dir)).replace("\\", "/"),
                    **metadata,
                }
            )
        except Exception as exc:
            failures.append({"input": path.name, "error": str(exc)})

    if not frames and failures:
        raise RuntimeError(f"No masks could be built. First failure: {failures[0]['error']}")
    return {"frames": frames, "failures": failures}


def package_directory(directory: Path, archive_path: Path) -> Path:
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(directory.rglob("*")):
            if path.is_file():
                archive.write(path, arcname=str(path.relative_to(directory)).replace("\\", "/"))
    return archive_path


def build_masks(
    input_path: Path,
    output_path: Path,
    *,
    scope: str = "germany",
    latitude: float | None = None,
    longitude: float | None = None,
    archive_output: bool | None = None,
) -> Path:
    coordinate_payload = selected_coordinate_payload(latitude, longitude)
    archive_requested = output_path.suffix.lower() == ".zip" if archive_output is None else archive_output
    with tempfile.TemporaryDirectory(prefix="seviri-mask-build-") as temp_name:
        temp_root = Path(temp_name)
        input_files = collect_inputs(input_path, temp_root)
        work_dir = temp_root / "output" if archive_requested else output_path
        result = write_outputs_to_directory(input_files, work_dir, scope)
        manifest = {
            "script": "build_seviri_masks.py",
            "generated_at": datetime.now(UTC).isoformat(),
            "scope": scope,
            "input": str(input_path),
            "selected_coordinate": coordinate_payload,
            "input_preference": "native .nat files preferred; image fallback is lower confidence",
            **result,
        }
        (work_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        if archive_requested:
            return package_directory(work_dir, output_path)
        if work_dir != output_path:
            if output_path.exists():
                shutil.rmtree(output_path)
            shutil.copytree(work_dir, output_path)
        return output_path


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build cloud-mask and cloud-top proxy PNGs from SEVIRI input.")
    parser.add_argument("input", type=Path, help="Input zip, directory, or single .nat/image file.")
    parser.add_argument("--output", type=Path, default=Path("seviri-mask-output"), help="Output directory or .zip path.")
    parser.add_argument("--scope", choices=["germany", "globe"], default="germany", help="Processing scope.")
    parser.add_argument("--archive-output", action="store_true", help="Force zip output even if --output has no .zip suffix.")
    parser.add_argument("--latitude", type=float, help="Optional Germany coordinate latitude for manifest provenance.")
    parser.add_argument("--longitude", type=float, help="Optional Germany coordinate longitude for manifest provenance.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    output = build_masks(
        args.input,
        args.output,
        scope=args.scope,
        latitude=args.latitude,
        longitude=args.longitude,
        archive_output=args.archive_output or None,
    )
    print(f"Wrote SEVIRI mask outputs to {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
