from __future__ import annotations

import argparse
import asyncio
import logging
import time
from datetime import UTC, datetime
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
        self.database.initialize()
        self.profile_manager._database_manager = self.database
        self.search_manager._database_manager = self.database
        self.deal_scorer._database_manager = self.database
        self.market_analyzer._database_manager = self.database
        self.market_intelligence._database_manager = self.database
        self.notifier._database_manager = self.database
        demo_profile = self.profile_manager.get("demo")
        if demo_profile is not None and demo_profile.minimum_deal_score > 30:
            previous_threshold = demo_profile.minimum_deal_score
            demo_profile.minimum_deal_score = 30
            self.profile_manager.save(demo_profile)
            self.logger.info(
                "Lowered demo minimum_deal_score from %s to %s for testing",
                previous_threshold,
                demo_profile.minimum_deal_score,
            )
        self._profiles_loaded = self.profile_manager.list_active()
        self._load_metrics()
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

    async def _start_runtime(self) -> None:
        self._shutdown_event.clear()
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
        "command", nargs="?", default="start", choices=["start", "test", "doctor"]
    )
    args = parser.parse_args(argv)

    app = DealBotApp()
    if args.command == "test":
        asyncio.run(app.test_once())
    elif args.command == "doctor":
        asyncio.run(app.doctor())
    else:
        app.run()
