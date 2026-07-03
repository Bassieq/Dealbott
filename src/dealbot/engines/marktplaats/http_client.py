from __future__ import annotations

import asyncio
import importlib.util
import random
import sqlite3
import time
from datetime import UTC, datetime
from urllib.parse import urlparse
from typing import Any

import httpx

from ...storage.database import DatabaseManager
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
        database_manager: DatabaseManager | None = None,
        metric_source: str = "marktplaats",
    ) -> None:
        self.base_url = base_url
        self.timeout = timeout
        self.rate_limit_delay = rate_limit_delay
        self.retry_attempts = max(1, retry_attempts)
        self.backoff_base_seconds = max(0.01, backoff_base_seconds)
        self.backoff_max_seconds = max(self.backoff_base_seconds, backoff_max_seconds)
        self._last_request_per_host: dict[str, float] = {}
        self._client = client or httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers=self._build_default_headers(),
            http2=self._http2_available(),
        )
        self._logger = Logger(name="dealbot.http_client").get_logger()
        self._consecutive_failures = 0
        self._database_manager = database_manager
        self._metric_source = metric_source

    def _build_default_headers(self) -> dict[str, str]:
        return {
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/126.0.0.0 Safari/537.36"
            ),
            "Accept": (
                "text/html,application/xhtml+xml,application/xml;q=0.9,"
                "image/avif,image/webp,*/*;q=0.8"
            ),
            "Accept-Language": "nl-NL,nl;q=0.9,en-US;q=0.8,en;q=0.7",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
            "Upgrade-Insecure-Requests": "1",
        }

    def _http2_available(self) -> bool:
        return importlib.util.find_spec("h2") is not None

    async def close(self) -> None:
        await self._client.aclose()

    async def get(
        self, url: str, *, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        host = urlparse(url).netloc or "default"
        for attempt in range(1, self.retry_attempts + 1):
            request_started = time.monotonic()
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
                self._record_request_metric(
                    url,
                    success=True,
                    response_time_ms=(time.monotonic() - request_started) * 1000,
                    retries=attempt - 1,
                    status_code=response.status_code,
                    error=None,
                )
                return response
            except (httpx.HTTPError, httpx.TimeoutException) as exc:
                self._consecutive_failures += 1
                self._record_request_metric(
                    url,
                    success=False,
                    response_time_ms=(time.monotonic() - request_started) * 1000,
                    retries=attempt - 1,
                    status_code=getattr(
                        getattr(exc, "response", None), "status_code", None
                    ),
                    error=str(exc),
                )
                self._increment_metric("marktplaats_retry_count", 1)
                self._increment_metric("marktplaats_failed_requests", 1)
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

    def _record_request_metric(
        self,
        url: str,
        *,
        success: bool,
        response_time_ms: float,
        retries: int,
        status_code: int | None,
        error: str | None,
    ) -> None:
        if self._database_manager is None:
            return
        now = datetime.now(UTC).replace(microsecond=0).isoformat()
        with self._database_manager.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO http_request_log (
                    source,
                    url,
                    success,
                    response_time_ms,
                    retries,
                    status_code,
                    error,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self._metric_source,
                    url,
                    1 if success else 0,
                    response_time_ms,
                    retries,
                    status_code,
                    error,
                    now,
                ),
            )
            self._set_metric(
                connection,
                (
                    "marktplaats_last_success_ts"
                    if success
                    else "marktplaats_last_failed_ts"
                ),
                float(datetime.now(UTC).timestamp()),
                now,
            )
            if success:
                row = connection.execute(
                    "SELECT AVG(response_time_ms) FROM http_request_log WHERE source = ? AND success = 1",
                    (self._metric_source,),
                ).fetchone()
                if row is not None and row[0] is not None:
                    self._set_metric(
                        connection,
                        "marktplaats_average_response_ms",
                        float(row[0]),
                        now,
                    )
            connection.commit()

    def _increment_metric(self, key: str, amount: int) -> None:
        if self._database_manager is None:
            return
        now = datetime.now(UTC).replace(microsecond=0).isoformat()
        with self._database_manager.get_connection() as connection:
            row = connection.execute(
                "SELECT value FROM runtime_metrics WHERE key = ?",
                (key,),
            ).fetchone()
            current = float(row["value"]) if row is not None else 0.0
            self._set_metric(connection, key, current + amount, now)
            connection.commit()

    def _set_metric(
        self, connection: sqlite3.Connection, key: str, value: float, updated_at: str
    ) -> None:
        connection.execute(
            """
            INSERT INTO runtime_metrics (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value=excluded.value,
                updated_at=excluded.updated_at
            """,
            (key, value, updated_at),
        )

    async def _wait_for_rate_limit(self, host: str) -> None:
        now = time.monotonic()
        last_request_at = self._last_request_per_host.get(host, 0.0)
        elapsed = now - last_request_at
        jitter = random.uniform(0, max(0.0, self.rate_limit_delay * 0.25))
        wait_time = max(0.0, self.rate_limit_delay - elapsed) + jitter
        if wait_time > 0:
            await asyncio.sleep(wait_time)
        self._last_request_per_host[host] = time.monotonic()

    async def get_json(self, url: str, *, headers: dict[str, str] | None = None) -> Any:
        response = await self.get(url, headers=headers)
        response.raise_for_status()
        return response.json()

    async def get_text(self, url: str, *, headers: dict[str, str] | None = None) -> str:
        response = await self.get(url, headers=headers)
        response.raise_for_status()
        return response.text
