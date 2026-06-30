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
                query=profile.search_query,
                location=(
                    profile.location
                    or (
                        profile.allowed_locations[0]
                        if profile.allowed_locations
                        else None
                    )
                ),
                max_results=10,
            )
            search_record = await self.search_manager.add_search(search)
            ads = await self.engine.search(search)
            self.logger.info("Discovered %s ads for %s", len(ads), profile.name)
            self._increment_metric("ads_found", len(ads))
            if search_record.id is not None:
                await self.search_manager.record_discovered_ads(search_record.id, ads)
            stats = await self.market_analyzer.analyze_query(profile.search_query, ads)
            _, fair_values = self.market_intelligence.analyze_profile(profile, ads)
            notified = 0
            for ad in ads:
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
                    profile.minimum_deal_score,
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
            return {"profile": profile.name, "ads": len(ads), "notified": notified}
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


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="dealbot")
    parser.add_argument(
        "command",
        nargs="?",
        default="start",
        choices=["start", "test", "doctor", "status", "logs", "metrics"],
    )
    args = parser.parse_args(argv)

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
    else:
        app.run()
