from __future__ import annotations

from pathlib import Path

import pytest

from dealbot.app import DealBotApp
from dealbot.core.config import Config
from dealbot.engines.marktplaats.engine import MarktplaatsEngine
from dealbot.models.ad import Ad
from dealbot.models.search import Search
from dealbot.profiles.manager import ProfileManager
from dealbot.profiles.models import Profile
from dealbot.services.deal_scorer import DealScorer, DealScore
from dealbot.services.market_analyzer import MarketAnalyzer
from dealbot.storage.database import DatabaseManager


class StubEngine(MarktplaatsEngine):
    async def search(self, search: Search) -> list[Ad]:
        del search
        return [
            Ad(
                title="Apple iPhone 14 Pro",
                url="https://example.com/1",
                price=750.0,
                image="https://example.com/1.jpg",
                seller="shop-a",
            )
        ]

    async def close(self) -> None:
        return None


class StubNotifier:
    def __init__(self) -> None:
        self.last_notification_reason = "below score threshold"
        self.bot_token = "token"
        self.chat_id = "123"

    async def notify(self, *args, **kwargs) -> bool:
        del args, kwargs
        return False

    async def close(self) -> None:
        return None


@pytest.mark.asyncio
async def test_pipeline_logs_structured_ad_notification_line(
    tmp_path: Path, caplog
) -> None:
    Config._instance = None
    db_path = tmp_path / "pipeline-logs.db"
    settings = Config(database_path=db_path)
    database = DatabaseManager(db_path=db_path)
    manager = ProfileManager(database)
    manager.save(
        Profile(
            name="phones",
            include_keywords=["iphone"],
            search_query="iphone",
            minimum_score=95,
            telegram_enabled=True,
        )
    )

    app = DealBotApp(
        settings=settings,
        profile_manager=manager,
        engine=StubEngine(),
        notifier=StubNotifier(),
        market_analyzer=MarketAnalyzer(database, DealScorer(database)),
    )
    profile = manager.get("phones")
    assert profile is not None

    with caplog.at_level("INFO"):
        await app._run_profile_job(profile)

    assert "Pipeline stage=search.complete" in caplog.text
    assert "Pipeline stage=classification" in caplog.text
    assert "Ad: Apple iPhone 14 Pro | Status: SKIPPED | Reason: below score threshold" in caplog.text
