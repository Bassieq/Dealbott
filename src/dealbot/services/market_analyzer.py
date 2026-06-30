from __future__ import annotations

import statistics
from dataclasses import dataclass

from ..models.ad import Ad
from ..services.deal_scorer import DealScorer
from ..storage.database import DatabaseManager
from ..storage.repositories import AdvertisementRepository


@dataclass(slots=True)
class MarketStats:
    query: str
    average_price: float | None = None
    median_price: float | None = None
    lowest_price: float | None = None
    highest_price: float | None = None
    standard_deviation: float | None = None
    price_drop_detected: bool = False
    cheap_ads: list[str] | None = None


class MarketAnalyzer:
    def __init__(
        self,
        database_manager: DatabaseManager | None = None,
        deal_scorer: DealScorer | None = None,
    ) -> None:
        self._database_manager = database_manager or DatabaseManager()
        self._database_manager.initialize()
        self._advertisement_repository = AdvertisementRepository(self._database_manager)
        self._deal_scorer = deal_scorer or DealScorer(
            database_manager=self._database_manager
        )

    async def analyze_query(self, query: str, ads: list[Ad]) -> MarketStats:
        prices = [
            ad.price
            for ad in ads
            if isinstance(ad.price, (int, float)) and ad.price is not None
        ]
        if not prices:
            return MarketStats(query=query)

        average = sum(prices) / len(prices)
        median = statistics.median(prices)
        lowest = min(prices)
        highest = max(prices)
        deviation = statistics.pstdev(prices) if len(prices) > 1 else 0.0
        price_drop_detected = self._has_price_drop(prices)
        cheap_ads = self._find_unusually_cheap_ads(ads)

        stats = MarketStats(
            query=query,
            average_price=average,
            median_price=median,
            lowest_price=lowest,
            highest_price=highest,
            standard_deviation=deviation,
            price_drop_detected=price_drop_detected,
            cheap_ads=cheap_ads,
        )
        self._persist_stats(stats)
        return stats

    async def score_ads_with_market_context(
        self, query: str, ads: list[Ad]
    ) -> list[tuple[Ad, int]]:
        stats = await self.analyze_query(query, ads)
        scored: list[tuple[Ad, int]] = []
        for ad in ads:
            context: dict[str, object] = {
                "similar_prices": (
                    [stats.average_price] if stats.average_price is not None else []
                ),
                "price_drop_detected": stats.price_drop_detected,
                "cheap_ads": stats.cheap_ads or [],
            }
            score = self._deal_scorer.score_ad(ad, context)
            self._deal_scorer.persist_score(score)
            scored.append((ad, score.score))
        return scored

    def _has_price_drop(self, prices: list[float]) -> bool:
        if len(prices) < 3:
            return False
        if prices[-1] < prices[0] * 0.95 and prices[-2] < prices[0] * 0.98:
            return True
        return False

    def _find_unusually_cheap_ads(self, ads: list[Ad]) -> list[str]:
        prices = [
            ad.price
            for ad in ads
            if isinstance(ad.price, (int, float)) and ad.price is not None
        ]
        if len(prices) < 3:
            return []

        median = statistics.median(prices)
        mad = statistics.median([abs(price - median) for price in prices])
        if mad == 0:
            return []
        cheap_ids = [
            ad.url
            for ad in ads
            if isinstance(ad.price, (int, float))
            and ad.price is not None
            and (ad.price - median) < -2 * mad
        ]
        if cheap_ids:
            return cheap_ids

        threshold = median * 0.9
        return [
            ad.url
            for ad in ads
            if isinstance(ad.price, (int, float))
            and ad.price is not None
            and ad.price < threshold
        ]

    def _persist_stats(self, stats: MarketStats) -> None:
        with self._database_manager.get_connection() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS market_stats (
                    query TEXT PRIMARY KEY,
                    average_price REAL,
                    median_price REAL,
                    lowest_price REAL,
                    highest_price REAL,
                    standard_deviation REAL,
                    price_drop_detected INTEGER NOT NULL DEFAULT 0,
                    cheap_ads TEXT
                )
                """)
            connection.execute(
                """
                INSERT INTO market_stats(query, average_price, median_price, lowest_price, highest_price, standard_deviation, price_drop_detected, cheap_ads)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(query) DO UPDATE SET
                    average_price=excluded.average_price,
                    median_price=excluded.median_price,
                    lowest_price=excluded.lowest_price,
                    highest_price=excluded.highest_price,
                    standard_deviation=excluded.standard_deviation,
                    price_drop_detected=excluded.price_drop_detected,
                    cheap_ads=excluded.cheap_ads
                """,
                (
                    stats.query,
                    stats.average_price,
                    stats.median_price,
                    stats.lowest_price,
                    stats.highest_price,
                    stats.standard_deviation,
                    1 if stats.price_drop_detected else 0,
                    ",".join(stats.cheap_ads or []),
                ),
            )
            connection.commit()
