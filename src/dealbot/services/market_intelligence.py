from __future__ import annotations

import re
import statistics
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Callable

from ..models.ad import Ad
from ..profiles.models import Profile
from ..storage.database import DatabaseManager


@dataclass(slots=True)
class FairMarketValue:
    normalized_product_name: str
    fair_market_value: float | None
    confidence: float
    percentage_under_market_value: float | None


@dataclass(slots=True)
class MarketIntelligenceStats:
    profile_name: str
    normalized_product_name: str
    sample_size: int
    average_price: float | None
    median_price: float | None
    standard_deviation: float | None
    lowest_price: float | None
    highest_price: float | None
    trend_7d: float
    trend_30d: float
    trend_all_time: float
    fair_market_value: float | None
    confidence: float


class MarketIntelligenceEngine:
    _STOPWORDS = {
        "de",
        "het",
        "een",
        "te",
        "met",
        "zonder",
        "nieuw",
        "zgan",
        "in",
        "zeer",
        "mooie",
        "staat",
    }

    def __init__(
        self,
        database_manager: DatabaseManager | None = None,
        now_provider: Callable[[], datetime] | None = None,
    ) -> None:
        self._database_manager = database_manager or DatabaseManager()
        self._database_manager.initialize()
        self._now_provider = now_provider or (lambda: datetime.now(UTC))

    def analyze_profile(
        self, profile: Profile, advertisements: list[Ad]
    ) -> tuple[dict[str, MarketIntelligenceStats], dict[str, FairMarketValue]]:
        self._record_observations(profile, advertisements)

        grouped = self._load_grouped_observations(profile.name)
        stats_by_name: dict[str, MarketIntelligenceStats] = {}

        for normalized_name, history in grouped.items():
            prices = [price for _, price in history if price is not None]
            if not prices:
                continue
            average_price = sum(prices) / len(prices)
            median_price = statistics.median(prices)
            standard_deviation = statistics.pstdev(prices) if len(prices) > 1 else 0.0
            lowest_price = min(prices)
            highest_price = max(prices)
            trend_7d = self._compute_trend(history, days=7)
            trend_30d = self._compute_trend(history, days=30)
            trend_all_time = self._compute_trend(history, days=None)
            fair_market_value = self._estimate_fair_market_value(
                average_price=average_price,
                median_price=median_price,
                trend_30d=trend_30d,
            )
            confidence = self._estimate_confidence(
                sample_size=len(prices),
                fair_market_value=fair_market_value,
                standard_deviation=standard_deviation,
                history=history,
            )
            stats = MarketIntelligenceStats(
                profile_name=profile.name,
                normalized_product_name=normalized_name,
                sample_size=len(prices),
                average_price=average_price,
                median_price=median_price,
                standard_deviation=standard_deviation,
                lowest_price=lowest_price,
                highest_price=highest_price,
                trend_7d=trend_7d,
                trend_30d=trend_30d,
                trend_all_time=trend_all_time,
                fair_market_value=fair_market_value,
                confidence=confidence,
            )
            stats_by_name[normalized_name] = stats
            self._persist_stats(stats)

        value_by_ad_url: dict[str, FairMarketValue] = {}
        for ad in advertisements:
            normalized_name = self.normalize_product_name(ad.title)
            insight_stats = stats_by_name.get(normalized_name)
            if insight_stats is None:
                continue
            value_by_ad_url[ad.url] = FairMarketValue(
                normalized_product_name=normalized_name,
                fair_market_value=insight_stats.fair_market_value,
                confidence=insight_stats.confidence,
                percentage_under_market_value=self._percentage_under_market(
                    ad.price, insight_stats.fair_market_value
                ),
            )

        return stats_by_name, value_by_ad_url

    def normalize_product_name(self, title: str) -> str:
        normalized = re.sub(r"[^a-z0-9 ]+", " ", title.lower())
        normalized = re.sub(r"\s+", " ", normalized).strip()
        tokens = [token for token in normalized.split(" ") if token]
        filtered = [token for token in tokens if token not in self._STOPWORDS]
        return " ".join(filtered) if filtered else normalized

    def _record_observations(self, profile: Profile, advertisements: list[Ad]) -> None:
        observed_at = self._now_provider().replace(microsecond=0).isoformat()
        with self._database_manager.get_connection() as connection:
            for ad in advertisements:
                if ad.price is None:
                    continue
                connection.execute(
                    """
                    INSERT INTO market_observations (
                        profile_name,
                        normalized_product_name,
                        ad_url,
                        title,
                        price,
                        observed_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        profile.name,
                        self.normalize_product_name(ad.title),
                        ad.url,
                        ad.title,
                        ad.price,
                        observed_at,
                    ),
                )
            connection.commit()

    def _load_grouped_observations(
        self, profile_name: str
    ) -> dict[str, list[tuple[datetime, float | None]]]:
        grouped: dict[str, list[tuple[datetime, float | None]]] = {}
        with self._database_manager.get_connection() as connection:
            rows = connection.execute(
                """
                SELECT normalized_product_name, observed_at, price
                FROM market_observations
                WHERE profile_name = ?
                ORDER BY observed_at
                """,
                (profile_name,),
            ).fetchall()
        for row in rows:
            timestamp = self._ensure_utc(datetime.fromisoformat(row[1]))
            price = float(row[2]) if row[2] is not None else None
            grouped.setdefault(row[0], []).append((timestamp, price))
        return grouped

    def _compute_trend(
        self, history: list[tuple[datetime, float | None]], days: int | None
    ) -> float:
        now = self._ensure_utc(self._now_provider())
        filtered = history
        if days is not None:
            cutoff = now - timedelta(days=days)
            filtered = [entry for entry in history if entry[0] >= cutoff]
        prices = [price for _, price in filtered if price is not None]
        if len(prices) < 2:
            return 0.0
        midpoint = max(1, len(prices) // 2)
        start_average = sum(prices[:midpoint]) / len(prices[:midpoint])
        end_average = sum(prices[midpoint:]) / len(prices[midpoint:])
        if start_average <= 0:
            return 0.0
        return ((end_average - start_average) / start_average) * 100

    def _estimate_fair_market_value(
        self,
        *,
        average_price: float,
        median_price: float,
        trend_30d: float,
    ) -> float:
        trend_adjustment = 1 + (trend_30d / 100) * 0.2
        blended = (average_price * 0.4) + (median_price * 0.6)
        return max(0.0, blended * trend_adjustment)

    def _estimate_confidence(
        self,
        *,
        sample_size: int,
        fair_market_value: float | None,
        standard_deviation: float | None,
        history: list[tuple[datetime, float | None]],
    ) -> float:
        if sample_size <= 0 or fair_market_value is None or fair_market_value <= 0:
            return 0.0
        spread = 1.0
        if standard_deviation is not None:
            spread = max(0.0, 1.0 - (standard_deviation / max(fair_market_value, 1.0)))
        sample_component = min(1.0, sample_size / 20) * 55
        spread_component = min(1.0, spread) * 30
        recent_cutoff = self._ensure_utc(self._now_provider()) - timedelta(days=30)
        recent_count = sum(1 for timestamp, _ in history if timestamp >= recent_cutoff)
        recency_component = (recent_count / sample_size) * 15
        return max(
            0.0, min(100.0, sample_component + spread_component + recency_component)
        )

    def _ensure_utc(self, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def _percentage_under_market(
        self, ad_price: float | None, fair_market_value: float | None
    ) -> float | None:
        if ad_price is None or fair_market_value is None or fair_market_value <= 0:
            return None
        return ((fair_market_value - ad_price) / fair_market_value) * 100

    def _persist_stats(self, stats: MarketIntelligenceStats) -> None:
        with self._database_manager.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO market_intelligence_stats (
                    profile_name,
                    normalized_product_name,
                    sample_size,
                    average_price,
                    median_price,
                    standard_deviation,
                    lowest_price,
                    highest_price,
                    trend_7d,
                    trend_30d,
                    trend_all_time,
                    fair_market_value,
                    confidence,
                    updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(profile_name, normalized_product_name) DO UPDATE SET
                    sample_size=excluded.sample_size,
                    average_price=excluded.average_price,
                    median_price=excluded.median_price,
                    standard_deviation=excluded.standard_deviation,
                    lowest_price=excluded.lowest_price,
                    highest_price=excluded.highest_price,
                    trend_7d=excluded.trend_7d,
                    trend_30d=excluded.trend_30d,
                    trend_all_time=excluded.trend_all_time,
                    fair_market_value=excluded.fair_market_value,
                    confidence=excluded.confidence,
                    updated_at=excluded.updated_at
                """,
                (
                    stats.profile_name,
                    stats.normalized_product_name,
                    stats.sample_size,
                    stats.average_price,
                    stats.median_price,
                    stats.standard_deviation,
                    stats.lowest_price,
                    stats.highest_price,
                    stats.trend_7d,
                    stats.trend_30d,
                    stats.trend_all_time,
                    stats.fair_market_value,
                    stats.confidence,
                    self._now_provider().replace(microsecond=0).isoformat(),
                ),
            )
            connection.commit()
