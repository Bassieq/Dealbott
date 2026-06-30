from __future__ import annotations

import os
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
        token = self.bot_token
        chat_id = self.chat_id

        self._logger.info("bot token detected: %s", bool(token))
        self._logger.info("chat id detected: %s", bool(chat_id))

        if not token or not chat_id:
            raise RuntimeError(
                "Telegram credentials missing: both bot token and chat id are required"
            )

        if score.score < profile.minimum_deal_score:
            self._mark_notified(profile.name, ad.url)
            return False

        if self._is_duplicate(profile.name, ad.url):
            return False

        url = self._build_url()
        text = self._build_message(ad, profile, score, market_context)
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "Markdown",
            "disable_web_page_preview": False,
        }

        response = await self._transport.post(url, json=payload, timeout=30)
        self._logger.info("HTTP status code: %s", response.status_code)
        self._logger.info("Telegram response body: %s", response.text)

        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict) or body.get("ok") is not True:
            raise RuntimeError(f"Telegram rejected request: {response.text}")

        self._mark_notified(profile.name, ad.url)

        return True

    def _is_duplicate(self, profile_name: str, ad_url: str) -> bool:
        with self._database_manager.get_connection() as connection:
            row = connection.execute(
                "SELECT 1 FROM notified_ads WHERE profile_name = ? AND ad_url = ?",
                (profile_name, ad_url),
            ).fetchone()
        return row is not None

    def _mark_notified(self, profile_name: str, ad_url: str) -> None:
        with self._database_manager.get_connection() as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO notified_ads (profile_name, ad_url, notified_at)
                VALUES (?, ?, ?)
                """,
                (
                    profile_name,
                    ad_url,
                    datetime.now(UTC).replace(microsecond=0).isoformat(),
                ),
            )
            connection.commit()

    async def close(self) -> None:
        if hasattr(self._transport, "_client"):
            await self._transport._client.aclose()
