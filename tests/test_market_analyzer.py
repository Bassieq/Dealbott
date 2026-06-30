import pytest

from dealbot.models.ad import Ad
from dealbot.services.market_analyzer import MarketAnalyzer
from dealbot.storage.database import DatabaseManager


@pytest.mark.asyncio
async def test_market_analyzer_computes_statistics_and_persists(tmp_path):
    database_manager = DatabaseManager(db_path=tmp_path / "market.db")
    analyzer = MarketAnalyzer(database_manager=database_manager)
    ads = [
        Ad(title="Phone A", url="https://example.com/a", price=100.0),
        Ad(title="Phone B", url="https://example.com/b", price=120.0),
        Ad(title="Phone C", url="https://example.com/c", price=80.0),
    ]

    stats = await analyzer.analyze_query("iphone", ads)

    assert stats.average_price == 100.0
    assert stats.median_price == 100.0
    assert stats.lowest_price == 80.0
    assert stats.highest_price == 120.0
    assert stats.price_drop_detected is False
    assert stats.cheap_ads == ["https://example.com/c"]

    with database_manager.get_connection() as connection:
        row = connection.execute(
            "SELECT average_price FROM market_stats WHERE query = ?", ("iphone",)
        ).fetchone()

    assert row is not None
    assert row[0] == 100.0


@pytest.mark.asyncio
async def test_market_analyzer_scores_ads_with_market_context(tmp_path):
    database_manager = DatabaseManager(db_path=tmp_path / "market_scores.db")
    analyzer = MarketAnalyzer(database_manager=database_manager)
    ads = [Ad(title="Cheap phone", url="https://example.com/cheap", price=50.0)]

    scored = await analyzer.score_ads_with_market_context("iphone", ads)

    assert len(scored) == 1
    assert scored[0][1] >= 0
