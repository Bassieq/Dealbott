from __future__ import annotations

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
        return f"https://api.telegram.org/bot{token}/sendMessage"

    def _build_safe_url(self) -> str:
        return "https://api.telegram.org/bot<redacted>/sendMessage"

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
        del ad, profile, score, market_context

        token = self.bot_token
        chat_id = self.chat_id

        self._logger.info("bot token detected: %s", bool(token))
        self._logger.info("chat id detected: %s", bool(chat_id))

        if not token or not chat_id:
            raise RuntimeError(
                "Telegram credentials missing: both bot token and chat id are required"
            )

        url = self._build_url()
        safe_url = self._build_safe_url()
        payload = {"chat_id": chat_id, "text": "DealBot test message"}

        self._logger.info("HTTP request URL: %s", safe_url)
        response = await self._transport.post(url, payload, timeout=10.0)
        self._logger.info("HTTP status code: %s", response.status_code)
        self._logger.info("Telegram response body: %s", response.text)

        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict) or body.get("ok") is not True:
            raise RuntimeError(f"Telegram rejected request: {response.text}")

        return True

    async def close(self) -> None:
        if hasattr(self._transport, "_client"):
            await self._transport._client.aclose()
