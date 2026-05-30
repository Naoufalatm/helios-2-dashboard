from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.spatial import VALIDATED_GERMANY_RENDER_BBOX


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Helios Data Hub API"
    app_env: str = "development"
    frontend_origin: str = "http://localhost:3000"
    api_base_path: str = "/api/v1"
    catalog_mode: Literal["demo", "proxy", "live"] = "demo"

    proxy_search_url: str | None = None
    proxy_health_url: str | None = None
    proxy_product_detail_url: str | None = None
    proxy_timeout_seconds: float = 20.0

    helios_eumetsat_consumer_key: str | None = None
    helios_eumetsat_consumer_secret: str | None = None
    helios_eumetsat_token_url: str | None = None
    helios_data_store_base_url: str | None = None
    helios_eumetview_wms_url: str | None = None
    live_default_search_days: int = 3
    live_max_products_per_family: int = 4
    live_workbench_frames: int = 8
    live_request_timeout_seconds: float = 30.0

    minio_bucket: str = "helios-data-hub"
    minio_prefix: str = "downloads"

    germany_bbox: tuple[float, float, float, float] = VALIDATED_GERMANY_RENDER_BBOX
    state_path: Path = Field(default_factory=lambda: Path("data") / "job_state.json")
    artifact_root: Path = Field(default_factory=lambda: Path(".artifacts"))

    @model_validator(mode="after")
    def validate_catalog_mode(self) -> "Settings":
        if self.catalog_mode != "live":
            return self

        required = {
            "HELIOS_EUMETSAT_CONSUMER_KEY": self.helios_eumetsat_consumer_key,
            "HELIOS_EUMETSAT_CONSUMER_SECRET": self.helios_eumetsat_consumer_secret,
            "HELIOS_EUMETSAT_TOKEN_URL": self.helios_eumetsat_token_url,
            "HELIOS_DATA_STORE_BASE_URL": self.helios_data_store_base_url,
            "HELIOS_EUMETVIEW_WMS_URL": self.helios_eumetview_wms_url,
        }
        missing = [name for name, value in required.items() if not value]
        if missing:
            raise ValueError(
                "CATALOG_MODE=live requires the following backend environment variables: "
                + ", ".join(missing)
            )
        return self


settings = Settings()
