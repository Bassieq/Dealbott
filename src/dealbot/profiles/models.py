from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class Profile:
    name: str
    source: str = "database"
    enabled: bool = True
    engine: str = "marktplaats"
    priority: int = 0
    vehicle_brands: list[str] = field(default_factory=list)
    vehicle_models: list[str] = field(default_factory=list)
    engine_types: list[str] = field(default_factory=list)
    search_query: str = ""
    queries: list[str] = field(default_factory=list)
    search_keywords: list[str] = field(default_factory=list)
    include_keywords: list[str] = field(default_factory=list)
    exclude_keywords: list[str] = field(default_factory=list)
    exact_phrases: list[str] = field(default_factory=list)
    required_keywords: list[str] = field(default_factory=list)
    optional_keywords: list[str] = field(default_factory=list)
    required_parts: list[str] = field(default_factory=list)
    required_models: list[str] = field(default_factory=list)
    required_brands: list[str] = field(default_factory=list)
    category: str | None = None
    categories: list[str] = field(default_factory=list)
    condition: str | None = None
    minimum_year: int | None = None
    maximum_year: int | None = None
    minimum_cc: int | None = None
    maximum_cc: int | None = None
    query_groups: dict[str, list[str]] = field(default_factory=dict)
    keyword_groups: dict[str, list[str]] = field(default_factory=dict)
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
        queries = self.effective_queries()
        if queries:
            return queries[0]
        return ""

    def effective_queries(self) -> list[str]:
        grouped = self.effective_query_groups()
        queries: list[str] = []
        for values in grouped.values():
            queries.extend(values)

        deduped = self._dedupe_queries(queries)
        if deduped:
            return deduped

        terms: list[str] = []
        terms.extend(self.include_keywords)
        terms.extend([f'"{phrase}"' for phrase in self.exact_phrases if phrase.strip()])
        return self._dedupe_queries(terms)

    def effective_query_groups(self) -> dict[str, list[str]]:
        groups: dict[str, list[str]] = {}

        for group_name, values in self.query_groups.items():
            if not isinstance(values, list):
                continue
            normalized_name = str(group_name).strip()
            if not normalized_name:
                continue
            groups.setdefault(normalized_name, [])
            groups[normalized_name].extend(
                self._dedupe_queries([
                    value for value in values if isinstance(value, str)
                ])
            )

        for group_name, values in self.keyword_groups.items():
            if not isinstance(values, list):
                continue
            normalized_name = str(group_name).strip()
            if not normalized_name:
                continue
            groups.setdefault(normalized_name, [])
            groups[normalized_name].extend(
                self._dedupe_queries([
                    value for value in values if isinstance(value, str)
                ])
            )

        if self.queries:
            groups.setdefault("general", [])
            groups["general"].extend(self._dedupe_queries(self.queries))

        single = self.search_query.strip()
        if single:
            groups.setdefault("general", [])
            groups["general"].append(single)

        normalized: dict[str, list[str]] = {}
        for group_name, values in groups.items():
            deduped = self._dedupe_queries(values)
            if deduped:
                normalized[group_name] = deduped
        return normalized

    def _queries_from_groups(self, group_source: dict[str, list[str]]) -> list[str]:
        if not group_source:
            return []

        generated: list[str] = []
        for group_name, values in group_source.items():
            del group_name
            if not isinstance(values, list):
                continue
            for value in values:
                if not isinstance(value, str):
                    continue
                clean = value.strip()
                if clean:
                    generated.append(clean)

        return generated

    def _dedupe_queries(self, queries: list[str]) -> list[str]:
        deduped: list[str] = []
        seen: set[str] = set()
        for query in queries:
            clean = " ".join(query.split()).strip()
            if not clean:
                continue
            marker = clean.lower()
            if marker in seen:
                continue
            seen.add(marker)
            deduped.append(clean)
        return deduped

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

        categories = [item.strip() for item in self.categories if item.strip()]
        if not categories and self.category:
            categories = [self.category]

        query_groups = {
            key: [entry for entry in values if str(entry).strip()]
            for key, values in self.query_groups.items()
            if isinstance(values, list)
        }
        keyword_groups = {
            key: [entry for entry in values if str(entry).strip()]
            for key, values in self.keyword_groups.items()
            if isinstance(values, list)
        }
        if not query_groups and keyword_groups:
            query_groups = keyword_groups
        if not keyword_groups and query_groups:
            keyword_groups = query_groups

        return {
            "name": self.name,
            "enabled": self.enabled,
            "engine": self.engine,
            "priority": self.priority,
            "vehicle_brands": self.vehicle_brands,
            "vehicle_models": self.vehicle_models,
            "engine_types": self.engine_types,
            "search_query": self.effective_query(),
            "queries": self.effective_queries(),
            "search_keywords": self.search_keywords,
            "include_keywords": include_keywords,
            "exclude_keywords": self.exclude_keywords,
            "exact_phrases": self.exact_phrases,
            "required_keywords": self.required_keywords,
            "optional_keywords": self.optional_keywords,
            "required_parts": self.required_parts,
            "required_models": self.required_models,
            "required_brands": self.required_brands,
            "category": self.category,
            "categories": categories,
            "condition": self.condition,
            "minimum_year": self.minimum_year,
            "maximum_year": self.maximum_year,
            "minimum_cc": self.minimum_cc,
            "maximum_cc": self.maximum_cc,
            "query_groups": query_groups,
            "keyword_groups": keyword_groups,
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
