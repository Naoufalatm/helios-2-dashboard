from __future__ import annotations

import importlib
import os
from dataclasses import dataclass

SUPPORTED_CONDA_ENV = "eumetsat-grib"
REQUIRED_RUNTIME_IMPORTS = (
    "fastapi",
    "rasterio",
    "satpy",
    "xarray",
    "PIL",
    "cfgrib",
)


@dataclass(frozen=True)
class RuntimePreflightReport:
    expected_conda_env: str
    active_conda_env: str | None
    import_status: dict[str, bool]
    grib_driver_available: bool
    errors: tuple[str, ...]
    warnings: tuple[str, ...]

    @property
    def ready(self) -> bool:
        return not self.errors

    @property
    def degraded(self) -> bool:
        return bool(self.warnings)


def build_runtime_preflight_report() -> RuntimePreflightReport:
    errors: list[str] = []
    warnings: list[str] = []
    import_status: dict[str, bool] = {}
    active_conda_env = os.environ.get("CONDA_DEFAULT_ENV") or None

    if active_conda_env != SUPPORTED_CONDA_ENV:
        warnings.append(
            f"Expected Conda env '{SUPPORTED_CONDA_ENV}', but found '{active_conda_env or 'unknown'}'."
        )

    for module_name in REQUIRED_RUNTIME_IMPORTS:
        try:
            importlib.import_module(module_name)
            import_status[module_name] = True
        except Exception as exc:
            import_status[module_name] = False
            errors.append(f"Required import '{module_name}' failed: {exc}")

    grib_driver_ready = _grib_driver_available() if import_status.get("rasterio") else False
    if import_status.get("rasterio") and not grib_driver_ready:
        warnings.append(
            "GDAL GRIB support is missing. Install 'libgdal-grib' matching the current "
            "'libgdal-core' build in the 'eumetsat-grib' environment for native GRIB decode performance. "
            "Cloud Mask and CTH will fall back to cfgrib until that plugin is restored."
        )

    return RuntimePreflightReport(
        expected_conda_env=SUPPORTED_CONDA_ENV,
        active_conda_env=active_conda_env,
        import_status=import_status,
        grib_driver_available=grib_driver_ready,
        errors=tuple(errors),
        warnings=tuple(warnings),
    )


def format_runtime_preflight(report: RuntimePreflightReport) -> list[str]:
    lines = [
        f"Expected Conda env: {report.expected_conda_env}",
        f"Active Conda env: {report.active_conda_env or 'unknown'}",
        f"Native GDAL GRIB plugin: {'available' if report.grib_driver_available else 'missing'}",
    ]
    for module_name in REQUIRED_RUNTIME_IMPORTS:
        status = "ok" if report.import_status.get(module_name) else "missing"
        lines.append(f"Import check [{module_name}]: {status}")
    lines.extend(f"Warning: {message}" for message in report.warnings)
    lines.extend(f"Error: {message}" for message in report.errors)
    return lines


def _grib_driver_available() -> bool:
    try:
        rasterio = importlib.import_module("rasterio")
        with rasterio.Env() as env:
            return bool(env.drivers().get("GRIB"))
    except Exception:
        return False
