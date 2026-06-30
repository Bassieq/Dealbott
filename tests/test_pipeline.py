import pytest

from dealbot.core.pipeline import (
    AnalyzeMarketStage,
    ProcessingPipeline,
    QueueNotificationsStage,
    ScoreAdsStage,
)
from dealbot.models.ad import Ad
from dealbot.services.deal_scorer import DealScorer
from dealbot.services.market_analyzer import MarketAnalyzer, MarketStats
from dealbot.storage.database import DatabaseManager


class RecordingFetchStage:
    async def process(self, context: dict[str, object]) -> dict[str, object]:
        context["ads"] = [Ad(title="iPhone", url="https://example.com/1", price=100.0)]
        return context


class RecordingStoreStage:
    async def process(self, context: dict[str, object]) -> dict[str, object]:
        context["stored_ads"] = context.get("ads", [])
        return context


@pytest.mark.asyncio
async def test_pipeline_runs_stages_in_order() -> None:
    pipeline = ProcessingPipeline([RecordingFetchStage(), RecordingStoreStage()])
    context = await pipeline.run({"query": "iphone"})

    assert context["stored_ads"][0].title == "iPhone"


@pytest.mark.asyncio
async def test_analyze_market_stage_uses_market_stats(tmp_path) -> None:
    analyzer = MarketAnalyzer(
        database_manager=DatabaseManager(db_path=tmp_path / "market.db")
    )
    stage = AnalyzeMarketStage(analyzer=analyzer)

    context = await stage.process(
        {
            "query": "iphone",
            "ads": [
                Ad(title="Phone A", url="https://example.com/1", price=100.0),
                Ad(title="Phone B", url="https://example.com/2", price=80.0),
            ],
        }
    )

    stats = context["market_stats"]
    assert isinstance(stats, MarketStats)
    assert stats.average_price == 90.0


@pytest.mark.asyncio
async def test_score_ads_stage_scores_ads(tmp_path) -> None:
    scorer = DealScorer(
        database_manager=DatabaseManager(db_path=tmp_path / "scores.db")
    )
    stage = ScoreAdsStage(scorer=scorer)

    context = await stage.process(
        {
            "ads": [Ad(title="Phone", url="https://example.com/3", price=90.0)],
            "market_stats": MarketStats(
                query="iphone",
                average_price=90.0,
                median_price=90.0,
                lowest_price=80.0,
                highest_price=100.0,
                standard_deviation=0.0,
            ),
        }
    )

    scored_ads = context["scored_ads"]
    assert len(scored_ads) == 1
    assert scored_ads[0][1] >= 0


@pytest.mark.asyncio
async def test_queue_notifications_stage_prepares_payload() -> None:
    stage = QueueNotificationsStage()
    context = await stage.process(
        {
            "scored_ads": [
                (Ad(title="Phone", url="https://example.com/4", price=50.0), 80)
            ]
        }
    )

    assert len(context["notifications"]) == 1
    assert context["notifications"][0]["score"] == 80
