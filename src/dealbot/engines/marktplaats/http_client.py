from __future__ import annotations

import asyncio
import time
from urllib.parse import urlparse
from typing import Any

import httpx

from ...utils.logging import Logger


class AsyncHttpClient:
    def __init__(
        self,
        *,
        base_url: str = "https://www.marktplaats.nl",
        timeout: float = 10.0,
        rate_limit_delay: float = 1.0,
        retry_attempts: int = 4,
        backoff_base_seconds: float = 0.5,
        backoff_max_seconds: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url
        self.timeout = timeout
        self.rate_limit_delay = rate_limit_delay
        self.retry_attempts = max(1, retry_attempts)
        self.backoff_base_seconds = max(0.01, backoff_base_seconds)
        self.backoff_max_seconds = max(self.backoff_base_seconds, backoff_max_seconds)
        self._last_request_per_host: dict[str, float] = {}
        self._client = client or httpx.AsyncClient(timeout=timeout, follow_redirects=True)
        self._logger = Logger(name="dealbot.http_client").get_logger()
        self._consecutive_failures = 0

    async def close(self) -> None:
        await self._client.aclose()

    async def get(
        self, url: str, *, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        host = urlparse(url).netloc or "default"
        for attempt in range(1, self.retry_attempts + 1):
            try:
                await self._wait_for_rate_limit(host)
                response = await self._client.get(url, headers=headers)
                if response.status_code in {429, 500, 502, 503, 504}:
                    raise httpx.HTTPStatusError(
                        f"Retryable status code: {response.status_code}",
                        request=response.request,
                        response=response,
                    )
                if self._consecutive_failures > 0:
                    self._logger.info(
                        "Recovered HTTP connectivity after %s failures",
                        self._consecutive_failures,
                    )
                self._consecutive_failures = 0
                return response
            except (httpx.HTTPError, httpx.TimeoutException) as exc:
                self._consecutive_failures += 1
                if attempt >= self.retry_attempts:
                    self._logger.error(
                        "HTTP request failed after %s attempts: %s",
                        attempt,
                        exc,
                    )
                    raise
                backoff = min(
                    self.backoff_max_seconds,
                    self.backoff_base_seconds * (2 ** (attempt - 1)),
                )
                self._logger.warning(
                    "HTTP request failed (attempt %s/%s). Retrying in %.2fs: %s",
                    attempt,
                    self.retry_attempts,
                    backoff,
                    exc,
                )
                await asyncio.sleep(backoff)

        raise RuntimeError("unreachable")

    async def _wait_for_rate_limit(self, host: str) -> None:
        now = time.monotonic()
        last_request_at = self._last_request_per_host.get(host, 0.0)
        elapsed = now - last_request_at
        if last_request_at and elapsed < self.rate_limit_delay:
            await asyncio.sleep(self.rate_limit_delay - elapsed)
        self._last_request_per_host[host] = time.monotonic()

    async def get_json(self, url: str, *, headers: dict[str, str] | None = None) -> Any:
        response = await self.get(url, headers=headers)
        response.raise_for_status()
        return response.json()

    async def get_text(self, url: str, *, headers: dict[str, str] | None = None) -> str:
        response = await self.get(url, headers=headers)
        response.raise_for_status()
        return response.text
