from __future__ import annotations

from datetime import datetime, timedelta

from dealbot.models.ad import Ad
from dealbot.profiles.models import Profile
from dealbot.services.market_intelligence import MarketIntelligenceEngine
from dealbot.storage.database import DatabaseManager


def test_market_intelligence_computes_and_persists_stats(tmp_path):
    now = datetime(2026, 6, 30, 12, 0, 0)
    engine = MarketIntelligenceEngine(
        database_manager=DatabaseManager(db_path=tmp_path / "market-intelligence.db"),
        now_provider=lambda: now,
    )
    profile = Profile(name="phones", search_query="iphone")
    ads = [
        Ad(title="Apple iPhone 13 Pro", url="https://example.com/a", price=600.0),
        Ad(title="Apple iPhone 13 Pro zgan", url="https://example.com/b", price=650.0),
        Ad(title="Apple iPhone 13 Pro", url="https://example.com/c", price=550.0),
    ]

    stats_by_name, values_by_ad = engine.analyze_profile(profile, ads)

    normalized_name = engine.normalize_product_name("Apple iPhone 13 Pro")
    stats = stats_by_name[normalized_name]

    assert stats.sample_size == 3
    assert stats.average_price == 600.0
    assert stats.median_price == 600.0
    assert stats.lowest_price == 550.0
    assert stats.highest_price == 650.0
    assert 0 <= stats.confidence <= 100

    fair = values_by_ad["https://example.com/c"]
    assert fair.fair_market_value is not None
    assert fair.percentage_under_market_value is not None
    assert fair.percentage_under_market_value > 0

    with engine._database_manager.get_connection() as connection:
        persisted = connection.execute(
            """
            SELECT average_price, median_price, fair_market_value, confidence
            FROM market_intelligence_stats
            WHERE profile_name = ? AND normalized_product_name = ?
            """,
            ("phones", normalized_name),
        ).fetchone()

    assert persisted is not None
    assert persisted[0] == 600.0


def test_market_intelligence_trends_use_historical_observations(tmp_path):
    cursor = {"now": datetime(2026, 6, 30, 12, 0, 0)}
    engine = MarketIntelligenceEngine(
        database_manager=DatabaseManager(db_path=tmp_path / "market-trend.db"),
        now_provider=lambda: cursor["now"],
    )
    profile = Profile(name="phones", search_query="iphone")

    base_title = "Samsung Galaxy S23"
    points = [800.0, 780.0, 760.0, 740.0]
    for index, price in enumerate(points):
        cursor["now"] = datetime(2026, 6, 1, 12, 0, 0) + timedelta(days=index * 10)
        engine.analyze_profile(
            profile,
            [Ad(title=base_title, url=f"https://example.com/{index}", price=price)],
        )

    cursor["now"] = datetime(2026, 6, 30, 12, 0, 0)
    stats_by_name, _ = engine.analyze_profile(
        profile,
        [Ad(title=base_title, url="https://example.com/final", price=720.0)],
    )
    stats = stats_by_name[engine.normalize_product_name(base_title)]

    assert stats.trend_all_time < 0
    assert stats.trend_30d < 0
