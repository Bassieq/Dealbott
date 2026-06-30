from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx


class AsyncHttpClient:
    def __init__(
        self,
        *,
        base_url: str = "https://www.marktplaats.nl",
        timeout: float = 10.0,
        rate_limit_delay: float = 1.0,
    ) -> None:
        self.base_url = base_url
        self.timeout = timeout
        self.rate_limit_delay = rate_limit_delay
        self._last_request_at = 0.0
        self._client = httpx.AsyncClient(timeout=timeout, follow_redirects=True)

    async def close(self) -> None:
        await self._client.aclose()

    async def get(
        self, url: str, *, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        now = time.monotonic()
        elapsed = now - self._last_request_at
        if self._last_request_at and elapsed < self.rate_limit_delay:
            await asyncio.sleep(self.rate_limit_delay - elapsed)
        self._last_request_at = time.monotonic()
        return await self._client.get(url, headers=headers)

    async def get_json(self, url: str, *, headers: dict[str, str] | None = None) -> Any:
        response = await self.get(url, headers=headers)
        response.raise_for_status()
        return response.json()

    async def get_text(self, url: str, *, headers: dict[str, str] | None = None) -> str:
        response = await self.get(url, headers=headers)
        response.raise_for_status()
        return response.text
