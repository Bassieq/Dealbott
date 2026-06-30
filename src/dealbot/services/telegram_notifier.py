from __future__ import annotations

import os
import asyncio
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx

from ..core.config import Config
from ..models.ad import Ad
from ..profiles.models import Profile
from ..services.deal_scorer import DealScore
from ..storage.database import DatabaseManager
from ..utils.logging import Logger


class TelegramTransport(Protocol):
    async def post(
        self, url: str, json: dict[str, Any], timeout: float = 10.0
    ) -> httpx.Response: ...


class HttpxTelegramTransport:
    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client or httpx.AsyncClient(timeout=10.0)

    async def post(
        self, url: str, json: dict[str, Any], timeout: float = 10.0
    ) -> httpx.Response:
        return await self._client.post(url, json=json, timeout=timeout)


class TelegramNotifier:
    def __init__(
        self,
        config: Config | None = None,
        transport: TelegramTransport | None = None,
        database_manager: DatabaseManager | None = None,
    ) -> None:
        self._config = config or Config()
        self._transport = transport or HttpxTelegramTransport()
        self._database_manager = database_manager or DatabaseManager()
        self._database_manager.initialize()
        self._logger = Logger(name="dealbot.telegram").get_logger()

    @property
    def bot_token(self) -> str | None:
        return os.getenv("DEALBOT_TELEGRAM_BOT_TOKEN") or getattr(
            self._config, "telegram_bot_token", None
        )

    @property
    def chat_id(self) -> str | None:
        return os.getenv("DEALBOT_TELEGRAM_CHAT_ID") or getattr(
            self._config, "telegram_chat_id", None
        )

    def _build_url(self) -> str:
        token = self.bot_token
        if not token:
            raise ValueError("Telegram bot token is not configured")
        clean_token = token.strip()
        if not clean_token:
            raise ValueError("Telegram bot token is empty")
        if clean_token.lower().startswith("bot"):
            self._logger.warning(
                "Telegram bot token had unexpected 'bot' prefix; normalizing"
            )
            clean_token = clean_token[3:]
        return f"https://api.telegram.org/bot{clean_token}/sendMessage"

    def _build_safe_url(self, url: str) -> str:
        token = self.bot_token
        if not token:
            return url
        clean_token = token.strip()
        if clean_token.lower().startswith("bot"):
            clean_token = clean_token[3:]
        return url.replace(clean_token, "<redacted>", 1)

    def _build_message(
        self,
        ad: Ad,
        profile: Profile,
        score: DealScore,
        market_context: dict[str, Any] | None = None,
    ) -> str:
        price = ad.price if ad.price is not None else "N/A"
        location = "N/A"
        percentage_below_market = "N/A"
        first_image = ""
        if market_context:
            location = market_context.get("location", "N/A")
            percentage_below_market = market_context.get(
                "percentage_below_market", "N/A"
            )
            first_image = market_context.get("first_image", "") or ""
        message = (
            f"🔥 *{ad.title}*\n"
            f"💰 Price: {price}\n"
            f"⭐ Deal score: {score.score}\n"
            f"📉 Percentage below market: {percentage_below_market}\n"
            f"📍 Location: {location}\n"
            f"🔗 {ad.url}"
        )
        if first_image:
            message += f"\n🖼 {first_image}"
        return message

    async def notify(
        self,
        ad: Ad,
        profile: Profile,
        score: DealScore,
        market_context: dict[str, Any] | None = None,
    ) -> bool:
        if not profile.telegram_enabled:
            self._record_history(
                profile.name,
                ad.url,
                status="telegram_disabled",
                detail="profile telegram notifications disabled",
            )
            return False

        token = self.bot_token
        chat_id = self.chat_id

        self._logger.info("bot token detected: %s", bool(token))
        self._logger.info("chat id detected: %s", bool(chat_id))

        if not token or not chat_id:
            self._record_history(
                profile.name,
                ad.url,
                status="credentials_missing",
                detail="missing telegram credentials",
            )
            raise RuntimeError(
                "Telegram credentials missing: both bot token and chat id are required"
            )

        threshold = profile.effective_minimum_score()
        if score.score < threshold:
            self._mark_notified(profile.name, ad.url)
            self._record_history(
                profile.name,
                ad.url,
                status="below_threshold",
                detail=f"score={score.score}, threshold={threshold}",
            )
            return False

        if self._cooldown_active(profile.name, profile.notification_cooldown_minutes):
            self._record_history(
                profile.name,
                ad.url,
                status="cooldown",
                detail="notification cooldown active",
            )
            return False

        if self._is_duplicate(profile.name, ad.url):
            self._record_history(
                profile.name,
                ad.url,
                status="duplicate",
                detail="already notified",
            )
            return False

        url = self._build_url()
        text = self._build_message(ad, profile, score, market_context)
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "Markdown",
            "disable_web_page_preview": False,
        }

        response = await self._post_with_retry(url, payload)

        self._update_notification_delay_metric(ad.url)
        self._mark_notified(profile.name, ad.url)
        self._record_history(profile.name, ad.url, status="sent", detail="ok")

        return True

    async def _post_with_retry(
        self, url: str, payload: dict[str, Any]
    ) -> httpx.Response:
        attempts = max(1, int(getattr(self._config, "http_retry_attempts", 3)))
        base_backoff = float(getattr(self._config, "http_backoff_base_seconds", 0.5))
        max_backoff = float(getattr(self._config, "http_backoff_max_seconds", 30.0))
        timeout = float(getattr(self._config, "http_timeout_seconds", 30.0))

        last_error: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                response = await self._transport.post(
                    url, json=payload, timeout=timeout
                )
                self._logger.info("HTTP status code: %s", response.status_code)
                self._logger.info("Telegram response body: %s", response.text)
                if response.status_code in {429, 500, 502, 503, 504}:
                    raise httpx.HTTPStatusError(
                        f"Retryable status code: {response.status_code}",
                        request=response.request,
                        response=response,
                    )
                response.raise_for_status()
                body = response.json()
                if not isinstance(body, dict) or body.get("ok") is not True:
                    raise RuntimeError(f"Telegram rejected request: {response.text}")
                return response
            except (httpx.HTTPError, RuntimeError) as exc:
                last_error = exc
                if attempt >= attempts:
                    break
                delay = min(max_backoff, base_backoff * (2 ** (attempt - 1)))
                self._logger.warning(
                    "Telegram notify failed (attempt %s/%s). Retrying in %.2fs: %s",
                    attempt,
                    attempts,
                    delay,
                    exc,
                )
                await asyncio.sleep(delay)

        assert last_error is not None
        raise last_error

    def _is_duplicate(self, profile_name: str, ad_url: str) -> bool:
        with self._database_manager.get_connection() as connection:
            row = connection.execute(
                "SELECT 1 FROM notified_ads WHERE profile_name = ? AND ad_url = ?",
                (profile_name, ad_url),
            ).fetchone()
        return row is not None

    def _mark_notified(self, profile_name: str, ad_url: str) -> None:
        now_iso = datetime.now(UTC).replace(microsecond=0).isoformat()
        with self._database_manager.get_connection() as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO notified_ads (profile_name, ad_url, notified_at)
                VALUES (?, ?, ?)
                """,
                (
                    profile_name,
                    ad_url,
                    now_iso,
                ),
            )
            connection.execute(
                "UPDATE advertisements SET last_notified_at = ? WHERE url = ?",
                (now_iso, ad_url),
            )
            connection.commit()

    def _record_history(
        self, profile_name: str, ad_url: str, *, status: str, detail: str
    ) -> None:
        with self._database_manager.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO notification_history (profile_name, ad_url, status, detail, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    profile_name,
                    ad_url,
                    status,
                    detail,
                    datetime.now(UTC).replace(microsecond=0).isoformat(),
                ),
            )
            connection.commit()

    def _update_notification_delay_metric(self, ad_url: str) -> None:
        now = datetime.now(UTC)
        with self._database_manager.get_connection() as connection:
            row = connection.execute(
                "SELECT first_seen_at FROM advertisements WHERE url = ?",
                (ad_url,),
            ).fetchone()
            if row is None or row["first_seen_at"] is None:
                return
            try:
                first_seen = datetime.fromisoformat(row["first_seen_at"])
            except ValueError:
                return
            if first_seen.tzinfo is None:
                first_seen = first_seen.replace(tzinfo=UTC)
            delay_seconds = max(0.0, (now - first_seen.astimezone(UTC)).total_seconds())

            metric_row = connection.execute(
                "SELECT value FROM runtime_metrics WHERE key = ?",
                ("average_notification_delay_seconds",),
            ).fetchone()
            if metric_row is None:
                updated_value = delay_seconds
            else:
                current = float(metric_row["value"])
                updated_value = (current * 0.8) + (delay_seconds * 0.2)

            connection.execute(
                """
                INSERT INTO runtime_metrics(key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value=excluded.value,
                    updated_at=excluded.updated_at
                """,
                (
                    "average_notification_delay_seconds",
                    updated_value,
                    now.replace(microsecond=0).isoformat(),
                ),
            )
            connection.commit()

    def _cooldown_active(self, profile_name: str, cooldown_minutes: int) -> bool:
        if cooldown_minutes <= 0:
            return False
        with self._database_manager.get_connection() as connection:
            row = connection.execute(
                "SELECT MAX(notified_at) AS last_notified_at FROM notified_ads WHERE profile_name = ?",
                (profile_name,),
            ).fetchone()
        if row is None or row["last_notified_at"] is None:
            return False
        try:
            last_notified = datetime.fromisoformat(row["last_notified_at"])
        except ValueError:
            return False
        if last_notified.tzinfo is None:
            last_notified = last_notified.replace(tzinfo=UTC)
        elapsed_seconds = (
            datetime.now(UTC) - last_notified.astimezone(UTC)
        ).total_seconds()
        return elapsed_seconds < (cooldown_minutes * 60)

    async def close(self) -> None:
        if hasattr(self._transport, "_client"):
            await self._transport._client.aclose()
