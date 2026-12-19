"""Shared HTTP transport for the eToro Public API client.

Handles API-key authentication headers, the mandatory per-request
``x-request-id`` UUID, polite delays, and retry-on-429 honoring the
``Retry-After`` response header.
"""

import asyncio
import uuid
from typing import Any

import httpx

from .exceptions import (
    EtoroAuthError,
    EtoroDataError,
    EtoroHTTPError,
    EtoroRateLimitError,
)

DEFAULT_BASE_URL = "https://public-api.etoro.com"
API_V1 = "/api/v1"

DEFAULT_USER_AGENT = "etoro-api/0.1 (portfolio-manager connector)"

MAX_RETRIES = 3
MAX_RETRY_AFTER_SECONDS = 60.0


class EtoroClientCore:
    """HTTP transport shared by the eToro client.

    Authentication uses two static keys generated in the eToro web UI
    (Settings -> Trading -> API Key Management): ``x-api-key`` and
    ``x-user-key``. Every request also carries a fresh ``x-request-id``
    UUID as required by the API.
    """

    def __init__(
        self,
        api_key: str,
        user_key: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        user_agent: str = DEFAULT_USER_AGENT,
        delay: float = 0.0,
        max_retries: int = MAX_RETRIES,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not api_key or not user_key:
            raise EtoroAuthError(
                "eToro Public API requires both x-api-key and x-user-key; "
                "generate them in Settings -> Trading -> API Key Management"
            )
        self.base_url = base_url.rstrip("/")
        self.delay = delay
        self.max_retries = max_retries
        self._authenticated = True
        self.session = client or httpx.AsyncClient(
            base_url=self.base_url,
            headers={
                "x-api-key": api_key,
                "x-user-key": user_key,
                "User-Agent": user_agent,
                "Accept": "application/json",
            },
        )

    @property
    def authenticated(self) -> bool:
        """API-key auth is static: the client is authenticated once built."""
        return self._authenticated

    async def __aenter__(self) -> "EtoroClientCore":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.close()

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        await self.session.aclose()

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """GET a JSON resource with polite delay and retry-on-429."""
        return await self._request("GET", path, params=params)

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
    ) -> Any:
        url = path if path.startswith("http") else f"{API_V1}{path}"
        for attempt in range(self.max_retries + 1):
            if self.delay:
                await asyncio.sleep(self.delay)
            headers = {"x-request-id": str(uuid.uuid4())}
            response = await self.session.request(
                method, url, params=params, json=json, headers=headers
            )
            if response.status_code == 429:
                if attempt < self.max_retries:
                    await asyncio.sleep(self._retry_after(response))
                    continue
                raise EtoroRateLimitError(
                    "eToro rate limit exceeded after retries",
                    retry_after=self._retry_after(response),
                )
            if response.status_code in (401, 403):
                raise EtoroAuthError(
                    f"eToro rejected the API keys (HTTP {response.status_code}); "
                    "check x-api-key and x-user-key"
                )
            if response.status_code >= 400:
                raise EtoroHTTPError(
                    f"eToro API request failed: {method} {url} "
                    f"-> HTTP {response.status_code}",
                    status_code=response.status_code,
                )
            if not response.content:
                return None
            try:
                return response.json()
            except ValueError as exc:
                raise EtoroDataError(
                    f"eToro API returned a non-JSON response "
                    f"(HTTP {response.status_code})"
                ) from exc
        raise EtoroRateLimitError(  # pragma: no cover - loop always returns/raises
            "eToro rate limit exceeded after retries", retry_after=None
        )

    @staticmethod
    def _retry_after(response: httpx.Response) -> float:
        raw = response.headers.get("Retry-After")
        try:
            seconds = float(raw) if raw else 1.0
        except ValueError:
            seconds = 1.0
        return max(0.0, min(seconds, MAX_RETRY_AFTER_SECONDS))