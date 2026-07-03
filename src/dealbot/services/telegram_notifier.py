from __future__ import annotations

import os
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import httpx

from ..core.config import Config
from ..models.ad import Ad
from ..profiles.models import Profile
from ..services.deal_intelligence import DealIntelligenceService
from ..services.deal_scorer import DealScore
from .intelligence.telegram_formatter import TelegramFormatter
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
        intelligence_service: DealIntelligenceService | None = None,
        ad_analyzer: Any | None = None,
    ) -> None:
        del ad_analyzer
        self._config = config or Config()
        self._transport = transport or HttpxTelegramTransport()
        self._database_manager = database_manager or DatabaseManager()
        self._database_manager.initialize()
        self._intelligence = intelligence_service or DealIntelligenceService()
        self._formatter = TelegramFormatter(
            data_dir=Path(__file__).resolve().parent.parent / "data" / "intelligence"
        )
        self._logger = Logger(name="dealbot.telegram").get_logger()
        self._last_notification_reason = "transport error"
        self._last_notification_trace: dict[str, Any] | None = None

    @property
    def last_notification_reason(self) -> str:
        return self._last_notification_reason

    @property
    def last_notification_trace(self) -> dict[str, Any] | None:
        return self._last_notification_trace

    def _set_reason(self, reason: str) -> None:
        self._last_notification_reason = reason

    def _flow(self, ad: Ad, message: str) -> None:
        self._logger.info("NOTIFY FLOW ad='%s' %s", ad.title, message)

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
        kenmerken = None
        resolved_ad = ad
        if isinstance(market_context, dict):
            possible = market_context.get("properties")
            if isinstance(possible, dict):
                kenmerken = possible
            location = market_context.get("location")
            if location and not (getattr(ad, "location", None) or "").strip():
                resolved_ad = replace(ad, location=str(location))
        result = self._intelligence.analyze(ad, kenmerken=kenmerken)
        return self._formatter.format(resolved_ad, result)

    async def notify(
        self,
        ad: Ad,
        profile: Profile,
        score: DealScore,
        market_context: dict[str, Any] | None = None,
        *,
        ignore_score: bool = False,
        ignore_duplicate_check: bool = False,
        ignore_cooldown: bool = False,
        ignore_notification_history: bool = False,
    ) -> bool:
        token = self.bot_token
        chat_id = self.chat_id
        message_created = False
        response_status: int | None = None
        already_notified = self._was_notified(profile.name, ad.url)
        steps: list[dict[str, Any]] = []

        def record_step(
            name: str,
            *,
            passed: bool,
            detail: str | None = None,
            ignored: bool = False,
        ) -> None:
            steps.append(
                {
                    "step": name,
                    "passed": passed,
                    "detail": detail,
                    "ignored": ignored,
                }
            )

        self._flow(ad, "AD PASSED FILTERS")
        self._flow(ad, "->")
        self._flow(
            ad,
            f"CHECK TELEGRAM ENABLED {'OK' if profile.telegram_enabled else 'NO'}",
        )

        def log_decision(*, sent: bool, reason: str) -> None:
            self._last_notification_trace = {
                "advertisement": ad.title,
                "profile": profile.name,
                "sent": sent,
                "reason": reason,
                "message_created": message_created,
                "response_status": response_status,
                "steps": list(steps),
            }
            self._logger.info("--------------------------------------------------")
            self._logger.info("Advertisement:")
            self._logger.info("%s", ad.title)
            self._logger.info("Notifier:")
            self._logger.info("Telegram enabled: %s", "YES" if profile.telegram_enabled else "NO")
            self._logger.info(
                "Already notified: %s",
                "YES" if already_notified else "NO",
            )
            self._logger.info("Bot configured: %s", "YES" if token else "NO")
            self._logger.info("Chat configured: %s", "YES" if chat_id else "NO")
            self._logger.info("Message created: %s", "YES" if message_created else "NO")
            self._logger.info(
                "Telegram API response: %s",
                response_status if response_status is not None else "N/A",
            )
            self._logger.info("Pipeline:")
            for step in steps:
                prefix = "✓" if step["passed"] else "✗"
                ignored = " [ignored]" if step["ignored"] else ""
                detail = f" ({step['detail']})" if step["detail"] else ""
                self._logger.info("%s %s%s%s", prefix, step["step"], ignored, detail)
            self._logger.info("FINAL RESULT:")
            self._logger.info("%s", "SENT" if sent else "REJECTED")
            if not sent:
                self._logger.info("Advertisement rejected")
            self._logger.info("%s", "SENT" if sent else "SKIPPED")
            self._logger.info("Reason:")
            self._logger.info("%s", reason)
            self._logger.info("--------------------------------------------------")

        self._logger.info("bot token detected: %s", bool(token))
        self._logger.info("chat id detected: %s", bool(chat_id))
        self._logger.info(
            "FLOW notifier=telegram stage=NOTIFY_ENTRY ad='%s' profile='%s' score=%s telegram_enabled=%s",
            ad.title,
            profile.name,
            score.score,
            profile.telegram_enabled,
        )

        if not token or not chat_id:
            self._flow(ad, "->")
            self._flow(ad, "SKIPPED: missing configuration (bot token/chat id)")
            self._set_reason("missing configuration")
            record_step(
                "Telegram configured",
                passed=False,
                detail="bot token or chat id missing",
            )
            self._record_notification_history(
                profile.name,
                ad.url,
                status="missing_configuration",
                detail="telegram bot token or chat id missing",
            )
            self._logger.info(
                "FLOW notifier=telegram stage=FAILED ad='%s' reason='missing configuration'",
                ad.title,
            )
            log_decision(sent=False, reason="missing configuration")
            return False

        if not profile.telegram_enabled:
            self._flow(ad, "->")
            self._flow(ad, "SKIPPED: telegram_enabled = False")
            self._set_reason("telegram disabled")
            record_step("Telegram enabled", passed=False, detail="disabled in profile")
            self._record_notification_history(
                profile.name,
                ad.url,
                status="telegram_disabled",
                detail="telegram disabled for profile",
            )
            self._logger.info(
                "FLOW notifier=telegram stage=FAILED ad='%s' reason='telegram disabled'",
                ad.title,
            )
            log_decision(sent=False, reason="telegram disabled")
            return False

        threshold = profile.effective_minimum_score()
        self._flow(ad, "->")
        self._flow(
            ad,
            f"CHECK SCORE threshold={threshold} score={score.score} {'OK' if score.score >= threshold else 'NO'}",
        )
        if ignore_score:
            record_step(
                "Score threshold",
                passed=True,
                detail=f"threshold={threshold} score={score.score}",
                ignored=True,
            )
        elif score.score < threshold:
            self._flow(ad, "->")
            self._flow(ad, "SKIPPED: below score threshold")
            self._set_reason("below score threshold")
            record_step(
                "Score threshold",
                passed=False,
                detail=f"threshold={threshold} score={score.score}",
            )
            self._record_notification_history(
                profile.name,
                ad.url,
                status="below_threshold",
                detail=f"score={score.score} threshold={threshold}",
            )
            self._logger.info(
                "FLOW notifier=telegram stage=FAILED ad='%s' reason='below score threshold'",
                ad.title,
            )
            log_decision(sent=False, reason="below score threshold")
            return False
        else:
            record_step(
                "Score threshold",
                passed=True,
                detail=f"threshold={threshold} score={score.score}",
            )

        self._flow(ad, "->")
        self._flow(
            ad,
            f"CHECK DUPLICATE {'NO' if already_notified else 'OK'}",
        )
        if ignore_duplicate_check or ignore_notification_history:
            record_step(
                "Duplicate check",
                passed=True,
                detail="ignored in test mode",
                ignored=True,
            )
        elif already_notified:
            self._flow(ad, "->")
            self._flow(ad, "SKIPPED: notification_history/duplicate")
            self._set_reason("duplicate")
            record_step("Duplicate check", passed=False, detail="already notified")
            self._record_notification_history(
                profile.name,
                ad.url,
                status="duplicate",
                detail="already notified",
            )
            self._logger.info(
                "FLOW notifier=telegram stage=FAILED ad='%s' reason='already notified'",
                ad.title,
            )
            log_decision(sent=False, reason="already notified")
            return False
        else:
            record_step("Duplicate check", passed=True, detail="no previous notification")

        cooldown_minutes = max(0, int(profile.notification_cooldown_minutes or 0))
        cooldown_active = (
            cooldown_minutes > 0 and self._in_cooldown(ad.url, cooldown_minutes)
        )
        self._flow(ad, "->")
        self._flow(
            ad,
            f"CHECK COOLDOWN minutes={cooldown_minutes} {'NO' if cooldown_active else 'OK'}",
        )
        if ignore_cooldown:
            record_step(
                "Cooldown",
                passed=True,
                detail=f"minutes={cooldown_minutes}",
                ignored=True,
            )
        elif cooldown_active:
            self._flow(ad, "->")
            self._flow(ad, "SKIPPED: cooldown")
            self._set_reason("cooldown active")
            record_step("Cooldown", passed=False, detail=f"minutes={cooldown_minutes}")
            self._record_notification_history(
                profile.name,
                ad.url,
                status="cooldown",
                detail=f"cooldown={cooldown_minutes}m",
            )
            self._logger.info(
                "FLOW notifier=telegram stage=FAILED ad='%s' reason='cooldown active'",
                ad.title,
            )
            log_decision(sent=False, reason="cooldown active")
            return False
        else:
            record_step("Cooldown", passed=True, detail=f"minutes={cooldown_minutes}")

        self._flow(ad, "->")
        self._flow(ad, "BUILD MESSAGE OK")
        self._logger.info(
            "FLOW notifier=telegram stage=BUILD_MESSAGE ad='%s'",
            ad.title,
        )
        try:
            message = self._build_message(ad, profile, score, market_context)
            message_created = True
            record_step("Message built", passed=True)
        except Exception as exc:
            self._flow(ad, "->")
            self._flow(ad, f"SKIPPED: failed while building telegram message ({exc})")
            self._set_reason("failed while building telegram message")
            record_step("Message built", passed=False, detail=str(exc))
            self._record_notification_history(
                profile.name,
                ad.url,
                status="message_build_error",
                detail=str(exc),
            )
            self._logger.info(
                "FLOW notifier=telegram stage=FAILED ad='%s' reason='failed while building telegram message'",
                ad.title,
            )
            log_decision(sent=False, reason="failed while building telegram message")
            return False
        url = self._build_url()
        payload = {
            "chat_id": chat_id,
            "text": message,
            "parse_mode": "Markdown",
            "disable_web_page_preview": False,
        }
        self._logger.info(
            "FLOW notifier=telegram stage=SEND_TELEGRAM ad='%s'",
            ad.title,
        )
        self._flow(ad, "->")
        self._flow(ad, "SEND TELEGRAM ...")

        try:
            response = await self._transport.post(url, json=payload, timeout=30.0)
            response_status = response.status_code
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
            self._logger.info(
                "FLOW notifier=telegram stage=SUCCESS ad='%s'",
                ad.title,
            )
            self._flow(ad, "->")
            self._flow(ad, "SEND TELEGRAM OK")
            record_step("Telegram sent", passed=True)
            log_decision(sent=True, reason="sent")
            return True
        except Exception as exc:
            self._flow(ad, "->")
            self._flow(ad, f"SKIPPED: exception during send ({exc})")
            self._set_reason("transport error")
            record_step("Telegram sent", passed=False, detail=str(exc))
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
            self._logger.info(
                "FLOW notifier=telegram stage=FAILED ad='%s' reason='transport error'",
                ad.title,
            )
            log_decision(sent=False, reason="transport error")
            return False

    def _was_notified(self, profile_name: str, ad_url: str) -> bool:
        with self._database_manager.get_connection() as connection:
            row = connection.execute(
                "SELECT 1 FROM notified_ads WHERE profile_name = ? AND ad_url = ?",
                (profile_name, ad_url),
            ).fetchone()
            if row is not None:
                self._logger.info(
                    "NOTIFY FLOW duplicate-check: notified_ads hit profile='%s' ad='%s'",
                    profile_name,
                    ad_url,
                )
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
        if history_row is not None:
            self._logger.info(
                "NOTIFY FLOW duplicate-check: notification_history hit profile='%s' ad='%s'",
                profile_name,
                ad_url,
            )
        return history_row is not None

    def _in_cooldown(self, ad_url: str, cooldown_minutes: int) -> bool:
        with self._database_manager.get_connection() as connection:
            row = connection.execute(
                "SELECT last_notified_at FROM advertisements WHERE url = ? OR external_id = ? LIMIT 1",
                (ad_url, ad_url),
            ).fetchone()
        if row is None or row["last_notified_at"] is None:
            self._logger.info(
                "NOTIFY FLOW cooldown-check: no last_notified_at for ad='%s'", ad_url
            )
            return False
        try:
            notified_at = datetime.fromisoformat(str(row["last_notified_at"]))
        except ValueError:
            self._logger.info(
                "NOTIFY FLOW cooldown-check: invalid timestamp for ad='%s' value='%s'",
                ad_url,
                row["last_notified_at"],
            )
            return False
        if notified_at.tzinfo is None:
            notified_at = notified_at.replace(tzinfo=UTC)
        elapsed_seconds = (datetime.now(UTC) - notified_at.astimezone(UTC)).total_seconds()
        self._logger.info(
            "NOTIFY FLOW cooldown-check: ad='%s' elapsed=%.1fs threshold=%.1fs",
            ad_url,
            elapsed_seconds,
            cooldown_minutes * 60,
        )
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
