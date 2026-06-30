import pytest

from dealbot.models.ad import Ad
from dealbot.services.deal_scorer import (
    AgeScoreRule,
    DealScorer,
    DescriptionCompletenessRule,
    ImageCountRule,
    PriceScoreRule,
    SellerReputationRule,
    TitleCompletenessRule,
)
from dealbot.storage.database import DatabaseManager


def test_price_rule_scores_below_market_price_highly():
    rule = PriceScoreRule()
    ad = Ad(title="iPhone", url="https://example.com/1", price=80.0)
    score = rule.score(ad, context={"similar_prices": [100.0, 110.0, 90.0]})
    assert score >= 90


def test_age_rule_penalizes_old_ads():
    rule = AgeScoreRule()
    ad = Ad(title="Phone", url="https://example.com/2", price=10.0)
    assert rule.score(ad, context={"age_days": 0}) == 100
    assert rule.score(ad, context={"age_days": 14}) <= 25


def test_title_and_description_rules_measure_completeness():
    title_rule = TitleCompletenessRule()
    desc_rule = DescriptionCompletenessRule()
    ad = Ad(
        title="Great phone",
        url="https://example.com/3",
        price=20.0,
        description="Great condition and battery health is very good",
    )
    assert title_rule.score(ad) >= 50
    assert desc_rule.score(ad) >= 20


def test_image_and_seller_rules_handle_optional_data():
    image_rule = ImageCountRule()
    seller_rule = SellerReputationRule()
    ad = Ad(title="Phone", url="https://example.com/4", price=20.0)
    assert image_rule.score(ad, context={"image_count": 0}) == 0
    assert seller_rule.score(ad, context={"seller_reputation": 4.7}) == 100


def test_deal_scorer_reduces_score_when_market_confidence_is_low():
    scorer = DealScorer(database_manager=DatabaseManager(db_path=":memory:"))
    ad = Ad(title="Phone", url="https://example.com/low-confidence", price=100.0)

    low_confidence_score = scorer.score_ad(
        ad,
        context={
            "similar_prices": [140.0, 145.0, 150.0],
            "age_days": 1,
            "image_count": 5,
            "seller_reputation": 4.8,
            "fair_market_value": {"value": 145.0, "confidence": 10.0},
        },
    )
    high_confidence_score = scorer.score_ad(
        ad,
        context={
            "similar_prices": [140.0, 145.0, 150.0],
            "age_days": 1,
            "image_count": 5,
            "seller_reputation": 4.8,
            "fair_market_value": {"value": 145.0, "confidence": 95.0},
        },
    )

    assert low_confidence_score.score < high_confidence_score.score
    assert low_confidence_score.breakdown["MarketConfidencePenalty"] < 0


@pytest.mark.asyncio
async def test_deal_scorer_persists_score(tmp_path):
    database_manager = DatabaseManager(db_path=tmp_path / "scores.db")
    scorer = DealScorer(database_manager=database_manager)
    ad = Ad(
        title="Very complete listing",
        url="https://example.com/5",
        price=120.0,
        description="Excellent condition and fully tested",
    )
    score = scorer.score_and_persist(
        ad,
        context={
            "similar_prices": [130.0, 125.0, 120.0],
            "age_days": 1,
            "image_count": 5,
            "seller_reputation": 4.8,
        },
    )

    assert 0 <= score.score <= 100
    with database_manager.get_connection() as connection:
        row = connection.execute(
            "SELECT score FROM deal_scores WHERE advertisement_id = ?", (ad.url,)
        ).fetchone()
    assert row is not None
    assert row[0] == score.score
