from __future__ import annotations

import argparse
from pathlib import Path

from app.core.config import settings
from app.services.grib_field_renderers import CLOUD_MASK_GRIB_RENDERER, SCIENCE_PAYLOAD_CACHE
from app.services.seviri_renderers import SEVIRI_NATIVE_CACHE, SEVIRI_RENDER_CACHE, _validate_native_path
from app.services.source_page_service import SARAH_DATASET_CACHE, source_page_service


def _count_files(root: Path) -> int:
    return sum(1 for path in root.rglob("*") if path.is_file())


def _size_mb(root: Path) -> float:
    return round(sum(path.stat().st_size for path in root.rglob("*") if path.is_file()) / (1024 * 1024), 2)


def _print_summary(label: str, root: Path) -> None:
    print(f"{label}: files={_count_files(root)} size_mb={_size_mb(root)} root={root}")


def _remove_empty_directories(root: Path) -> int:
    removed = 0
    for path in sorted((candidate for candidate in root.rglob("*") if candidate.is_dir()), key=lambda item: len(item.parts), reverse=True):
        try:
            next(path.iterdir())
        except StopIteration:
            path.rmdir()
            removed += 1
        except OSError:
            continue
    return removed


def _clean_seviri_native_cache() -> None:
    SEVIRI_NATIVE_CACHE.delete_paths(*SEVIRI_NATIVE_CACHE.root.rglob("*.part"), notify=False)
    for path in sorted(SEVIRI_NATIVE_CACHE.root.glob("*.nat")):
        try:
            _validate_native_path(path, dataset_name="IR_108")
        except Exception:
            SEVIRI_NATIVE_CACHE.delete_paths(path, notify=False)
    SEVIRI_NATIVE_CACHE.prune(
        patterns=("*.nat",),
        validator=lambda path: _validate_native_path(path, dataset_name="IR_108"),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Safely prune backend artifact caches without changing render behavior.")
    parser.add_argument("--remove-empty-dirs", action="store_true", help="Also remove empty directories left behind inside the artifact root.")
    args = parser.parse_args()

    artifact_root = settings.artifact_root
    print(f"artifact_root={artifact_root}")
    _print_summary("seviri-native-before", SEVIRI_NATIVE_CACHE.root)
    _print_summary("seviri-render-before", SEVIRI_RENDER_CACHE.root)
    _print_summary("science-before", SCIENCE_PAYLOAD_CACHE.root)
    _print_summary("sarah-before", SARAH_DATASET_CACHE.root)

    _clean_seviri_native_cache()
    SEVIRI_RENDER_CACHE.prune(
        patterns=("*.png",),
        validator=lambda _path: None,
    )
    SCIENCE_PAYLOAD_CACHE.prune(
        patterns=("*.grb",),
        validator=lambda _path: None,
        companion_resolver=CLOUD_MASK_GRIB_RENDERER._grib_companions,
    )
    SARAH_DATASET_CACHE.prune(
        patterns=("*.nc", "*.nc4"),
        validator=source_page_service._validate_sarah_dataset_path,
    )

    removed_empty = _remove_empty_directories(artifact_root) if args.remove_empty_dirs else 0

    _print_summary("seviri-native-after", SEVIRI_NATIVE_CACHE.root)
    _print_summary("seviri-render-after", SEVIRI_RENDER_CACHE.root)
    _print_summary("science-after", SCIENCE_PAYLOAD_CACHE.root)
    _print_summary("sarah-after", SARAH_DATASET_CACHE.root)
    if args.remove_empty_dirs:
        print(f"removed_empty_dirs={removed_empty}")


if __name__ == "__main__":
    main()
