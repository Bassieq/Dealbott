from __future__ import annotations

import asyncio
import os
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
        self._ensure_notification_state_table()

    def _ensure_notification_state_table(self) -> None:
        with self._database_manager.get_connection() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS notification_state (
                    profile_name TEXT NOT NULL,
                    ad_url TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (profile_name, ad_url)
                )
                """)
            connection.commit()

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
        return f"https://api.telegram.org/bot{token}/sendMessage"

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
        self._logger.info(
            "notify() called for ad '%s' (url=%s, price=%s, score=%s)",
            ad.title,
            ad.url,
            ad.price,
            score.score,
        )
        if not self.bot_token or not self.chat_id:
            self._logger.warning(
                "Telegram credentials are not configured. bot_token=%s, chat_id=%s",
                bool(self.bot_token),
                bool(self.chat_id),
            )
            return False
        self._logger.debug("Telegram credentials OK")
        if self._is_duplicate(profile, ad):
            self._logger.info(
                "Skipping duplicate notification for %s (profile=%s)",
                ad.url,
                profile.name,
            )
            return False
        self._logger.debug("Ad is not a duplicate")
        if score.score < profile.minimum_deal_score:
            self._logger.info(
                "Skipping notification for %s because score %s is below threshold %s",
                ad.url,
                score.score,
                profile.minimum_deal_score,
            )
            self._mark_state(profile, ad)
            return False
        self._logger.debug("Ad passed score threshold")
        message = self._build_message(ad, profile, score, market_context)
        self._logger.debug("Built message: %s", message)
        payload = {"chat_id": self.chat_id, "text": message, "parse_mode": "Markdown"}
        self._logger.debug("Payload: %s", payload)
        for attempt in range(3):
            try:
                url = self._build_url()
                self._logger.debug("Sending to Telegram API: %s", url)
                response = await self._transport.post(url, payload, timeout=10.0)
                self._logger.info("Telegram response status: %s", response.status_code)
                self._logger.info("Telegram response body: %s", response.text)
                response.raise_for_status()
                self._logger.info(
                    "Telegram notification sent successfully for ad '%s'",
                    ad.title,
                )
                self._mark_state(profile, ad)
                return True
            except Exception as exc:
                self._logger.warning(
                    "Telegram attempt %s failed for %s: %s",
                    attempt + 1,
                    ad.url,
                    exc,
                )
                if attempt == 2:
                    self._logger.error("All 3 Telegram attempts failed for %s", ad.url)
                    return False
                await asyncio.sleep(1)
        self._logger.error("Telegram notification failed for %s", ad.url)
        return False

    def _is_duplicate(self, profile: Profile, ad: Ad) -> bool:
        with self._database_manager.get_connection() as connection:
            row = connection.execute(
                """
                SELECT 1
                FROM notification_state
                WHERE profile_name = ? AND ad_url = ?
                LIMIT 1
                """,
                (profile.name, ad.url),
            ).fetchone()
        return row is not None

    def _mark_state(self, profile: Profile, ad: Ad) -> None:
        with self._database_manager.get_connection() as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO notification_state(profile_name, ad_url)
                VALUES(?, ?)
                """,
                (profile.name, ad.url),
            )
            connection.commit()

    async def close(self) -> None:
        if hasattr(self._transport, "_client"):
            await self._transport._client.aclose()
