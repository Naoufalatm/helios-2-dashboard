from __future__ import annotations

from datetime import UTC, datetime, timedelta
from threading import Lock

import httpx

from app.core.config import settings


class EumetsatAuthService:
    def __init__(self) -> None:
        self._lock = Lock()
        self._access_token: str | None = None
        self._expires_at: datetime | None = None

    def is_configured(self) -> bool:
        return all(
            [
                settings.helios_eumetsat_consumer_key,
                settings.helios_eumetsat_consumer_secret,
                settings.helios_eumetsat_token_url,
            ]
        )

    def token_status(self) -> str:
        if not self.is_configured():
            return "not_configured"
        if self._access_token and self._expires_at and datetime.now(UTC) < self._expires_at:
            return "cached"
        return "not_cached"

    def get_access_token(self, force_refresh: bool = False) -> str:
        with self._lock:
            if not force_refresh and self._access_token and self._expires_at and datetime.now(UTC) < self._expires_at:
                return self._access_token

            response = httpx.post(
                settings.helios_eumetsat_token_url,
                data={"grant_type": "client_credentials"},
                auth=(settings.helios_eumetsat_consumer_key, settings.helios_eumetsat_consumer_secret),
                headers={"Accept": "application/json"},
                timeout=settings.live_request_timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()

            access_token = payload.get("access_token")
            expires_in = int(payload.get("expires_in", 0))
            if not access_token or not expires_in:
                raise RuntimeError("Token endpoint returned an incomplete OAuth payload.")

            self._access_token = access_token
            self._expires_at = datetime.now(UTC) + timedelta(seconds=max(expires_in - 60, 30))
            return access_token


eumetsat_auth_service = EumetsatAuthService()
