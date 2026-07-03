from pathlib import Path

import pytest

from dealbot.app import DealBotApp
from dealbot.core.config import Config
from dealbot.engines.marktplaats.engine import MarktplaatsEngine
from dealbot.models.ad import Ad
from dealbot.models.search import Search
from dealbot.profiles.manager import ProfileManager
from dealbot.profiles.models import Profile
from dealbot.services.deal_scorer import DealScorer
from dealbot.services.market_analyzer import MarketAnalyzer
from dealbot.services.search_manager import SearchManager
from dealbot.services.telegram_notifier import TelegramNotifier
from dealbot.storage.database import DatabaseManager


class StubEngine(MarktplaatsEngine):
    async def search(self, search: Search) -> list[Ad]:
        return [
            Ad(
                title="Piaggio Zip",
                url="https://example.com/pipeline",
                price=90.0,
                description="Excellent condition",
            )
        ]


class StubTransport:
    async def post(self, url: str, json: dict[str, object], timeout: float = 10.0):
        import httpx

        request = httpx.Request("POST", url)
        return httpx.Response(200, request=request, json={"ok": True})


@pytest.mark.asyncio
async def test_full_pipeline_runs_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEALBOT_TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("DEALBOT_TELEGRAM_CHAT_ID", "123")
    config = Config(database_path=tmp_path / "app.db")
    database = DatabaseManager(config.database_path)
    profile_manager = ProfileManager(database)
    profile_manager.save(
        Profile(
            name="phones",
            enabled=True,
            search_query="zip",
            minimum_deal_score=70,
            polling_interval=1,
        )
    )
    search_manager = SearchManager(database)
    engine = StubEngine()
    deal_scorer = DealScorer(database)
    market_analyzer = MarketAnalyzer(database, deal_scorer)
    notifier = TelegramNotifier(
        config=config, transport=StubTransport(), database_manager=database
    )
    app = DealBotApp(
        settings=config,
        profile_manager=profile_manager,
        search_manager=search_manager,
        engine=engine,
        market_analyzer=market_analyzer,
        deal_scorer=deal_scorer,
        notifier=notifier,
    )

    result = await app.profile_test("phones")

    assert result["ads_found"] == 1
    assert result["ads_would_notify"] == 1
