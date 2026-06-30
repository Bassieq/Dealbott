from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class Profile:
    name: str
    enabled: bool = True
    engine: str = "marktplaats"
    search_query: str = ""
    search_keywords: list[str] = field(default_factory=list)
    include_keywords: list[str] = field(default_factory=list)
    exclude_keywords: list[str] = field(default_factory=list)
    exact_phrases: list[str] = field(default_factory=list)
    category: str | None = None
    condition: str | None = None
    location: str | None = None
    postal_code: str | None = None
    radius_km: int | None = None
    minimum_deal_score: int = 70
    minimum_score: int | None = None
    telegram_enabled: bool = True
    notification_cooldown_minutes: int = 0
    minimum_price: float | None = None
    maximum_price: float | None = None
    price_min: float | None = None
    price_max: float | None = None
    ignore_older_than_hours: int | None = None
    ignore_sellers_with_less_than_ads: int | None = None
    ignore_without_images: bool = False
    ignore_without_price: bool = False
    allowed_locations: list[str] = field(default_factory=list)
    notification_targets: list[str] = field(default_factory=list)
    polling_interval: int = 300
    maximum_advertisement_age: int = 14
    custom_tags: list[str] = field(default_factory=list)

    def effective_query(self) -> str:
        if self.search_query.strip():
            return self.search_query.strip()
        terms: list[str] = []
        terms.extend(self.include_keywords)
        terms.extend([f'"{phrase}"' for phrase in self.exact_phrases if phrase.strip()])
        return " ".join([term.strip() for term in terms if term.strip()]).strip()

    def effective_minimum_score(self) -> int:
        if self.minimum_score is not None:
            return self.minimum_score
        return self.minimum_deal_score

    def to_dict(self) -> dict[str, Any]:
        location = self.location
        if location is None and self.allowed_locations:
            location = self.allowed_locations[0]

        minimum_score = self.effective_minimum_score()
        price_min = self.price_min if self.price_min is not None else self.minimum_price
        price_max = self.price_max if self.price_max is not None else self.maximum_price

        include_keywords = list(self.include_keywords)
        if not include_keywords and self.search_keywords:
            include_keywords = list(self.search_keywords)

        return {
            "name": self.name,
            "enabled": self.enabled,
            "engine": self.engine,
            "search_query": self.effective_query(),
            "search_keywords": self.search_keywords,
            "include_keywords": include_keywords,
            "exclude_keywords": self.exclude_keywords,
            "exact_phrases": self.exact_phrases,
            "category": self.category,
            "condition": self.condition,
            "location": location,
            "postal_code": self.postal_code,
            "radius_km": self.radius_km,
            "minimum_deal_score": minimum_score,
            "minimum_score": minimum_score,
            "telegram_enabled": self.telegram_enabled,
            "notification_cooldown_minutes": self.notification_cooldown_minutes,
            "minimum_price": price_min,
            "maximum_price": price_max,
            "price_min": price_min,
            "price_max": price_max,
            "ignore_older_than_hours": self.ignore_older_than_hours,
            "ignore_sellers_with_less_than_ads": self.ignore_sellers_with_less_than_ads,
            "ignore_without_images": self.ignore_without_images,
            "ignore_without_price": self.ignore_without_price,
            "allowed_locations": self.allowed_locations,
            "notification_targets": self.notification_targets,
            "polling_interval": self.polling_interval,
            "maximum_advertisement_age": self.maximum_advertisement_age,
            "custom_tags": self.custom_tags,
        }
