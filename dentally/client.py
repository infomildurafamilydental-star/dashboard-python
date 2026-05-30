from __future__ import annotations

import logging
from typing import Any, Iterator

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from config.settings import Settings

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS = {429, 500, 502, 503, 504}


def _is_retryable(exc: BaseException) -> bool:
    return (
        isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in _RETRYABLE_STATUS
    ) or isinstance(exc, (httpx.TimeoutException, httpx.ConnectError))


class DentallyClient:
    """Synchronous HTTP client for the Dentally API.

    Handles auth, retries, and pagination. All methods return plain dicts/lists
    — interpretation is left to the domain fetchers.
    """

    def __init__(self, settings: Settings) -> None:
        self._base_url = settings.dentally_base_url.rstrip("/")
        self._site_id = settings.dentally_site_id
        self._client = httpx.Client(
            headers={
                "Authorization": f"Bearer {settings.dentally_api_key}",
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "mdf-analysis/1.0",
            },
            timeout=httpx.Timeout(30.0, connect=10.0),
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "DentallyClient":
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
        """Make a single GET request. Raises on non-2xx after retries."""
        url = f"{self._base_url}/{path.lstrip('/')}"
        merged_params = {"site_id": self._site_id, **(params or {})}
        logger.debug("GET %s params=%s", url, merged_params)
        response = self._client.get(url, params=merged_params)
        response.raise_for_status()
        return response.json()

    def count(self, path: str, params: dict[str, Any] | None = None) -> int:
        """Return meta.total from a single page-1, per_page=1 request.

        Mirrors n8n's pattern of fetching one record just to read the total count.
        """
        data = self.get(path, {**(params or {}), "per_page": 1, "page": 1})
        return int(data.get("meta", {}).get("total") or 0)

    def paginate(self, path: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Fetch all pages for a paginated endpoint.

        Dentally returns meta.total_pages + meta.current_page (not next_page).
        """
        all_records: list[dict[str, Any]] = []
        page = 1
        per_page = params.pop("per_page", 100) if params else 100
        base_params = {**(params or {}), "per_page": per_page}

        while True:
            data = self.get(path, {**base_params, "page": page})
            records = _extract_records(data)
            all_records.extend(records)

            meta = data.get("meta", {})
            total = meta.get("total")
            total_pages = meta.get("total_pages") or (
                -(-int(total) // per_page) if total else 1
            )
            if total is not None:
                logger.debug("Paginating %s: fetched %d/%d", path, len(all_records), total)

            if page >= total_pages:
                break
            page += 1

        return all_records

    def paginate_iter(
        self, path: str, params: dict[str, Any] | None = None
    ) -> Iterator[dict[str, Any]]:
        """Yield records one at a time across pages."""
        page = 1
        per_page = params.pop("per_page", 100) if params else 100
        base_params = {**(params or {}), "per_page": per_page}

        while True:
            data = self.get(path, {**base_params, "page": page})
            records = _extract_records(data)
            yield from records

            meta = data.get("meta", {})
            total = meta.get("total")
            total_pages = meta.get("total_pages") or (
                -(-int(total) // per_page) if total else 1
            )
            if page >= total_pages:
                break
            page += 1


def _extract_records(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Pull the record list out of a Dentally response.

    Dentally wraps records under a key matching the resource name
    (e.g. {"appointments": [...], "meta": {...}}).
    We return the first list value found, or wrap a single dict in a list.
    """
    if isinstance(data, list):
        return data
    for key, value in data.items():
        if key != "meta" and isinstance(value, list):
            return value
    # Single-resource responses return the object directly
    return [data]
