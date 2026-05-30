from __future__ import annotations

from typing import Any

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from config.settings import Settings

_BASE_URL = "https://maps.googleapis.com/maps/api"
_RETRYABLE_STATUS = {429, 500, 502, 503, 504}


def _is_retryable(exc: BaseException) -> bool:
    return (
        isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in _RETRYABLE_STATUS
    ) or isinstance(exc, (httpx.TimeoutException, httpx.ConnectError))


class GooglePlacesClient:
    """HTTP client for the Google Places API (no OAuth — API key only)."""

    def __init__(self, api_key: str) -> None:
        self._api_key = api_key
        self._http = httpx.Client(
            base_url=_BASE_URL,
            headers={"Accept": "application/json", "User-Agent": "mdf-analysis/1.0"},
            timeout=httpx.Timeout(30.0, connect=10.0),
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> "GooglePlacesClient":
        return cls(settings.google_places_api_key)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "GooglePlacesClient":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    @retry(
        retry=retry_if_exception(_is_retryable),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        stop=stop_after_attempt(5),
        reraise=True,
    )
    def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        merged = {"key": self._api_key, **(params or {})}
        response = self._http.get(path.lstrip("/"), params=merged)
        response.raise_for_status()
        return response.json()
