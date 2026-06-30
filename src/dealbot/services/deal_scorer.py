from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from ..models.ad import Ad
from ..storage.database import DatabaseManager
from ..storage.repositories import AdvertisementRepository


@dataclass(slots=True)
class DealScore:
    advertisement_id: str
    score: int
    breakdown: dict[str, int]


class ScoreRule(Protocol):
    def score(self, ad: Ad, context: dict[str, object] | None = None) -> int: ...


class PriceScoreRule:
    def score(self, ad: Ad, context: dict[str, object] | None = None) -> int:
        price = ad.price
        if price is None:
            return 0
        comparable = context or {}
        similar = comparable.get("similar_prices")
        if not isinstance(similar, list) or not similar:
            return 50
        values = [float(value) for value in similar if isinstance(value, (int, float))]
        if not values:
            return 50
        average = sum(values) / len(values)
        if average <= 0:
            return 50
        ratio = price / average
        if ratio <= 0.8:
            return 100
        if ratio >= 1.2:
            return 20
        return int(100 - ((ratio - 1) * 250))


class AgeScoreRule:
    def score(self, ad: Ad, context: dict[str, object] | None = None) -> int:
        age_days = context.get("age_days") if context else None
        if not isinstance(age_days, (int, float)):
            return 50
        if age_days <= 1:
            return 100
        if age_days >= 14:
            return 20
        return max(20, 100 - int(age_days * 6))


class TitleCompletenessRule:
    def score(self, ad: Ad, context: dict[str, object] | None = None) -> int:
        title = (ad.title or "").strip()
        return 100 if len(title) >= 10 else max(20, len(title) * 10)


class DescriptionCompletenessRule:
    def score(self, ad: Ad, context: dict[str, object] | None = None) -> int:
        description = (ad.description or "").strip()
        if not description:
            return 0
        return 100 if len(description) >= 80 else min(100, len(description))


class ImageCountRule:
    def score(self, ad: Ad, context: dict[str, object] | None = None) -> int:
        image_count = context.get("image_count") if context else None
        if not isinstance(image_count, (int, float)):
            return 50
        if image_count >= 5:
            return 100
        if image_count <= 0:
            return 0
        return int(image_count * 20)


class SellerReputationRule:
    def score(self, ad: Ad, context: dict[str, object] | None = None) -> int:
        reputation = context.get("seller_reputation") if context else None
        if not isinstance(reputation, (int, float)):
            return 50
        if reputation >= 4.5:
            return 100
        if reputation <= 1.0:
            return 0
        return int(reputation * 20)


class DealScorer:
    def __init__(
        self,
        database_manager: DatabaseManager | None = None,
        rules: list[ScoreRule] | None = None,
    ) -> None:
        self._database_manager = database_manager or DatabaseManager()
        self._database_manager.initialize()
        self._advertisement_repository = AdvertisementRepository(self._database_manager)
        self._rules = rules or [
            PriceScoreRule(),
            AgeScoreRule(),
            TitleCompletenessRule(),
            DescriptionCompletenessRule(),
            ImageCountRule(),
            SellerReputationRule(),
        ]

    def score_ad(self, ad: Ad, context: dict[str, object] | None = None) -> DealScore:
        breakdown: dict[str, int] = {}
        for rule in self._rules:
            rule_name = type(rule).__name__
            breakdown[rule_name] = rule.score(ad, context)
        weighted_score = int(sum(breakdown.values()) / len(breakdown))
        confidence_penalty = self._market_confidence_penalty(context)
        if confidence_penalty > 0:
            breakdown["MarketConfidencePenalty"] = -confidence_penalty
            weighted_score -= confidence_penalty
        return DealScore(
            advertisement_id=ad.url,
            score=min(100, max(0, weighted_score)),
            breakdown=breakdown,
        )

    def _market_confidence_penalty(self, context: dict[str, object] | None) -> int:
        if not context:
            return 0
        payload = context.get("fair_market_value")
        if not isinstance(payload, dict):
            return 0
        confidence = payload.get("confidence")
        if not isinstance(confidence, (int, float)):
            return 0
        if confidence >= 60:
            return 0
        return min(30, int((60 - confidence) * 0.6))

    def persist_score(self, score: DealScore) -> None:
        with self._database_manager.get_connection() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS deal_scores (
                    advertisement_id TEXT PRIMARY KEY,
                    score INTEGER NOT NULL,
                    breakdown TEXT NOT NULL
                )
                """)
            connection.execute(
                "INSERT INTO deal_scores(advertisement_id, score, breakdown) VALUES(?, ?, ?) ON CONFLICT(advertisement_id) DO UPDATE SET score=excluded.score, breakdown=excluded.breakdown",
                (score.advertisement_id, score.score, str(score.breakdown)),
            )
            connection.commit()

    def score_and_persist(
        self, ad: Ad, context: dict[str, object] | None = None
    ) -> DealScore:
        score = self.score_ad(ad, context)
        self.persist_score(score)
        return score
