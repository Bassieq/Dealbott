from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class Profile:
    name: str
    enabled: bool = True
    engine: str = "marktplaats"
    search_query: str = ""
    minimum_deal_score: int = 70
    minimum_price: float | None = None
    maximum_price: float | None = None
    allowed_locations: list[str] = field(default_factory=list)
    notification_targets: list[str] = field(default_factory=list)
    polling_interval: int = 300
    maximum_advertisement_age: int = 14
    custom_tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "enabled": self.enabled,
            "engine": self.engine,
            "search_query": self.search_query,
            "minimum_deal_score": self.minimum_deal_score,
            "minimum_price": self.minimum_price,
            "maximum_price": self.maximum_price,
            "allowed_locations": self.allowed_locations,
            "notification_targets": self.notification_targets,
            "polling_interval": self.polling_interval,
            "maximum_advertisement_age": self.maximum_advertisement_age,
            "custom_tags": self.custom_tags,
        }
