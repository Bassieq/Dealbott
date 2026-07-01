from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx

from ..core.config import Config
from ..models.ad import Ad
from ..profiles.models import Profile
from ..services.ad_analyzer import AdAnalyzer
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
        ad_analyzer: AdAnalyzer | None = None,
    ) -> None:
        self._config = config or Config()
        self._transport = transport or HttpxTelegramTransport()
        self._database_manager = database_manager or DatabaseManager()
        self._database_manager.initialize()
        self._ad_analyzer = ad_analyzer or AdAnalyzer()
        self._logger = Logger(name="dealbot.telegram").get_logger()
        self._last_notification_reason = "transport error"

    @property
    def last_notification_reason(self) -> str:
        return self._last_notification_reason

    def _set_reason(self, reason: str) -> None:
        self._last_notification_reason = reason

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
        del profile, score
        location = self._resolve_location(ad, market_context)
        price = self._format_price(ad.price)
        summary = self._description_summary(ad.description)
        analysis = self._ad_analyzer.analyze(ad)

        lines: list[str] = [
            "📢 Nieuwe advertentie",
            "",
            "Titel:",
            ad.title,
            "",
            "Prijs:",
            price,
            "",
            "Locatie:",
            location,
            "",
            "🧠 Analyse",
            "",
        ]

        for entry in analysis.analysis_summary:
            lines.append(f"• {entry}")

        lines.extend(["", "🛵 Scooter", self._first_or_unknown(analysis.scooters), ""])

        lines.extend(["⚙️ Motorblok", ""])
        lines.append(f"• Motorblok: {self._first_or_unknown(analysis.engine_blocks)}")
        lines.append(f"• Cilinderinhoud: {self._first_or_unknown(analysis.displacements)}")

        lines.extend(["", "📦 Setup", ""])
        if analysis.likely_setup:
            lines.append(f"• Waarschijnlijke setup: {analysis.likely_setup}")
        if analysis.setup_class:
            lines.append(f"• Build class: {analysis.setup_class}")
        for build_name in analysis.recognized_builds:
            lines.append(f"• Herkende build: {build_name}")

        lines.extend(["", "🏷 Merken", ""])
        if analysis.parts_by_brand:
            for brand, items in analysis.parts_by_brand.items():
                lines.append(brand)
                for item in items:
                    lines.append(f"• {item}")
                lines.append("")
        elif analysis.brands_found:
            for brand in analysis.brands_found:
                lines.append(f"• {brand}")
        else:
            lines.append("• Geen merken gevonden")

        lines.extend(["", "🔩 Onderdelen", ""])
        all_parts = self._flatten_parts(analysis.found_parts)
        if all_parts:
            for part in all_parts:
                lines.append(f"• {part}")
        else:
            lines.append("• Geen herkende onderdelen")

        lines.extend(["", "🔧 Revisie", ""])
        if analysis.revision_status:
            lines.append(f"• Revisiestatus: {analysis.revision_status}")
        maintenance_entries = self._merge_unique(analysis.maintenance, analysis.revisions)
        if maintenance_entries:
            for feature in maintenance_entries:
                lines.append(f"• {feature.capitalize()}")
        else:
            lines.append("• Geen revisie-informatie gevonden")

        lines.extend(["", "🛠 Onderhoud", ""])
        if analysis.maintenance:
            for feature in analysis.maintenance:
                lines.append(f"• {feature.capitalize()}")
        else:
            lines.append("• Geen recent onderhoud genoemd")

        lines.extend(["", "🚀 Prestaties", ""])
        if analysis.performance:
            for item in analysis.performance:
                lines.append(f"• {item}")
        else:
            lines.append("• Geen prestaties genoemd")

        lines.extend(["", "⚠️ Schade", ""])
        if analysis.damage_by_category:
            for category, entries in analysis.damage_by_category.items():
                lines.append(category)
                for feature in entries:
                    lines.append(f"• {feature.capitalize()}")
                lines.append("")
        else:
            lines.append("• Geen schade-indicaties gevonden")

        lines.extend(["", "❗ Opmerkingen", ""])
        remarks: list[str] = []
        remarks.extend(analysis.inconsistencies)
        remarks.extend(analysis.missing_information)
        remarks.extend(missing_part.capitalize() for missing_part in analysis.missing_parts)
        if analysis.sales_reasons:
            remarks.extend(f"Verkoopreden: {reason.capitalize()}" for reason in analysis.sales_reasons)
        if remarks:
            for item in self._merge_unique(remarks, []):
                lines.append(f"• {item}")
        else:
            lines.append("• Geen aanvullende opmerkingen")

        lines.extend(["", "🔍 Technische beoordeling", ""])
        if analysis.technical_assessment:
            for item in analysis.technical_assessment:
                lines.append(f"• {item}")
        else:
            lines.append("• Nog geen technische samenhang herkend")

        lines.extend(["", "📋 Controlepunten", ""])
        if analysis.maintenance_checks:
            for item in analysis.maintenance_checks:
                lines.append(f"• {item}")
        else:
            lines.append("• Geen specifieke controlepunten afgeleid")

        lines.extend(["", "🧠 Technische conclusie", ""])
        for item in analysis.technical_conclusion:
            lines.append(f"• {item}")

        lines.extend([
            "",
            "📖 Omschrijving",
            "",
            summary,
            "",
            "🔗 Link",
            "",
            ad.url,
        ])

        return "\n".join(lines)

    def _flatten_parts(self, categorized_parts: dict[str, list[str]]) -> list[str]:
        flattened: list[str] = []
        seen: set[str] = set()
        for parts in categorized_parts.values():
            for part in parts:
                marker = part.lower()
                if marker in seen:
                    continue
                seen.add(marker)
                flattened.append(part)
        return flattened

    def _merge_unique(self, first: list[str], second: list[str]) -> list[str]:
        merged: list[str] = []
        seen: set[str] = set()
        for source in (first, second):
            for item in source:
                marker = item.lower()
                if marker in seen:
                    continue
                seen.add(marker)
                merged.append(item)
        return merged

    def _first_or_unknown(self, values: list[str]) -> str:
        if not values:
            return "Onbekend"
        return values[0]

    def _format_price(self, price: float | None) -> str:
        if price is None:
            return "Onbekend"
        value = f"{price:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
        if value.endswith(",00"):
            value = value[:-3]
        return f"€{value}"

    def _resolve_location(self, ad: Ad, market_context: dict[str, Any] | None) -> str:
        raw_location = ad.location
        if raw_location is None and market_context is not None:
            raw_location = market_context.get("location")
        if raw_location is None:
            return "Onbekend"
        location = str(raw_location).strip()
        if not location or location.lower() == "none":
            return "Onbekend"
        return location

    def _description_summary(self, description: str | None) -> str:
        text = (description or "").strip()
        if not text:
            return "Geen omschrijving beschikbaar"
        compact = " ".join(text.split())
        if len(compact) <= 260:
            return compact
        return f"{compact[:257].rstrip()}..."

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
            self._set_reason("missing configuration")
            self._record_notification_history(
                profile.name,
                ad.url,
                status="missing_configuration",
                detail="telegram bot token or chat id missing",
            )
            return False

        if not profile.telegram_enabled:
            self._set_reason("telegram disabled")
            self._record_notification_history(
                profile.name,
                ad.url,
                status="telegram_disabled",
                detail="telegram disabled for profile",
            )
            return False

        threshold = profile.effective_minimum_score()
        if score.score < threshold:
            self._set_reason("below score threshold")
            self._record_notification_history(
                profile.name,
                ad.url,
                status="below_threshold",
                detail=f"score={score.score} threshold={threshold}",
            )
            return False

        if self._was_notified(profile.name, ad.url):
            self._set_reason("duplicate")
            self._record_notification_history(
                profile.name,
                ad.url,
                status="duplicate",
                detail="already notified",
            )
            return False

        cooldown_minutes = max(0, int(profile.notification_cooldown_minutes or 0))
        if cooldown_minutes > 0 and self._in_cooldown(ad.url, cooldown_minutes):
            self._set_reason("cooldown active")
            self._record_notification_history(
                profile.name,
                ad.url,
                status="cooldown",
                detail=f"cooldown={cooldown_minutes}m",
            )
            return False

        message = self._build_message(ad, profile, score, market_context)
        url = self._build_url()
        payload = {
            "chat_id": chat_id,
            "text": message,
            "parse_mode": "Markdown",
            "disable_web_page_preview": False,
        }

        try:
            response = await self._transport.post(url, json=payload, timeout=30.0)
            self._logger.info("HTTP status code: %s", response.status_code)
            response.raise_for_status()
            body = response.json()
            if not isinstance(body, dict) or body.get("ok") is not True:
                raise RuntimeError(f"Telegram rejected request: {response.text}")

            self._mark_notified(profile.name, ad.url)
            self._set_last_notified_at(ad.url)
            self._set_reason("sent")
            self._record_notification_history(
                profile.name,
                ad.url,
                status="sent",
                detail="ok",
            )
            return True
        except Exception as exc:
            self._set_reason("transport error")
            self._logger.warning(
                "Telegram send failed url=%s error=%s",
                self._build_safe_url(url),
                str(exc),
            )
            self._record_notification_history(
                profile.name,
                ad.url,
                status="transport_error",
                detail=str(exc),
            )
            return False

    def _was_notified(self, profile_name: str, ad_url: str) -> bool:
        with self._database_manager.get_connection() as connection:
            row = connection.execute(
                "SELECT 1 FROM notified_ads WHERE profile_name = ? AND ad_url = ?",
                (profile_name, ad_url),
            ).fetchone()
            if row is not None:
                return True

            history_row = connection.execute(
                """
                SELECT 1
                FROM notification_history
                WHERE profile_name = ?
                  AND ad_url = ?
                  AND status IN ('sent', 'duplicate')
                LIMIT 1
                """,
                (profile_name, ad_url),
            ).fetchone()
        return history_row is not None

    def _in_cooldown(self, ad_url: str, cooldown_minutes: int) -> bool:
        with self._database_manager.get_connection() as connection:
            row = connection.execute(
                "SELECT last_notified_at FROM advertisements WHERE url = ? OR external_id = ? LIMIT 1",
                (ad_url, ad_url),
            ).fetchone()
        if row is None or row["last_notified_at"] is None:
            return False
        try:
            notified_at = datetime.fromisoformat(str(row["last_notified_at"]))
        except ValueError:
            return False
        if notified_at.tzinfo is None:
            notified_at = notified_at.replace(tzinfo=UTC)
        elapsed_seconds = (datetime.now(UTC) - notified_at.astimezone(UTC)).total_seconds()
        return elapsed_seconds < (cooldown_minutes * 60)

    def _set_last_notified_at(self, ad_url: str) -> None:
        now_iso = datetime.now(UTC).replace(microsecond=0).isoformat()
        with self._database_manager.get_connection() as connection:
            connection.execute(
                "UPDATE advertisements SET last_notified_at = ? WHERE url = ? OR external_id = ?",
                (now_iso, ad_url, ad_url),
            )
            connection.commit()

    def _mark_notified(self, profile_name: str, ad_url: str) -> None:
        now_iso = datetime.now(UTC).replace(microsecond=0).isoformat()
        with self._database_manager.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO notified_ads(profile_name, ad_url, notified_at)
                VALUES (?, ?, ?)
                ON CONFLICT(profile_name, ad_url) DO UPDATE SET
                    notified_at = excluded.notified_at
                """,
                (profile_name, ad_url, now_iso),
            )
            connection.commit()

    def _record_notification_history(
        self,
        profile_name: str,
        ad_url: str,
        *,
        status: str,
        detail: str,
    ) -> None:
        created_at = datetime.now(UTC).replace(microsecond=0).isoformat()
        with self._database_manager.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO notification_history(profile_name, ad_url, status, detail, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (profile_name, ad_url, status, detail, created_at),
            )
            connection.commit()

    async def close(self) -> None:
        if hasattr(self._transport, "_client"):
            await self._transport._client.aclose()
