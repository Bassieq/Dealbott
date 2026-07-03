from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import resource
import time
from collections import defaultdict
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
from .storage.repositories import (
    AdvertisementRepository,
    MetricsRepository,
    NotificationRepository,
)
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

    def _discover_and_select_profiles(self) -> list[Profile]:
        all_profile_files = self.profile_manager.discover_profile_files()
        raw_loaded_profiles = self.profile_manager.list_all()

        def blocked_reason(profile: Profile) -> str | None:
            profile_name = profile.name.strip().lower()
            queries = [value.strip().lower() for value in profile.effective_queries()]
            if profile_name in {"demo", "mvp"}:
                return "blocked reserved profile name"
            if any("iphone" in query for query in queries):
                return "blocked iphone query"
            return None

        filtered_file_names = {
            profile.source
            for profile in raw_loaded_profiles
            if blocked_reason(profile) is None and profile.source
        }
        profile_files = [
            file_path
            for file_path in all_profile_files
            if str(file_path) in filtered_file_names
        ]
        loaded_profiles = [
            profile for profile in raw_loaded_profiles if blocked_reason(profile) is None
        ]
        enabled_profiles = sorted(
            [profile for profile in loaded_profiles if profile.enabled],
            key=lambda item: (-int(item.priority), item.name.lower()),
        )

        selected_profiles: list[Profile] = []
        for profile in enabled_profiles:
            selected_profiles.append(profile)

        legacy_profiles = self.profile_manager.list_legacy_database_profiles()

        self.logger.info("========== PROFILE DISCOVERY ==========")
        self.logger.info("Found JSON profiles:")
        if profile_files:
            for file_path in profile_files:
                self.logger.info("- %s", file_path.name)
        else:
            self.logger.info("- (none)")

        self.logger.info("Loaded profiles:")
        if loaded_profiles:
            for profile in loaded_profiles:
                self.logger.info(
                    "- %s | source=%s | enabled=%s | priority=%s | queries=%s",
                    profile.name,
                    profile.source,
                    profile.enabled,
                    profile.priority,
                    len(profile.effective_queries()),
                )
        else:
            self.logger.info("- (none)")

        self.logger.info("Enabled profiles:")
        if enabled_profiles:
            for profile in enabled_profiles:
                self.logger.info("- %s", profile.name)
        else:
            self.logger.info("- (none)")

        self.logger.info("Profiles selected for execution:")
        if selected_profiles:
            for profile in selected_profiles:
                self.logger.info("- %s", profile.name)
        else:
            self.logger.info("- (none)")

        self.logger.info("Legacy DB profiles (diagnostic only):")
        self.logger.info("- count=%s", len(legacy_profiles))
        self.logger.info("=======================================")
        return selected_profiles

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
        self._profiles_loaded = self._discover_and_select_profiles()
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
        profiles = self._profiles_loaded or self._discover_and_select_profiles()
        if not profiles:
            return {"status": "ok", "profiles": 0}
        return await self._run_profile_job(profiles[0])

    async def profile_test(self, profile_name: str) -> dict[str, int | str | float]:
        self.initialize()
        profile = self.profile_manager.get(profile_name)
        if profile is None:
            raise LookupError(f"Profile '{profile_name}' not found")
        result = await self._run_profile_job(
            profile,
            max_results=10,
            test_mode=True,
        )
        ads_after_filters = int(result["ads"]) - int(result["filtered"])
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
                    int(result["ads"]),
                    ads_after_filters,
                    int(result["notified"]),
                    datetime.now(UTC).replace(microsecond=0).isoformat(),
                ),
            )
            connection.commit()

        return {
            "profile": profile.name,
            "search_duration_seconds": float(result["duration_seconds"]),
            "queries_executed": int(result["queries"]),
            "ads_found": int(result["ads"]),
            "new_ads": int(result["new_ads"]),
            "duplicates": int(result["duplicates"]),
            "ads_after_filters": ads_after_filters,
            "filtered": int(result["filtered"]),
            "ads_would_notify": int(result["notified"]),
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

    def reset_ads(self) -> dict[str, int]:
        self.initialize()
        advertisement_repository = AdvertisementRepository(self.database)
        return {
            "profile_advertisements_deleted": advertisement_repository.clear_profile_advertisements(),
            "advertisements_deleted": advertisement_repository.delete_all(),
            "search_last_seen_reset": advertisement_repository.reset_search_last_seen(),
        }

    def reset_notifications(self) -> dict[str, int]:
        self.initialize()
        notification_repository = NotificationRepository(self.database)
        advertisement_repository = AdvertisementRepository(self.database)
        return {
            "notification_history_deleted": notification_repository.clear_history(),
            "notified_ads_deleted": notification_repository.clear_notified_ads(),
            "advertisement_cooldown_reset": advertisement_repository.reset_last_notified_at(),
        }

    def reset_metrics(self) -> dict[str, int]:
        self.initialize()
        metrics_repository = MetricsRepository(self.database)
        self._metrics = {
            "ads_found": 0.0,
            "ads_notified": 0.0,
            "errors": 0.0,
        }
        return {
            "runtime_metrics_deleted": metrics_repository.clear_runtime_metrics(),
            "advertisement_events_deleted": metrics_repository.clear_advertisement_events(),
            "http_request_log_deleted": metrics_repository.clear_http_request_log(),
            "profile_test_runs_deleted": metrics_repository.clear_profile_test_runs(),
        }

    def reset_all(self) -> dict[str, dict[str, int]]:
        return {
            "ads": self.reset_ads(),
            "notifications": self.reset_notifications(),
            "metrics": self.reset_metrics(),
        }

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
            self._profiles_loaded = self._discover_and_select_profiles()
        await self.scheduler.start(profiles=self._profiles_loaded)
        self.logger.info("Monitoring...")
        try:
            await self._shutdown_event.wait()
        except KeyboardInterrupt:
            self.logger.info("Shutdown requested")
        finally:
            await self.stop()

    async def _run_profile_job(
        self,
        profile: Profile,
        *,
        max_results: int = 50,
        test_mode: bool = False,
    ) -> dict[str, Any]:
        queries = profile.effective_queries()
        self.logger.info("========== PROFILE RUN ==========")
        self.logger.info("Profile: %s", profile.name)
        self.logger.info("Source: %s", profile.source)
        self.logger.info("Queries: %s", len(queries))
        if queries:
            self.logger.info("Query list: %s", queries)
        self.logger.info("Include keywords: %s", profile.include_keywords)
        self.logger.info("Exclude keywords: %s", profile.exclude_keywords)
        self.logger.info("=======================================")
        self.logger.info(
            "Running profile: name=%s source=%s enabled=%s queries=%s category=%s",
            profile.name,
            profile.source,
            profile.enabled,
            len(queries),
            profile.category,
        )
        try:
            started = time.monotonic()
            pipeline = await self._execute_profile_queries(profile, max_results=max_results)
            ads: list[Any] = pipeline["merged_ads"]
            query_stats: list[dict[str, Any]] = pipeline["query_stats"]
            group_stats: dict[str, dict[str, int]] = pipeline["group_stats"]
            found_by_identity: dict[str, list[str]] = pipeline["found_by_identity"]
            total_duplicates_removed = int(pipeline["duplicates_removed"])
            if test_mode:
                self.logger.info(
                    "Test mode active: max_results=%s duplicate/cooldown/score/history checks are bypassed",
                    max_results,
                )
            self.logger.info(
                "FLOW profile=%s stage=SEARCH result=ok ads=%s duplicates_removed=%s",
                profile.name,
                len(ads),
                total_duplicates_removed,
            )

            sync = await self.search_manager.synchronize_profile_ads(profile.name, ads)
            self.logger.info(
                "Pipeline stage=classification profile=%s total=%s new=%s duplicates=%s edited=%s removed=%s",
                profile.name,
                sync.total_ads,
                len(sync.new_ads),
                sync.duplicates,
                sync.edited,
                sync.removed,
            )
            self.logger.info(
                "FLOW profile=%s stage=NEW_AD result=ok new_ads=%s",
                profile.name,
                len(sync.new_ads),
            )
            self._increment_metric("ads_found", len(ads))
            filtered_ads, filter_stats = self._apply_profile_filters(
                profile,
                ads,
                found_by_identity=found_by_identity,
                return_stats=True,
                log_decisions=True,
            )
            self.logger.info(
                "FLOW profile=%s stage=FILTER result=ok ads_after_filter=%s",
                profile.name,
                len(filtered_ads),
            )
            filtered_identities = {self._ad_identity(ad) for ad in filtered_ads}
            stats = await self.market_analyzer.analyze_query(
                profile.name, filtered_ads
            )
            _, fair_values = self.market_intelligence.analyze_profile(
                profile, filtered_ads
            )
            notified = 0
            notified_identities: set[str] = set()
            notification_stats: dict[str, int] = defaultdict(int)
            telegram_attempted = 0
            threshold = profile.effective_minimum_score()
            for ad in filtered_ads:
                identity = self._ad_identity(ad)
                source_queries = found_by_identity.get(identity, [])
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
                self._log_pipeline_step(
                    ad=ad,
                    step="Intelligence",
                    passed=True,
                    reason="Deal score calculated",
                )
                self.logger.info(
                    "Pipeline stage=scoring ad='%s' score=%s threshold=%s found_by=%s",
                    ad.title,
                    score.score,
                    threshold,
                    source_queries,
                )
                self.logger.info(
                    "FLOW profile=%s stage=READY_TO_SEND ad='%s' score=%s threshold=%s telegram_enabled=%s",
                    profile.name,
                    ad.title,
                    score.score,
                    threshold,
                    profile.telegram_enabled,
                )
                self.logger.info(
                    "NOTIFY FLOW ad='%s' AD PASSED FILTERS",
                    ad.title,
                )
                self._log_pipeline_step(
                    ad=ad,
                    step="Ready for notification",
                    passed=True,
                    reason="Passed all filters",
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
                    "found_by_queries": source_queries,
                }
                self.logger.info("Calling notifier.notify() for ad '%s'", ad.title)
                telegram_attempted += 1
                result = await self.notifier.notify(
                    ad,
                    profile,
                    score,
                    market_context=market_context,
                    ignore_score=test_mode,
                    ignore_duplicate_check=test_mode,
                    ignore_cooldown=test_mode,
                    ignore_notification_history=test_mode,
                )
                reason = (
                    self.notifier.last_notification_reason
                    if hasattr(self.notifier, "last_notification_reason")
                    else ("sent" if result else "transport error")
                )
                ad_status = "SENT" if result else "SKIPPED"
                notification_stats[reason] += 1
                self.logger.info(
                    "FLOW profile=%s stage=%s ad='%s' reason='%s'",
                    profile.name,
                    "SUCCESS" if result else "FAILED",
                    ad.title,
                    reason,
                )
                self.logger.info(
                    "Ad: %s | Status: %s | Reason: %s",
                    ad.title,
                    ad_status,
                    reason,
                )
                self._log_pipeline_step(
                    ad=ad,
                    step="Finished",
                    passed=result,
                    reason=(
                        "Advertisement notification sent"
                        if result
                        else self._central_decision_reason(reason)
                    ),
                )
                if result:
                    notified += 1
                    notified_identities.add(identity)
                    self._increment_metric("ads_notified", 1)

            for query_stat in query_stats:
                query_ad_ids: set[str] = query_stat.pop("_ad_identities", set())
                query_stat["ads_after_filters"] = len(
                    query_ad_ids.intersection(filtered_identities)
                )
                query_stat["final_notifications"] = len(
                    query_ad_ids.intersection(notified_identities)
                )

            await self.search_manager.record_profile_query_stats(
                profile_name=profile.name,
                query_stats=query_stats,
            )

            duration = time.monotonic() - started
            self._log_profile_report(
                profile=profile,
                queries=queries,
                query_stats=query_stats,
                group_stats=group_stats,
                total_downloaded=sum(int(item.get("ads_found", 0) or 0) for item in query_stats),
                unique_ads=len(ads),
                duplicates_removed=total_duplicates_removed,
                filter_stats=filter_stats,
                passed_filters=len(filtered_ads),
                telegram_attempted=telegram_attempted,
                telegram_sent=notified,
                notification_stats=notification_stats,
                duration=duration,
            )
            self.logger.info(
                "Profile summary: name=%s queries=%s found=%s parsed=%s after_filters=%s duplicates_removed=%s unique_ads=%s new_ads=%s telegram_sent=%s duration=%.3fs rejected=%s",
                profile.name,
                len(queries),
                int(sum(item.get("ads_found", 0) for item in query_stats)),
                int(sum(item.get("ads_after_parser", 0) for item in query_stats)),
                len(filtered_ads),
                total_duplicates_removed,
                len(ads),
                len(sync.new_ads),
                notified,
                duration,
                filter_stats.get("rejected_by_reason", {}),
            )
            self.logger.info("Query results:")
            for query_stat in query_stats:
                self.logger.info("%s -> %s", query_stat["query"], query_stat["ads_found"])

            best_query = max(query_stats, key=lambda item: item["ads_found"], default=None)
            if best_query is not None:
                self.logger.info(
                    "Profile query stats: profile=%s best_query='%s' ads_found=%s",
                    profile.name,
                    best_query["query"],
                    best_query["ads_found"],
                )

            return {
                "profile": profile.name,
                "queries": len(queries),
                "ads": len(ads),
                "new_ads": len(sync.new_ads),
                "duplicates": total_duplicates_removed,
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

    def _log_profile_report(
        self,
        *,
        profile: Profile,
        queries: list[str],
        query_stats: list[dict[str, Any]],
        group_stats: dict[str, dict[str, int]],
        total_downloaded: int,
        unique_ads: int,
        duplicates_removed: int,
        filter_stats: dict[str, Any],
        passed_filters: int,
        telegram_attempted: int,
        telegram_sent: int,
        notification_stats: dict[str, int],
        duration: float,
    ) -> None:
        rejected_by_reason = dict(filter_stats.get("rejected_by_reason", {}))
        rejected_required = sum(
            int(rejected_by_reason.get(key, 0))
            for key in (
                "include filter",
                "exact phrase",
                "required keywords",
                "required parts",
                "required models",
                "required brands",
            )
        )
        rejected_optional = int(rejected_by_reason.get("optional keywords", 0))
        rejected_excluded = int(rejected_by_reason.get("excluded keywords", 0))
        rejected_category = int(rejected_by_reason.get("category", 0))
        rejected_price = int(rejected_by_reason.get("price", 0))
        rejected_score = int(notification_stats.get("below score threshold", 0))
        rejected_already_notified = int(notification_stats.get("duplicate", 0))
        telegram_disabled = int(notification_stats.get("telegram disabled", 0))
        missing_configuration = int(notification_stats.get("missing configuration", 0))
        cooldown = int(notification_stats.get("cooldown active", 0))
        transport_errors = int(notification_stats.get("transport error", 0))
        telegram_failed = max(0, telegram_attempted - telegram_sent)

        self.logger.info("====================================")
        self.logger.info("PROFILE")
        self.logger.info("%s", profile.name)
        self.logger.info("Queries: %s", len(queries))
        if group_stats:
            self.logger.info("GROUP RESULTS")
            for group_name, stats in sorted(group_stats.items()):
                self.logger.info("%s", group_name.upper())
                self.logger.info("Queries: %s", int(stats.get("queries", 0)))
                self.logger.info("Ads found: %s", int(stats.get("ads_found", 0)))
                self.logger.info(
                    "Unique ads: %s", int(stats.get("unique_ads", 0))
                )
                self.logger.info(
                    "Duplicates removed: %s",
                    int(stats.get("duplicates_removed", 0)),
                )
        self.logger.info("Results:")
        for query_stat in query_stats:
            self.logger.info("%s -> %s", query_stat["query"], query_stat["ads_found"])
        self.logger.info("Ads downloaded: %s", total_downloaded)
        self.logger.info("Unique ads: %s", unique_ads)
        self.logger.info("Duplicates removed: %s", duplicates_removed)
        self.logger.info("Rejected by required keywords: %s", rejected_required)
        self.logger.info("Rejected by optional keywords: %s", rejected_optional)
        self.logger.info("Rejected by excluded keywords: %s", rejected_excluded)
        self.logger.info("Rejected by category: %s", rejected_category)
        self.logger.info("Rejected by price: %s", rejected_price)
        self.logger.info("Rejected by score: %s", rejected_score)
        self.logger.info("Rejected because already notified: %s", rejected_already_notified)
        self.logger.info("Rejected by telegram disabled: %s", telegram_disabled)
        self.logger.info("Rejected by missing configuration: %s", missing_configuration)
        self.logger.info("Rejected by cooldown: %s", cooldown)
        self.logger.info("Transport errors: %s", transport_errors)
        self.logger.info("Passed filters: %s", passed_filters)
        self.logger.info("Telegram attempted: %s", telegram_attempted)
        self.logger.info("Telegram success: %s", telegram_sent)
        self.logger.info("Telegram failed: %s", telegram_failed)
        self.logger.info("Telegram sent: %s", telegram_sent)
        self.logger.info("Duration seconds: %.3f", duration)
        self.logger.info("Profile:")
        self.logger.info("%s", profile.name)
        self.logger.info("Downloaded:")
        self.logger.info("%s", total_downloaded)
        self.logger.info("Duplicates:")
        self.logger.info("%s", duplicates_removed)
        self.logger.info("Required rejected:")
        self.logger.info("%s", rejected_required)
        self.logger.info("Excluded rejected:")
        self.logger.info("%s", rejected_excluded)
        self.logger.info("Price rejected:")
        self.logger.info("%s", rejected_price)
        self.logger.info("Passed filters:")
        self.logger.info("%s", passed_filters)
        self.logger.info("Telegram attempted:")
        self.logger.info("%s", telegram_attempted)
        self.logger.info("Telegram success:")
        self.logger.info("%s", telegram_sent)
        self.logger.info("Telegram failed:")
        self.logger.info("%s", telegram_failed)
        self.logger.info("====================================")

    def _central_decision_reason(self, raw_reason: str | None) -> str:
        normalized = (raw_reason or "").strip().lower()
        mapping = {
            "duplicate": "Duplicate",
            "already notified": "Already notified",
            "cooldown": "Cooldown",
            "cooldown active": "Cooldown",
            "required keywords": "Required keyword",
            "optional keywords": "Optional keyword",
            "excluded keywords": "Excluded keyword",
            "price": "Price",
            "telegram disabled": "Telegram disabled",
            "failed while building telegram message": "Message build failed",
            "transport error": "Telegram API failed",
            "database failed": "Database failed",
        }
        return mapping.get(normalized, "Unknown")

    def _pipeline_step_from_filter_label(self, label: str) -> str:
        normalized = label.strip().lower()
        if "excluded" in normalized:
            return "Excluded keywords"
        if "optional" in normalized:
            return "Optional keywords"
        if "required" in normalized or "exact phrases" in normalized:
            return "Required keywords"
        if "price" in normalized:
            return "Price filter"
        if "query matched" in normalized:
            return "Profile match"
        if "duplicate check" in normalized:
            return "Duplicate check"
        return "Profile match"

    def _log_pipeline_step(
        self,
        *,
        ad: Any,
        step: str,
        passed: bool,
        reason: str,
    ) -> None:
        self.logger.info("[Advertisement]")
        self.logger.info("Title:")
        self.logger.info("%s", getattr(ad, "title", ""))
        self.logger.info("Step:")
        self.logger.info("%s", step)
        self.logger.info("Result:")
        self.logger.info("%s", "PASS" if passed else "FAIL")
        self.logger.info("Reason:")
        self.logger.info("%s", reason)
        self.logger.info("--------------------------------")

    def _log_filter_decision(
        self,
        *,
        profile: Profile,
        ad: Any,
        matched_queries: list[str],
        checks: list[tuple[str, bool, str | None]],
        final_result: str,
        reason: str | None,
    ) -> None:
        self.logger.info("--------------------------------------------------")
        self.logger.info("Advertisement:")
        self.logger.info("%s", getattr(ad, "title", ""))
        self.logger.info("Profile:")
        self.logger.info("%s", profile.name)
        self.logger.info("Matched query:")
        self.logger.info("%s", ", ".join(matched_queries) if matched_queries else "N/A")
        self.logger.info("Decision:")
        for label, passed, detail in checks:
            status = "YES" if passed else "NO"
            if detail:
                self.logger.info("%s: %s (%s)", label, status, detail)
            else:
                self.logger.info("%s: %s", label, status)
        self.logger.info("FINAL RESULT:")
        self.logger.info("%s", final_result)
        if reason:
            self.logger.info("Reason:")
            self.logger.info("%s", reason)
        self.logger.info("--------------------------------------------------")

    async def _execute_profile_queries(
        self,
        profile: Profile,
        *,
        max_results: int = 10,
    ) -> dict[str, Any]:
        query_groups = profile.effective_query_groups()
        query_plan: list[tuple[str, str]] = []
        seen_queries: set[str] = set()
        for group_name, group_queries in query_groups.items():
            for query in group_queries:
                marker = " ".join(query.split()).strip().lower()
                if not marker or marker in seen_queries:
                    continue
                seen_queries.add(marker)
                query_plan.append((query, group_name))

        if not query_plan:
            return {
                "queries": [],
                "query_stats": [],
                "merged_ads": [],
                "found_by_identity": {},
                "duplicates_removed": 0,
                "group_stats": {},
            }

        merged_ads_by_identity: dict[str, Any] = {}
        found_by_identity: dict[str, list[str]] = defaultdict(list)
        query_stats: list[dict[str, Any]] = []
        duplicates_removed = 0
        group_stats: dict[str, dict[str, int | set[str]]] = {}
        for _, group_name in query_plan:
            group_stats.setdefault(
                group_name,
                {
                    "queries": 0,
                    "ads_found": 0,
                    "duplicates_removed": 0,
                    "_identities": set(),
                },
            )

        for query, group_name in query_plan:
            group_stats[group_name]["queries"] = int(group_stats[group_name]["queries"]) + 1
            search = Search(
                query=query,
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
                max_results=max_results,
            )
            search_record = await self.search_manager.add_search(search)

            self.logger.info("Running query profile=%s query=%s", profile.name, query)
            query_started = time.monotonic()
            ads = await self.engine.search(search)
            ads_after_parser = len(ads)
            query_identities: set[str] = set()
            query_duplicates = 0

            for ad in ads:
                identity = self._ad_identity(ad)
                query_identities.add(identity)
                if identity in merged_ads_by_identity:
                    query_duplicates += 1
                    duplicates_removed += 1
                else:
                    merged_ads_by_identity[identity] = ad
                if query not in found_by_identity[identity]:
                    found_by_identity[identity].append(query)

            group_stats[group_name]["ads_found"] = int(group_stats[group_name]["ads_found"]) + len(ads)
            group_stats[group_name]["duplicates_removed"] = (
                int(group_stats[group_name]["duplicates_removed"]) + query_duplicates
            )
            identities = group_stats[group_name]["_identities"]
            if isinstance(identities, set):
                identities.update(query_identities)

            if search_record.id is not None and ads:
                await self.search_manager.mark_last_seen_ad(search_record.id, ads[0].url)

            stat = {
                "query": query,
                "query_group": group_name,
                "ads_found": len(ads),
                "ads_after_parser": ads_after_parser,
                "duplicates_removed": query_duplicates,
                "ads_after_merge": len(query_identities),
                "duration_seconds": round(time.monotonic() - query_started, 3),
                "_ad_identities": query_identities,
            }
            query_stats.append(stat)
            self.logger.info(
                "Pipeline stage=search.complete profile=%s query=%s ads_returned=%s",
                profile.name,
                query,
                len(ads),
            )
            self.logger.info(
                "Query stats profile=%s query='%s' found=%s parsed=%s duplicates_removed=%s unique_in_query=%s duration=%.3fs",
                profile.name,
                query,
                stat["ads_found"],
                stat["ads_after_parser"],
                stat["duplicates_removed"],
                stat["ads_after_merge"],
                stat["duration_seconds"],
            )

        return {
            "queries": [query for query, _ in query_plan],
            "query_stats": query_stats,
            "merged_ads": list(merged_ads_by_identity.values()),
            "found_by_identity": dict(found_by_identity),
            "duplicates_removed": duplicates_removed,
            "group_stats": {
                group_name: {
                    "queries": int(stats.get("queries", 0)),
                    "ads_found": int(stats.get("ads_found", 0)),
                    "duplicates_removed": int(stats.get("duplicates_removed", 0)),
                    "unique_ads": len(stats.get("_identities", set())),
                }
                for group_name, stats in group_stats.items()
            },
        }

    def _ad_identity(self, ad: Any) -> str:
        url = (getattr(ad, "url", "") or "").strip()
        if url:
            return f"url::{url.lower()}"
        ad_id = (getattr(ad, "advertisement_id", "") or "").strip()
        if ad_id:
            return f"id::{ad_id.lower()}"
        title = (getattr(ad, "title", "") or "").strip().lower()
        seller = (getattr(ad, "seller", "") or "").strip().lower()
        price = getattr(ad, "price", None)
        return f"fallback::{title}|{seller}|{price}"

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

    def _apply_profile_filters(
        self,
        profile: Profile,
        ads: list[Any],
        *,
        found_by_identity: dict[str, list[str]] | None = None,
        return_stats: bool = False,
        log_decisions: bool = False,
    ) -> list[Any] | tuple[list[Any], dict[str, Any]]:
        include_keywords = [keyword.lower() for keyword in profile.include_keywords]
        exclude_keywords = [keyword.lower() for keyword in profile.exclude_keywords]
        exact_phrases = [phrase.lower() for phrase in profile.exact_phrases]
        required_keywords = [keyword.lower() for keyword in profile.required_keywords]
        optional_keywords = [keyword.lower() for keyword in profile.optional_keywords]
        required_parts = [item.lower() for item in profile.required_parts]
        required_models = [item.lower() for item in profile.required_models]
        required_brands = [item.lower() for item in profile.required_brands]
        seller_counts: dict[str, int] = {}
        for ad in ads:
            seller = (getattr(ad, "seller", None) or "").strip().lower()
            if seller:
                seller_counts[seller] = seller_counts.get(seller, 0) + 1

        filtered: list[Any] = []
        rejected_by_reason: dict[str, int] = defaultdict(int)
        rejected_by_decision: dict[str, int] = defaultdict(int)

        def reject(reason: str) -> None:
            rejected_by_reason[reason] += 1

        for ad in ads:
            identity = self._ad_identity(ad)
            matched_queries = (found_by_identity or {}).get(identity, [])
            title = (getattr(ad, "title", "") or "").lower()
            description = (getattr(ad, "description", "") or "").lower()
            combined = f"{title} {description}".strip()
            decision_checks: list[tuple[str, bool, str | None]] = [
                ("Query matched", True, ", ".join(matched_queries) if matched_queries else None),
                (
                    "Duplicate check passed",
                    True,
                    "merged across query results",
                ),
            ]
            rejection_reason: str | None = None
            if log_decisions:
                self._log_pipeline_step(
                    ad=ad,
                    step="Advertisement discovered",
                    passed=True,
                    reason="Advertisement entered pipeline",
                )
                self._log_pipeline_step(
                    ad=ad,
                    step="Duplicate check",
                    passed=True,
                    reason="Unique after query merge",
                )
                self._log_pipeline_step(
                    ad=ad,
                    step="Profile match",
                    passed=True,
                    reason=(
                        ", ".join(matched_queries)
                        if matched_queries
                        else "Matched profile filters"
                    ),
                )

            def fail(label: str, reason: str, detail: str | None = None) -> None:
                nonlocal rejection_reason
                decision_checks.append((label, False, detail))
                rejection_reason = reason
                reject(reason)
                decision = self._central_decision_reason(reason)
                rejected_by_decision[decision] += 1
                if log_decisions:
                    self._log_pipeline_step(
                        ad=ad,
                        step=self._pipeline_step_from_filter_label(label),
                        passed=False,
                        reason=detail or decision,
                    )
                    self._log_pipeline_step(
                        ad=ad,
                        step="Finished",
                        passed=False,
                        reason=decision,
                    )
                    self._log_filter_decision(
                        profile=profile,
                        ad=ad,
                        matched_queries=matched_queries,
                        checks=decision_checks,
                        final_result="SKIPPED",
                        reason=reason,
                    )

            def pass_check(label: str, detail: str | None = None) -> None:
                decision_checks.append((label, True, detail))

            if include_keywords and not any(
                keyword in combined for keyword in include_keywords
            ):
                fail("Required keywords matched", "required keywords", ", ".join(include_keywords))
                continue
            if include_keywords:
                pass_check("Required keywords matched", ", ".join(include_keywords))
            if exclude_keywords and any(
                keyword in combined for keyword in exclude_keywords
            ):
                fail("Excluded keywords matched", "excluded keywords", ", ".join(exclude_keywords))
                continue
            if exclude_keywords:
                pass_check("Excluded keywords matched", ", ".join(exclude_keywords))
            if exact_phrases and not all(
                phrase in combined for phrase in exact_phrases
            ):
                fail("Exact phrases matched", "required keywords", ", ".join(exact_phrases))
                continue
            if exact_phrases:
                pass_check("Exact phrases matched", ", ".join(exact_phrases))
            if required_keywords and not all(
                keyword in combined for keyword in required_keywords
            ):
                fail("Required keywords matched", "required keywords", ", ".join(required_keywords))
                continue
            if required_keywords:
                pass_check("Required keywords matched", ", ".join(required_keywords))
            if optional_keywords and not any(
                keyword in combined for keyword in optional_keywords
            ):
                fail("Optional keywords matched", "optional keywords", ", ".join(optional_keywords))
                continue
            if optional_keywords:
                pass_check("Optional keywords matched", ", ".join(optional_keywords))
            if required_parts and not all(part in combined for part in required_parts):
                fail("Required parts matched", "required keywords", ", ".join(required_parts))
                continue
            if required_parts:
                pass_check("Required parts matched", ", ".join(required_parts))
            if required_models and not all(model in combined for model in required_models):
                fail("Required models matched", "required keywords", ", ".join(required_models))
                continue
            if required_models:
                pass_check("Required models matched", ", ".join(required_models))
            if required_brands and not all(brand in combined for brand in required_brands):
                fail("Required brands matched", "required keywords", ", ".join(required_brands))
                continue
            if required_brands:
                pass_check("Required brands matched", ", ".join(required_brands))

            if profile.category:
                pass_check("Category matched", profile.category)

            if profile.condition and profile.condition.lower() not in combined:
                fail("Condition matched", "category", profile.condition)
                continue
            if profile.condition:
                pass_check("Condition matched", profile.condition)

            price = getattr(ad, "price", None)
            if profile.ignore_without_price and price is None:
                fail("Price within limits", "price", "price missing")
                continue
            if (
                price is not None
                and profile.price_min is not None
                and price < profile.price_min
            ):
                fail(
                    "Price within limits",
                    "price",
                    f"minimum={profile.price_min} actual={price}",
                )
                continue
            if (
                price is not None
                and profile.price_max is not None
                and price > profile.price_max
            ):
                fail(
                    "Price within limits",
                    "price",
                    f"maximum={profile.price_max} actual={price}",
                )
                continue
            if profile.price_min is not None or profile.price_max is not None:
                pass_check(
                    "Price within limits",
                    f"min={profile.price_min or 'N/A'} max={profile.price_max or 'N/A'}",
                )

            if profile.ignore_without_images and not getattr(ad, "image", None):
                fail("Images present", "other", "image missing")
                continue
            if profile.ignore_without_images:
                pass_check("Images present", "yes")

            if profile.minimum_cc is not None or profile.maximum_cc is not None:
                cc_values = [
                    int(value) for value in re.findall(r"\b(\d{2,3})\s*cc\b", combined)
                ]
                if not cc_values:
                    fail("CC matched", "other", "cc missing")
                    continue
                if profile.minimum_cc is not None and max(cc_values) < profile.minimum_cc:
                    fail(
                        "CC matched",
                        "other",
                        f"minimum={profile.minimum_cc} actual={max(cc_values)}",
                    )
                    continue
                if profile.maximum_cc is not None and min(cc_values) > profile.maximum_cc:
                    fail(
                        "CC matched",
                        "other",
                        f"maximum={profile.maximum_cc} actual={min(cc_values)}",
                    )
                    continue
                pass_check("CC matched", ", ".join(str(value) for value in cc_values))

            if profile.minimum_year is not None or profile.maximum_year is not None:
                year_values = [
                    int(value) for value in re.findall(r"\b(19\d{2}|20\d{2})\b", combined)
                ]
                if year_values:
                    newest = max(year_values)
                    if profile.minimum_year is not None and newest < profile.minimum_year:
                        fail(
                            "Year matched",
                            "other",
                            f"minimum={profile.minimum_year} actual={newest}",
                        )
                        continue
                    if profile.maximum_year is not None and newest > profile.maximum_year:
                        fail(
                            "Year matched",
                            "other",
                            f"maximum={profile.maximum_year} actual={newest}",
                        )
                        continue
                    pass_check("Year matched", ", ".join(str(value) for value in year_values))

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
                            fail(
                                "Age within limits",
                                "other",
                                f"maximum_hours={profile.ignore_older_than_hours}",
                            )
                            continue
                    except ValueError:
                        self.logger.info(
                            "Pipeline stage=age-parse ad='%s' result=invalid-posting-date",
                            getattr(ad, "title", ""),
                        )
                pass_check("Age within limits", f"maximum_hours={profile.ignore_older_than_hours}")

            if profile.ignore_sellers_with_less_than_ads is not None:
                seller = (getattr(ad, "seller", None) or "").strip().lower()
                if (
                    seller_counts.get(seller, 0)
                    < profile.ignore_sellers_with_less_than_ads
                ):
                    fail(
                        "Seller activity passed",
                        "other",
                        f"minimum_ads={profile.ignore_sellers_with_less_than_ads}",
                    )
                    continue
                pass_check(
                    "Seller activity passed",
                    f"minimum_ads={profile.ignore_sellers_with_less_than_ads}",
                )

            filtered.append(ad)
            if log_decisions:
                self._log_pipeline_step(
                    ad=ad,
                    step="Finished",
                    passed=True,
                    reason="Passed filter pipeline",
                )
            if log_decisions:
                self._log_filter_decision(
                    profile=profile,
                    ad=ad,
                    matched_queries=matched_queries,
                    checks=decision_checks,
                    final_result="NOTIFY",
                    reason=None,
                )

        if not return_stats:
            return filtered

        stats = {
            "total_input": len(ads),
            "total_output": len(filtered),
            "rejected_total": max(0, len(ads) - len(filtered)),
            "rejected_by_reason": dict(rejected_by_reason),
            "rejected_by_decision": dict(rejected_by_decision),
        }
        return filtered, stats


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="dealbot")
    parser.add_argument(
        "--test-mode",
        action="store_true",
        help="Run the notification flow in test mode",
    )
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("start")
    test_parser = subparsers.add_parser("test")
    test_subparsers = test_parser.add_subparsers(dest="test_command")
    test_profile_parser = test_subparsers.add_parser("profile")
    test_profile_parser.add_argument("name")
    subparsers.add_parser("doctor")
    subparsers.add_parser("status")
    subparsers.add_parser("logs")
    subparsers.add_parser("metrics")

    reset_parser = subparsers.add_parser("reset")
    reset_subparsers = reset_parser.add_subparsers(dest="reset_command")

    for reset_target in ["ads", "notifications", "metrics", "all"]:
        target_parser = reset_subparsers.add_parser(reset_target)
        target_parser.add_argument("--force", action="store_true")

    profile_parser = subparsers.add_parser("profile")
    profile_subparsers = profile_parser.add_subparsers(dest="profile_command")

    for action in ["create", "edit"]:
        action_parser = profile_subparsers.add_parser(action)
        action_parser.add_argument("name")
        action_parser.add_argument("--enabled", dest="enabled", action="store_true")
        action_parser.add_argument("--disabled", dest="enabled", action="store_false")
        action_parser.set_defaults(enabled=None)
        action_parser.add_argument("--poll-interval", type=int)
        action_parser.add_argument("--priority", type=int)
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

    def _confirmed(force: bool, target: str) -> bool:
        if force:
            return True
        answer = input(
            f"This will reset '{target}' data. Type 'yes' to continue: "
        ).strip()
        return answer.lower() == "yes"

    if args.command == "test":
        if getattr(args, "test_command", None) == "profile":
            result = asyncio.run(app.profile_test(args.name))
            print(f"Search duration: {result['search_duration_seconds']}s")
            print(f"Advertisements found: {result['ads_found']}")
            print(f"New advertisements: {result['new_ads']}")
            print(f"Duplicates: {result['duplicates']}")
            print(f"Filtered: {result['filtered']}")
            print(f"Notifications: {result['ads_would_notify']}")
        else:
            asyncio.run(app.test_once())
    elif args.command == "doctor":
        asyncio.run(app.doctor())
    elif args.command == "status":
        print(app.status_text())
    elif args.command == "logs":
        print(app.logs_tail(lines=100))
    elif args.command == "metrics":
        print(app.metrics_json())
    elif args.command == "reset":
        if args.reset_command is None:
            reset_parser.print_help()
            return
        if not _confirmed(args.force, args.reset_command):
            print("Reset cancelled.")
            return
        if args.reset_command == "ads":
            result = app.reset_ads()
            print(
                "Reset ads complete: "
                f"advertisements={result['advertisements_deleted']} "
                f"profile_links={result['profile_advertisements_deleted']} "
                f"search_last_seen={result['search_last_seen_reset']}"
            )
        elif args.reset_command == "notifications":
            result = app.reset_notifications()
            print(
                "Reset notifications complete: "
                f"history={result['notification_history_deleted']} "
                f"notified_ads={result['notified_ads_deleted']} "
                f"cooldown_reset={result['advertisement_cooldown_reset']}"
            )
        elif args.reset_command == "metrics":
            result = app.reset_metrics()
            print(
                "Reset metrics complete: "
                f"runtime_metrics={result['runtime_metrics_deleted']} "
                f"advertisement_events={result['advertisement_events_deleted']} "
                f"http_request_log={result['http_request_log_deleted']} "
                f"profile_test_runs={result['profile_test_runs_deleted']}"
            )
        elif args.reset_command == "all":
            result = app.reset_all()
            print("Reset all complete.")
            print(
                "- Ads: "
                f"advertisements={result['ads']['advertisements_deleted']} "
                f"profile_links={result['ads']['profile_advertisements_deleted']} "
                f"search_last_seen={result['ads']['search_last_seen_reset']}"
            )
            print(
                "- Notifications: "
                f"history={result['notifications']['notification_history_deleted']} "
                f"notified_ads={result['notifications']['notified_ads_deleted']} "
                f"cooldown_reset={result['notifications']['advertisement_cooldown_reset']}"
            )
            print(
                "- Metrics: "
                f"runtime_metrics={result['metrics']['runtime_metrics_deleted']} "
                f"advertisement_events={result['metrics']['advertisement_events_deleted']} "
                f"http_request_log={result['metrics']['http_request_log_deleted']} "
                f"profile_test_runs={result['metrics']['profile_test_runs_deleted']}"
            )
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
                priority=args.priority if args.priority is not None else 0,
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
            if args.priority is not None:
                changes["priority"] = args.priority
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
                    f"- {profile.name} ({status}) priority={profile.priority} query='{profile.effective_query()}' min_score={profile.effective_minimum_score()}"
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
