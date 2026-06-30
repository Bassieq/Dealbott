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
from ..storage.repositories import AdvertisementRepository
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
        self._advertisement_repository = AdvertisementRepository(self._database_manager)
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
        if not self.bot_token or not self.chat_id:
            self._logger.warning("Telegram credentials are not configured")
            return False
        if self._advertisement_repository.exists(ad.url):
            self._logger.info("Skipping duplicate notification for %s", ad.url)
            return False
        if score.score < profile.minimum_deal_score:
            self._logger.info(
                "Skipping notification for %s because score %s is below threshold %s",
                ad.url,
                score.score,
                profile.minimum_deal_score,
            )
            self._mark_seen(ad)
            return False
        message = self._build_message(ad, profile, score, market_context)
        payload = {"chat_id": self.chat_id, "text": message, "parse_mode": "Markdown"}
        for attempt in range(3):
            try:
                response = await self._transport.post(
                    self._build_url(), payload, timeout=10.0
                )
                response.raise_for_status()
                self._mark_seen(ad)
                return True
            except Exception as exc:
                self._logger.warning(
                    "Telegram attempt %s failed for %s: %s", attempt + 1, ad.url, exc
                )
                if attempt == 2:
                    return False
                await asyncio.sleep(1)
        return False

    def _mark_seen(self, ad: Ad) -> None:
        from ..storage.repositories import AdvertisementRecord

        self._advertisement_repository.create(
            AdvertisementRecord(
                external_id=ad.url,
                title=ad.title,
                url=ad.url,
                price=ad.price,
                description=ad.description,
            )
        )
