from __future__ import annotations

from app.services.seviri_renderers import SEVIRI_NATIVE_CACHE, _validate_native_path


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
    from pathlib import Path
    import runpy

    script_path = Path(__file__).resolve().parents[1] / "backend" / "scripts" / "clean_artifact_cache.py"
    runpy.run_path(str(script_path), run_name="__main__")


__all__ = ["_clean_seviri_native_cache", "_validate_native_path", "main"]
