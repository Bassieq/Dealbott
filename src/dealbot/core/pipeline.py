from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Protocol

from ..models.ad import Ad
from ..services.deal_scorer import DealScorer
from ..services.market_analyzer import MarketAnalyzer, MarketStats


class Stage(Protocol):
    async def process(self, context: dict[str, Any]) -> dict[str, Any]: ...


class BaseStage(ABC):
    @abstractmethod
    async def process(self, context: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError


class ProcessingPipeline:
    def __init__(self, stages: list[Stage]) -> None:
        self._stages = stages

    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        current_context = dict(context)
        for stage in self._stages:
            current_context = await stage.process(current_context)
        return current_context


class FetchAdsStage(BaseStage):
    def __init__(self, fetcher: Any) -> None:
        self._fetcher = fetcher

    async def process(self, context: dict[str, Any]) -> dict[str, Any]:
        ads = await self._fetcher.fetch_ads(context.get("query"))
        context["ads"] = ads
        return context


class StoreAdsStage(BaseStage):
    async def process(self, context: dict[str, Any]) -> dict[str, Any]:
        context["stored_ads"] = list(context.get("ads", []))
        return context


class AnalyzeMarketStage(BaseStage):
    def __init__(self, analyzer: MarketAnalyzer | None = None) -> None:
        self._analyzer = analyzer or MarketAnalyzer()

    async def process(self, context: dict[str, Any]) -> dict[str, Any]:
        ads = list(context.get("ads", []))
        query = str(context.get("query", ""))
        stats = await self._analyzer.analyze_query(
            query, [ad for ad in ads if isinstance(ad, Ad)]
        )
        context["market_stats"] = stats
        return context


class ScoreAdsStage(BaseStage):
    def __init__(self, scorer: DealScorer | None = None) -> None:
        self._scorer = scorer or DealScorer()

    async def process(self, context: dict[str, Any]) -> dict[str, Any]:
        ads = [ad for ad in context.get("ads", []) if isinstance(ad, Ad)]
        stats = context.get("market_stats")
        scored_ads: list[tuple[Ad, int]] = []
        for ad in ads:
            context_payload: dict[str, Any] = {}
            if isinstance(stats, MarketStats):
                context_payload = {
                    "similar_prices": (
                        [stats.average_price] if stats.average_price is not None else []
                    ),
                    "price_drop_detected": stats.price_drop_detected,
                    "cheap_ads": stats.cheap_ads or [],
                }
            score = self._scorer.score_ad(ad, context_payload)
            self._scorer.persist_score(score)
            scored_ads.append((ad, score.score))
        context["scored_ads"] = scored_ads
        return context


class QueueNotificationsStage(BaseStage):
    async def process(self, context: dict[str, Any]) -> dict[str, Any]:
        scored_ads = context.get("scored_ads", [])
        notifications: list[dict[str, Any]] = []
        for ad, score in scored_ads:
            if isinstance(ad, Ad):
                notifications.append({"title": ad.title, "url": ad.url, "score": score})
        context["notifications"] = notifications
        return context
