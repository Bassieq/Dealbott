from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import resource
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .core.config import Config
from .engines.marktplaats.engine import MarktplaatsEngine
from .engines.marktplaats.http_client import AsyncHttpClient
from .models.search import Search
from .profiles.manager import ProfileManager
from .profiles.models import Profile
from .services.deal_scorer import DealScorer
from .services.market_intelligence import MarketIntelligenceEngine
from .services.market_analyzer import MarketAnalyzer
from .services.scheduler import Scheduler
from .services.search_manager import SearchManager
from .services.telegram_notifier import TelegramNotifier
from .storage.database import DatabaseManager
from .utils.logging import Logger


class DealBotApp:
    def __init__(
        self,
        settings: Config | None = None,
        profile_manager: ProfileManager | None = None,
        search_manager: SearchManager | None = None,
        engine: MarktplaatsEngine | None = None,
        market_analyzer: MarketAnalyzer | None = None,
        market_intelligence: MarketIntelligenceEngine | None = None,
        deal_scorer: DealScorer | None = None,
        notifier: TelegramNotifier | None = None,
        scheduler: Scheduler | None = None,
    ) -> None:
        self.settings = settings or Config()
        self.logger = Logger(
            name="dealbot.app",
            level=self.settings.log_level,
            log_file=self.settings.log_file,
            max_bytes=self.settings.log_max_bytes,
            backup_count=self.settings.log_backup_count,
        ).get_logger()
        self.database = DatabaseManager(self.settings.database_path)
        if profile_manager is not None:
            self.database = profile_manager._database_manager
        self.profile_manager = profile_manager or ProfileManager(self.database)
        self.search_manager = search_manager or SearchManager(self.database)
        self.engine = engine or MarktplaatsEngine(
            client=AsyncHttpClient(
                timeout=self.settings.http_timeout_seconds,
                rate_limit_delay=self.settings.rate_limit_delay_seconds,
                retry_attempts=self.settings.http_retry_attempts,
                backoff_base_seconds=self.settings.http_backoff_base_seconds,
                backoff_max_seconds=self.settings.http_backoff_max_seconds,
                database_manager=self.database,
            )
        )
        self.deal_scorer = deal_scorer or DealScorer(self.database)
        self.market_analyzer = market_analyzer or MarketAnalyzer(
            self.database, self.deal_scorer
        )
        self.market_intelligence = market_intelligence or MarketIntelligenceEngine(
            self.database
        )
        self.notifier = notifier or TelegramNotifier(
            self.settings, database_manager=self.database
        )
        self.logger.debug(
            "TelegramNotifier instantiated: bot_token=%s, chat_id=%s",
            bool(self.notifier.bot_token),
            bool(self.notifier.chat_id),
        )
        self.scheduler = scheduler or Scheduler(
            self.profile_manager,
            watchdog_interval=self.settings.scheduler_watchdog_interval_seconds,
            graceful_shutdown_timeout=self.settings.graceful_shutdown_timeout_seconds,
        )
        self.initialized = False
        self._shutdown_event = asyncio.Event()
        self._profiles_loaded: list[Profile] = []
        self._started_monotonic = time.monotonic()
        self._metrics: dict[str, float] = {
            "ads_found": 0.0,
            "ads_notified": 0.0,
            "errors": 0.0,
        }

    def initialize(self) -> None:
        if self.initialized:
            return
        self.database.initialize()
        self.profile_manager._database_manager = self.database
        self.search_manager._database_manager = self.database
        self.deal_scorer._database_manager = self.database
        self.market_analyzer._database_manager = self.database
        self.market_intelligence._database_manager = self.database
        self.notifier._database_manager = self.database
        self._profiles_loaded = self.profile_manager.list_active()
        self._load_metrics()
        self._started_monotonic = time.monotonic()
        self.logger.info("DealBot initialized")
        self.initialized = True

    def run(self) -> None:
        try:
            asyncio.run(self.run_forever())
        except KeyboardInterrupt:
            self.logger.info("Shutdown requested")

    async def run_forever(self) -> None:
        self.initialize()
        self._log_startup_banner()
        await self._start_runtime()

    async def test_once(self) -> dict[str, Any]:
        self.initialize()
        profiles = self.profile_manager.list_active()
        if not profiles:
            return {"status": "ok", "profiles": 0}
        return await self._run_profile_job(profiles[0])

    async def profile_test(self, profile_name: str) -> dict[str, int | str | float]:
        self.initialize()
        profile = self.profile_manager.get(profile_name)
        if profile is None:
            raise LookupError(f"Profile '{profile_name}' not found")

        search = Search(
            query=profile.effective_query(),
            location=(
                profile.location
                or (profile.allowed_locations[0] if profile.allowed_locations else None)
            ),
            postal_code=profile.postal_code,
            radius_km=profile.radius_km,
            category=profile.category,
            condition=profile.condition,
            max_results=50,
        )
        started = time.monotonic()
        ads = await self.engine.search(search)
        sync = await self.search_manager.synchronize_profile_ads(profile.name, ads)
        filtered_ads = self._apply_profile_filters(profile, ads)
        threshold = profile.effective_minimum_score()
        notify_candidates = 0
        for ad in filtered_ads:
            context = {
                "similar_prices": [ad.price] if ad.price is not None else [],
                "age_days": 1,
                "image_count": 1 if ad.image else 0,
                "seller_reputation": 4.0,
            }
            score = self.deal_scorer.score_ad(ad, context)
            if profile.telegram_enabled and score.score >= threshold:
                notify_candidates += 1

        with self.database.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO profile_test_runs(
                    profile_name,
                    ads_found,
                    ads_after_filters,
                    ads_would_notify,
                    created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    profile.name,
                    len(ads),
                    len(filtered_ads),
                    notify_candidates,
                    datetime.now(UTC).replace(microsecond=0).isoformat(),
                ),
            )
            connection.commit()

        return {
            "profile": profile.name,
            "search_duration_seconds": round(time.monotonic() - started, 3),
            "ads_found": len(ads),
            "new_ads": len(sync.new_ads),
            "duplicates": sync.duplicates,
            "ads_after_filters": len(filtered_ads),
            "filtered": max(0, len(ads) - len(filtered_ads)),
            "ads_would_notify": notify_candidates,
        }

    async def doctor(self) -> dict[str, Any]:
        self.initialize()
        health = self.health_check()
        return {
            "status": "ok",
            "profiles": len(self.profile_manager.list_active()),
            "database": str(self.database.db_path),
            "engine": self.engine.__class__.__name__,
            "notifier_configured": bool(
                self.notifier.bot_token and self.notifier.chat_id
            ),
            "health": health,
        }

    def status_snapshot(self) -> dict[str, Any]:
        self.initialize()
        now = datetime.now(UTC)
        running_since_ts = self._read_metric("running_since_ts")
        running_since = (
            datetime.fromtimestamp(running_since_ts, tz=UTC).isoformat()
            if running_since_ts is not None
            else "unknown"
        )
        uptime_seconds = (
            max(0.0, now.timestamp() - running_since_ts)
            if running_since_ts is not None
            else self._read_metric("uptime_seconds") or 0.0
        )

        profiles = self.profile_manager.list_all()
        active_profiles = [profile for profile in profiles if profile.enabled]
        disabled_profiles = [profile for profile in profiles if not profile.enabled]

        scheduler_health = (
            self.scheduler.health() if hasattr(self.scheduler, "health") else {}
        )

        with self.database.get_connection() as connection:
            request_hour_row = connection.execute("""
                SELECT COUNT(*) AS total
                FROM http_request_log
                WHERE source = 'marktplaats' AND created_at >= datetime('now', '-1 hour')
                """).fetchone()
            ad_total_today_row = connection.execute("""
                SELECT COUNT(*) AS total
                FROM advertisement_events
                WHERE event_type = 'discovered_total' AND date(created_at) = date('now')
                """).fetchone()
            ad_new_today_row = connection.execute("""
                SELECT COUNT(*) AS total
                FROM advertisement_events
                WHERE event_type = 'discovered_new' AND date(created_at) = date('now')
                """).fetchone()
            ad_duplicate_today_row = connection.execute("""
                SELECT COUNT(*) AS total
                FROM advertisement_events
                WHERE event_type = 'duplicate_skipped' AND date(created_at) = date('now')
                """).fetchone()
            notification_sent_today_row = connection.execute("""
                SELECT COUNT(*) AS total
                FROM notification_history
                WHERE status = 'sent' AND date(created_at) = date('now')
                """).fetchone()
            telegram_last_success_row = connection.execute("""
                SELECT created_at
                FROM notification_history
                WHERE status = 'sent'
                ORDER BY created_at DESC
                LIMIT 1
                """).fetchone()
            telegram_last_failed_row = connection.execute("""
                SELECT created_at
                FROM notification_history
                WHERE status NOT IN ('sent', 'duplicate', 'below_threshold')
                ORDER BY created_at DESC
                LIMIT 1
                """).fetchone()
            telegram_pending_row = connection.execute(
                "SELECT COUNT(*) AS total FROM notification_history WHERE status = 'pending'"
            ).fetchone()
            ads_total_row = connection.execute(
                "SELECT COUNT(*) AS total FROM advertisements"
            ).fetchone()
            profiles_total_row = connection.execute(
                "SELECT COUNT(*) AS total FROM profiles"
            ).fetchone()
            notifications_total_row = connection.execute(
                "SELECT COUNT(*) AS total FROM notification_history"
            ).fetchone()

        db_size = self._database_size_bytes()
        system = self._system_snapshot()
        metrics_payload = self.metrics_payload()
        error_count = int(self._metrics.get("errors", 0.0))
        health_status = (
            "healthy"
            if system["open_tasks"] <= 50 and error_count < 100
            else "degraded"
        )

        return {
            "uptime_seconds": uptime_seconds,
            "running_since": running_since,
            "current_version": "0.1.0",
            "profiles": {
                "active": len(active_profiles),
                "disabled": len(disabled_profiles),
            },
            "scheduler": {
                "running_workers": scheduler_health.get("running_tasks", 0),
                "workers": scheduler_health.get("workers", []),
            },
            "marktplaats": {
                "last_successful_request": self._read_timestamp_metric(
                    "marktplaats_last_success_ts"
                ),
                "last_failed_request": self._read_timestamp_metric(
                    "marktplaats_last_failed_ts"
                ),
                "average_response_time_ms": self._read_metric(
                    "marktplaats_average_response_ms"
                )
                or 0.0,
                "requests_per_hour": int(
                    request_hour_row["total"] if request_hour_row is not None else 0
                ),
                "retry_count": int(self._read_metric("marktplaats_retry_count") or 0),
                "failed_requests": int(
                    self._read_metric("marktplaats_failed_requests") or 0
                ),
                "average_search_duration_seconds": (
                    self._read_metric("search_average_duration_seconds") or 0.0
                ),
                "new_ads_per_hour": int(
                    self._read_metric("search_new_ads_per_hour") or 0
                ),
                "duplicate_rate": self._read_metric("search_duplicate_rate") or 0.0,
            },
            "advertisements": {
                "total_discovered_today": int(
                    ad_total_today_row["total"] if ad_total_today_row is not None else 0
                ),
                "new_today": int(
                    ad_new_today_row["total"] if ad_new_today_row is not None else 0
                ),
                "duplicates_skipped": int(
                    ad_duplicate_today_row["total"]
                    if ad_duplicate_today_row is not None
                    else 0
                ),
                "notifications_sent": int(
                    notification_sent_today_row["total"]
                    if notification_sent_today_row is not None
                    else 0
                ),
            },
            "telegram": {
                "last_successful_message": (
                    telegram_last_success_row["created_at"]
                    if telegram_last_success_row is not None
                    else None
                ),
                "last_failed_message": (
                    telegram_last_failed_row["created_at"]
                    if telegram_last_failed_row is not None
                    else None
                ),
                "pending_notifications": int(
                    telegram_pending_row["total"]
                    if telegram_pending_row is not None
                    else 0
                ),
            },
            "database": {
                "size_bytes": db_size,
                "total_advertisements": int(
                    ads_total_row["total"] if ads_total_row is not None else 0
                ),
                "total_profiles": int(
                    profiles_total_row["total"] if profiles_total_row is not None else 0
                ),
                "notification_history": int(
                    notifications_total_row["total"]
                    if notifications_total_row is not None
                    else 0
                ),
            },
            "system": {
                "memory_usage_mb": system["memory_usage_mb"],
                "cpu_usage_percent": system["cpu_usage_percent"],
                "open_tasks": system["open_tasks"],
                "error_count": error_count,
                "health_status": health_status,
                "average_notification_delay_seconds": (
                    self._read_metric("average_notification_delay_seconds") or 0.0
                ),
            },
            "metrics": metrics_payload,
        }

    def status_text(self) -> str:
        snapshot = self.status_snapshot()
        worker_lines = []
        for worker in snapshot["scheduler"]["workers"]:
            worker_lines.append(
                "- "
                f"{worker['profile']}: last={worker.get('last_execution_at') or 'n/a'} "
                f"next={worker.get('next_execution_at') or 'n/a'}"
            )
        workers_section = "\n".join(worker_lines) if worker_lines else "- none"

        return (
            "==========================\n"
            "DealBot Status\n"
            "==========================\n\n"
            f"Uptime: {int(snapshot['uptime_seconds'])}s\n"
            f"Running since: {snapshot['running_since']}\n"
            f"Current version: {snapshot['current_version']}\n\n"
            "Profiles:\n"
            f"- Active profiles: {snapshot['profiles']['active']}\n"
            f"- Disabled profiles: {snapshot['profiles']['disabled']}\n\n"
            "Scheduler:\n"
            f"- Running workers: {snapshot['scheduler']['running_workers']}\n"
            f"{workers_section}\n\n"
            "Marktplaats:\n"
            f"- Last successful request: {snapshot['marktplaats']['last_successful_request']}\n"
            f"- Last failed request: {snapshot['marktplaats']['last_failed_request']}\n"
            f"- Average response time: {snapshot['marktplaats']['average_response_time_ms']:.2f}ms\n"
            f"- Requests/hour: {snapshot['marktplaats']['requests_per_hour']}\n"
            f"- Retry count: {snapshot['marktplaats']['retry_count']}\n\n"
            f"- Failed requests: {snapshot['marktplaats']['failed_requests']}\n"
            f"- Average search duration: {snapshot['marktplaats']['average_search_duration_seconds']:.3f}s\n"
            f"- New ads/hour: {snapshot['marktplaats']['new_ads_per_hour']}\n"
            f"- Duplicate rate: {snapshot['marktplaats']['duplicate_rate']:.3f}\n\n"
            "Advertisements:\n"
            f"- Total discovered today: {snapshot['advertisements']['total_discovered_today']}\n"
            f"- New today: {snapshot['advertisements']['new_today']}\n"
            f"- Duplicates skipped: {snapshot['advertisements']['duplicates_skipped']}\n"
            f"- Notifications sent: {snapshot['advertisements']['notifications_sent']}\n\n"
            "Telegram:\n"
            f"- Last successful message: {snapshot['telegram']['last_successful_message']}\n"
            f"- Last failed message: {snapshot['telegram']['last_failed_message']}\n"
            f"- Pending notifications: {snapshot['telegram']['pending_notifications']}\n\n"
            "Database:\n"
            f"- Database size: {snapshot['database']['size_bytes']} bytes\n"
            f"- Total advertisements: {snapshot['database']['total_advertisements']}\n"
            f"- Total profiles: {snapshot['database']['total_profiles']}\n"
            f"- Notification history: {snapshot['database']['notification_history']}\n\n"
            "System:\n"
            f"- Memory usage: {snapshot['system']['memory_usage_mb']:.2f} MB\n"
            f"- CPU usage: {snapshot['system']['cpu_usage_percent']:.2f}%\n"
            f"- Open tasks: {snapshot['system']['open_tasks']}\n"
            f"- Error count: {snapshot['system']['error_count']}\n"
            f"- Health status: {snapshot['system']['health_status']}"
        )

    def logs_tail(self, lines: int = 100) -> str:
        log_file = self.settings.log_file
        if log_file is None:
            fallback = Path("dealbot.log")
            if fallback.exists():
                log_file = fallback
        if log_file is None:
            return "No log file configured."
        path = Path(log_file)
        if not path.exists():
            return f"Log file not found: {path}"
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            content = handle.readlines()
        return "".join(content[-lines:]).rstrip("\n")

    def metrics_payload(self) -> dict[str, Any]:
        self.initialize()
        with self.database.get_connection() as connection:
            rows = connection.execute(
                "SELECT key, value, updated_at FROM runtime_metrics ORDER BY key"
            ).fetchall()
        payload: dict[str, Any] = {}
        for row in rows:
            payload[row["key"]] = {
                "value": row["value"],
                "updated_at": row["updated_at"],
            }
        return payload

    def metrics_json(self) -> str:
        return json.dumps(self.metrics_payload(), indent=2)

    async def _start_runtime(self) -> None:
        self._shutdown_event.clear()
        if self._read_metric("running_since_ts") is None:
            self._set_metric("running_since_ts", datetime.now(UTC).timestamp())
        self.scheduler = Scheduler(
            self.profile_manager,
            job_runner=self._run_profile_job,
            watchdog_interval=self.settings.scheduler_watchdog_interval_seconds,
            graceful_shutdown_timeout=self.settings.graceful_shutdown_timeout_seconds,
        )
        self.logger.info("✓ Scheduler started")
        if not self._profiles_loaded:
            self._profiles_loaded = self.profile_manager.list_active()
        await self.scheduler.start(profiles=self._profiles_loaded)
        self.logger.info("Monitoring...")
        try:
            await self._shutdown_event.wait()
        except KeyboardInterrupt:
            self.logger.info("Shutdown requested")
        finally:
            await self.stop()

    async def _run_profile_job(self, profile: Profile) -> dict[str, Any]:
        self.logger.info("Executing profile %s", profile.name)
        try:
            search = Search(
                query=profile.effective_query(),
                location=(
                    profile.location
                    or (
                        profile.allowed_locations[0]
                        if profile.allowed_locations
                        else None
                    )
                ),
                postal_code=profile.postal_code,
                radius_km=profile.radius_km,
                category=profile.category,
                condition=profile.condition,
                max_results=10,
            )
            search_record = await self.search_manager.add_search(search)
            started = time.monotonic()
            self.logger.info("Search started for profile %s", profile.name)
            ads = await self.engine.search(search)
            sync = await self.search_manager.synchronize_profile_ads(profile.name, ads)
            self.logger.info("Discovered %s ads for %s", len(ads), profile.name)
            self._increment_metric("ads_found", len(ads))
            filtered_ads = self._apply_profile_filters(profile, ads)
            stats = await self.market_analyzer.analyze_query(
                profile.effective_query(), filtered_ads
            )
            _, fair_values = self.market_intelligence.analyze_profile(
                profile, filtered_ads
            )
            notified = 0
            threshold = profile.effective_minimum_score()
            for ad in filtered_ads:
                fair_value = fair_values.get(ad.url)
                fair_value_payload: dict[str, object] = {}
                percentage_below_market = "N/A"
                if fair_value is not None:
                    fair_value_payload = {
                        "value": fair_value.fair_market_value,
                        "confidence": fair_value.confidence,
                        "percentage_under_market_value": fair_value.percentage_under_market_value,
                    }
                    if fair_value.percentage_under_market_value is not None:
                        percentage_below_market = f"{max(0, int(round(fair_value.percentage_under_market_value)))}%"
                context = {
                    "similar_prices": (
                        [fair_value.fair_market_value]
                        if fair_value is not None
                        and fair_value.fair_market_value is not None
                        else (
                            [stats.average_price]
                            if stats.average_price is not None
                            else []
                        )
                    ),
                    "fair_market_value": fair_value_payload,
                    "age_days": 1,
                    "image_count": 0,
                    "seller_reputation": 4.7,
                    "location": (
                        profile.location
                        or (
                            profile.allowed_locations[0]
                            if profile.allowed_locations
                            else None
                        )
                    ),
                    "percentage_below_market": (
                        percentage_below_market
                        if fair_value is not None
                        else (
                            f"{max(0, int(round((stats.average_price - (ad.price or 0)) / max(stats.average_price, 1) * 100)))}%"
                            if stats.average_price is not None and ad.price is not None
                            else "N/A"
                        )
                    ),
                }
                score = self.deal_scorer.score_ad(ad, context)
                self.deal_scorer.persist_score(score)
                self.logger.info(
                    "Scored ad '%s': score=%s, threshold=%s",
                    ad.title,
                    score.score,
                    threshold,
                )
                market_context = {
                    "location": (
                        profile.location
                        or (
                            profile.allowed_locations[0]
                            if profile.allowed_locations
                            else None
                        )
                    ),
                    "percentage_below_market": context["percentage_below_market"],
                    "first_image": "",
                }
                self.logger.info("Calling notifier.notify() for ad '%s'", ad.title)
                result = await self.notifier.notify(
                    ad, profile, score, market_context=market_context
                )
                self.logger.info("Notifier returned: %s for ad '%s'", result, ad.title)
                if result:
                    notified += 1
                    self._increment_metric("ads_notified", 1)
                    if search_record.id is not None:
                        await self.search_manager.mark_last_seen_ad(
                            search_record.id, ad.url
                        )
            duration = time.monotonic() - started
            self.logger.info(
                "Search finished profile=%s found=%s new=%s duplicates=%s filtered=%s notifications=%s duration=%.3fs",
                profile.name,
                sync.total_ads,
                len(sync.new_ads),
                sync.duplicates,
                max(0, len(ads) - len(filtered_ads)),
                notified,
                duration,
            )
            return {
                "profile": profile.name,
                "ads": len(ads),
                "new_ads": len(sync.new_ads),
                "duplicates": sync.duplicates,
                "filtered": max(0, len(ads) - len(filtered_ads)),
                "notified": notified,
                "duration_seconds": round(duration, 3),
            }
        except Exception as exc:
            self._increment_metric("errors", 1)
            self.logger.exception("Profile %s failed", profile.name)
            return {
                "profile": profile.name,
                "ads": 0,
                "notified": 0,
                "status": "error",
                "error": str(exc),
            }

    async def stop(self) -> None:
        self._shutdown_event.set()
        if hasattr(self.scheduler, "stop"):
            try:
                await asyncio.wait_for(
                    self.scheduler.stop(),
                    timeout=self.settings.graceful_shutdown_timeout_seconds,
                )
            except asyncio.TimeoutError:
                self.logger.warning("Scheduler stop timed out")
        if hasattr(self.engine, "close"):
            try:
                await asyncio.wait_for(
                    self.engine.close(),
                    timeout=self.settings.graceful_shutdown_timeout_seconds,
                )
            except asyncio.TimeoutError:
                self.logger.warning("Engine close timed out")
        if hasattr(self.notifier, "close"):
            try:
                await asyncio.wait_for(
                    self.notifier.close(),
                    timeout=self.settings.graceful_shutdown_timeout_seconds,
                )
            except asyncio.TimeoutError:
                self.logger.warning("Notifier close timed out")
        self._persist_uptime()
        self.database.close()
        logging.shutdown()

    def health_check(self) -> dict[str, Any]:
        database_ok = True
        try:
            with self.database.get_connection() as connection:
                connection.execute("SELECT 1").fetchone()
        except Exception:
            database_ok = False

        workers_running = len(getattr(self.scheduler, "_tasks", {}))
        uptime_seconds = time.monotonic() - self._started_monotonic
        scheduler_health = (
            self.scheduler.health() if hasattr(self.scheduler, "health") else {}
        )
        return {
            "database_ok": database_ok,
            "workers_running": workers_running,
            "uptime_seconds": round(uptime_seconds, 2),
            "metrics": {k: int(v) for k, v in self._metrics.items()},
            "scheduler": scheduler_health,
        }

    def _load_metrics(self) -> None:
        with self.database.get_connection() as connection:
            rows = connection.execute(
                "SELECT key, value FROM runtime_metrics"
            ).fetchall()
        for row in rows:
            key = row["key"]
            value = float(row["value"])
            if key in self._metrics:
                self._metrics[key] = value

    def _read_metric(self, key: str) -> float | None:
        with self.database.get_connection() as connection:
            row = connection.execute(
                "SELECT value FROM runtime_metrics WHERE key = ?",
                (key,),
            ).fetchone()
        return float(row["value"]) if row is not None else None

    def _set_metric(self, key: str, value: float) -> None:
        with self.database.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO runtime_metrics (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value=excluded.value,
                    updated_at=excluded.updated_at
                """,
                (
                    key,
                    value,
                    datetime.now(UTC).replace(microsecond=0).isoformat(),
                ),
            )
            connection.commit()

    def _read_timestamp_metric(self, key: str) -> str | None:
        value = self._read_metric(key)
        if value is None:
            return None
        return datetime.fromtimestamp(value, tz=UTC).isoformat()

    def _persist_metric(self, key: str) -> None:
        with self.database.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO runtime_metrics (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value=excluded.value,
                    updated_at=excluded.updated_at
                """,
                (
                    key,
                    self._metrics[key],
                    datetime.now(UTC).replace(microsecond=0).isoformat(),
                ),
            )
            connection.commit()

    def _increment_metric(self, key: str, amount: int) -> None:
        self._metrics[key] = self._metrics.get(key, 0.0) + float(amount)
        self._persist_metric(key)

    def _persist_uptime(self) -> None:
        uptime_seconds = time.monotonic() - self._started_monotonic
        with self.database.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO runtime_metrics (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value=excluded.value,
                    updated_at=excluded.updated_at
                """,
                (
                    "uptime_seconds",
                    uptime_seconds,
                    datetime.now(UTC).replace(microsecond=0).isoformat(),
                ),
            )
            connection.commit()

    def _database_size_bytes(self) -> int:
        if not os.path.exists(self.database.db_path):
            return 0
        return int(os.path.getsize(self.database.db_path))

    def _system_snapshot(self) -> dict[str, float | int]:
        usage = resource.getrusage(resource.RUSAGE_SELF)
        uptime_seconds = max(1.0, time.monotonic() - self._started_monotonic)
        cpu_time = usage.ru_utime + usage.ru_stime
        cpu_percent = max(0.0, min(100.0, (cpu_time / uptime_seconds) * 100.0))
        memory_mb = usage.ru_maxrss / 1024.0
        open_tasks = 0
        try:
            open_tasks = len(asyncio.all_tasks())
        except RuntimeError:
            open_tasks = 0
        return {
            "memory_usage_mb": float(memory_mb),
            "cpu_usage_percent": float(cpu_percent),
            "open_tasks": int(open_tasks),
        }

    def _log_startup_banner(self) -> None:
        print("===================================")
        print("DealBot v0.1.0")
        print("===================================")
        self.logger.info("✓ Configuration loaded")
        self.logger.info("✓ Database ready")
        self.logger.info("✓ Profiles loaded (%s)", len(self._profiles_loaded))
        self.logger.info("✓ Scheduler started")
        self.logger.info("✓ Marktplaats engine ready")
        self.logger.info("✓ Notification platform ready")

    def _apply_profile_filters(self, profile: Profile, ads: list[Any]) -> list[Any]:
        include_keywords = [keyword.lower() for keyword in profile.include_keywords]
        exclude_keywords = [keyword.lower() for keyword in profile.exclude_keywords]
        exact_phrases = [phrase.lower() for phrase in profile.exact_phrases]
        seller_counts: dict[str, int] = {}
        for ad in ads:
            seller = (getattr(ad, "seller", None) or "").strip().lower()
            if seller:
                seller_counts[seller] = seller_counts.get(seller, 0) + 1

        filtered: list[Any] = []
        for ad in ads:
            title = (getattr(ad, "title", "") or "").lower()
            description = (getattr(ad, "description", "") or "").lower()
            combined = f"{title} {description}".strip()

            if include_keywords and not any(
                keyword in combined for keyword in include_keywords
            ):
                continue
            if exclude_keywords and any(
                keyword in combined for keyword in exclude_keywords
            ):
                continue
            if exact_phrases and not all(
                phrase in combined for phrase in exact_phrases
            ):
                continue

            if profile.category and profile.category.lower() not in combined:
                continue
            if profile.condition and profile.condition.lower() not in combined:
                continue

            price = getattr(ad, "price", None)
            if profile.ignore_without_price and price is None:
                continue
            if (
                price is not None
                and profile.price_min is not None
                and price < profile.price_min
            ):
                continue
            if (
                price is not None
                and profile.price_max is not None
                and price > profile.price_max
            ):
                continue

            if profile.ignore_without_images and not getattr(ad, "image", None):
                continue

            if profile.ignore_older_than_hours is not None:
                posting_date = getattr(ad, "posting_date", None)
                if posting_date:
                    try:
                        posted = datetime.fromisoformat(str(posting_date))
                        if posted.tzinfo is None:
                            posted = posted.replace(tzinfo=UTC)
                        max_age_seconds = profile.ignore_older_than_hours * 3600
                        age_seconds = (
                            datetime.now(UTC) - posted.astimezone(UTC)
                        ).total_seconds()
                        if age_seconds > max_age_seconds:
                            continue
                    except ValueError:
                        pass

            if profile.ignore_sellers_with_less_than_ads is not None:
                seller = (getattr(ad, "seller", None) or "").strip().lower()
                if (
                    seller_counts.get(seller, 0)
                    < profile.ignore_sellers_with_less_than_ads
                ):
                    continue

            filtered.append(ad)

        return filtered


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="dealbot")
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("start")
    subparsers.add_parser("test")
    subparsers.add_parser("doctor")
    subparsers.add_parser("status")
    subparsers.add_parser("logs")
    subparsers.add_parser("metrics")

    profile_parser = subparsers.add_parser("profile")
    profile_subparsers = profile_parser.add_subparsers(dest="profile_command")

    for action in ["create", "edit"]:
        action_parser = profile_subparsers.add_parser(action)
        action_parser.add_argument("name")
        action_parser.add_argument("--enabled", dest="enabled", action="store_true")
        action_parser.add_argument("--disabled", dest="enabled", action="store_false")
        action_parser.set_defaults(enabled=None)
        action_parser.add_argument("--poll-interval", type=int)
        action_parser.add_argument("--include-keyword", action="append", default=[])
        action_parser.add_argument("--exclude-keyword", action="append", default=[])
        action_parser.add_argument("--exact-phrase", action="append", default=[])
        action_parser.add_argument("--category")
        action_parser.add_argument("--condition")
        action_parser.add_argument("--price-min", type=float)
        action_parser.add_argument("--price-max", type=float)
        action_parser.add_argument("--postal-code")
        action_parser.add_argument("--radius-km", type=int)
        action_parser.add_argument("--telegram-enabled", action="store_true")
        action_parser.add_argument(
            "--telegram-disabled", action="store_false", dest="telegram_enabled"
        )
        action_parser.set_defaults(telegram_enabled=None)
        action_parser.add_argument("--minimum-score", type=int)
        action_parser.add_argument("--cooldown-minutes", type=int)
        action_parser.add_argument("--ignore-older-hours", type=int)
        action_parser.add_argument("--ignore-sellers-less-than", type=int)
        action_parser.add_argument("--ignore-without-images", action="store_true")
        action_parser.add_argument("--ignore-without-price", action="store_true")

    delete_parser = profile_subparsers.add_parser("delete")
    delete_parser.add_argument("name")

    enable_parser = profile_subparsers.add_parser("enable")
    enable_parser.add_argument("name")

    disable_parser = profile_subparsers.add_parser("disable")
    disable_parser.add_argument("name")

    profile_subparsers.add_parser("list")

    test_profile_parser = profile_subparsers.add_parser("test")
    test_profile_parser.add_argument("name")

    args = parser.parse_args(argv)
    if args.command is None:
        args.command = "start"

    app = DealBotApp()
    if args.command == "test":
        asyncio.run(app.test_once())
    elif args.command == "doctor":
        asyncio.run(app.doctor())
    elif args.command == "status":
        print(app.status_text())
    elif args.command == "logs":
        print(app.logs_tail(lines=100))
    elif args.command == "metrics":
        print(app.metrics_json())
    elif args.command == "profile":
        app.initialize()
        if args.profile_command == "create":
            include_keywords = [
                item.strip() for item in args.include_keyword if item.strip()
            ]
            exact_phrases = [item.strip() for item in args.exact_phrase if item.strip()]
            profile = Profile(
                name=args.name,
                enabled=True if args.enabled is None else args.enabled,
                polling_interval=args.poll_interval or 300,
                include_keywords=include_keywords,
                exclude_keywords=[
                    item.strip() for item in args.exclude_keyword if item.strip()
                ],
                exact_phrases=exact_phrases,
                category=args.category,
                condition=args.condition,
                price_min=args.price_min,
                price_max=args.price_max,
                postal_code=args.postal_code,
                radius_km=args.radius_km,
                telegram_enabled=(
                    True if args.telegram_enabled is None else args.telegram_enabled
                ),
                minimum_score=(
                    args.minimum_score if args.minimum_score is not None else 70
                ),
                notification_cooldown_minutes=args.cooldown_minutes or 0,
                ignore_older_than_hours=args.ignore_older_hours,
                ignore_sellers_with_less_than_ads=args.ignore_sellers_less_than,
                ignore_without_images=args.ignore_without_images,
                ignore_without_price=args.ignore_without_price,
                search_keywords=include_keywords,
                search_query=" ".join(
                    include_keywords + [f'"{phrase}"' for phrase in exact_phrases]
                ),
            )
            created = app.profile_manager.create(profile)
            print(f"Created profile: {created.name}")
        elif args.profile_command == "edit":
            changes: dict[str, Any] = {}
            if args.enabled is not None:
                changes["enabled"] = args.enabled
            if args.poll_interval is not None:
                changes["polling_interval"] = args.poll_interval
            if args.include_keyword:
                include_keywords = [
                    item.strip() for item in args.include_keyword if item.strip()
                ]
                changes["include_keywords"] = include_keywords
                changes["search_keywords"] = include_keywords
            if args.exclude_keyword:
                changes["exclude_keywords"] = [
                    item.strip() for item in args.exclude_keyword if item.strip()
                ]
            if args.exact_phrase:
                changes["exact_phrases"] = [
                    item.strip() for item in args.exact_phrase if item.strip()
                ]
            if args.category is not None:
                changes["category"] = args.category
            if args.condition is not None:
                changes["condition"] = args.condition
            if args.price_min is not None:
                changes["price_min"] = args.price_min
            if args.price_max is not None:
                changes["price_max"] = args.price_max
            if args.postal_code is not None:
                changes["postal_code"] = args.postal_code
            if args.radius_km is not None:
                changes["radius_km"] = args.radius_km
            if args.telegram_enabled is not None:
                changes["telegram_enabled"] = args.telegram_enabled
            if args.minimum_score is not None:
                changes["minimum_score"] = args.minimum_score
            if args.cooldown_minutes is not None:
                changes["notification_cooldown_minutes"] = args.cooldown_minutes
            if args.ignore_older_hours is not None:
                changes["ignore_older_than_hours"] = args.ignore_older_hours
            if args.ignore_sellers_less_than is not None:
                changes["ignore_sellers_with_less_than_ads"] = (
                    args.ignore_sellers_less_than
                )
            if args.ignore_without_images:
                changes["ignore_without_images"] = True
            if args.ignore_without_price:
                changes["ignore_without_price"] = True
            updated = app.profile_manager.update(args.name, **changes)
            print(f"Updated profile: {updated.name}")
        elif args.profile_command == "delete":
            app.profile_manager.delete(args.name)
            print(f"Deleted profile: {args.name}")
        elif args.profile_command == "enable":
            app.profile_manager.enable(args.name)
            print(f"Enabled profile: {args.name}")
        elif args.profile_command == "disable":
            app.profile_manager.disable(args.name)
            print(f"Disabled profile: {args.name}")
        elif args.profile_command == "list":
            profiles = app.profile_manager.list_all()
            if not profiles:
                print("No profiles configured.")
            for profile in profiles:
                status = "enabled" if profile.enabled else "disabled"
                print(
                    f"- {profile.name} ({status}) query='{profile.effective_query()}' min_score={profile.effective_minimum_score()}"
                )
        elif args.profile_command == "test":
            result = asyncio.run(app.profile_test(args.name))
            print(f"Search duration: {result['search_duration_seconds']}s")
            print(f"Advertisements found: {result['ads_found']}")
            print(f"New advertisements: {result['new_ads']}")
            print(f"Duplicates: {result['duplicates']}")
            print(f"Filtered: {result['filtered']}")
            print(f"Notifications: {result['ads_would_notify']}")
        else:
            profile_parser.print_help()
    else:
        app.run()
