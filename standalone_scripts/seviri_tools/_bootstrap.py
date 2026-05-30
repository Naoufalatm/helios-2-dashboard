"""Shared bootstrap helpers for standalone SEVIRI command-line tools."""

from __future__ import annotations

import os
import sys
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
DASHBOARD_ROOT = SCRIPT_DIR.parents[1]
BACKEND_ROOT = DASHBOARD_ROOT / "backend"
BACKEND_ENV_PATH = BACKEND_ROOT / ".env"
DEFAULT_ARTIFACT_ROOT = BACKEND_ROOT / ".artifacts"


def _strip_env_value(value: str) -> str:
    cleaned = value.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {"'", '"'}:
        return cleaned[1:-1]
    return cleaned


def load_env_file(path: Path = BACKEND_ENV_PATH) -> None:
    """Load a simple .env file without overriding values already in os.environ."""

    if not path.exists():
        return

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        os.environ.setdefault(key, _strip_env_value(value))


def bootstrap_backend() -> None:
    """Prepare backend imports and settings for scripts run from any cwd."""

    if str(BACKEND_ROOT) not in sys.path:
        sys.path.insert(0, str(BACKEND_ROOT))
    artifact_root_from_shell = "ARTIFACT_ROOT" in os.environ
    load_env_file(BACKEND_ENV_PATH)
    if artifact_root_from_shell:
        return

    artifact_root = os.environ.get("ARTIFACT_ROOT")
    if not artifact_root:
        os.environ["ARTIFACT_ROOT"] = str(DEFAULT_ARTIFACT_ROOT)
        return

    artifact_path = Path(artifact_root)
    if not artifact_path.is_absolute():
        os.environ["ARTIFACT_ROOT"] = str((BACKEND_ROOT / artifact_path).resolve())
