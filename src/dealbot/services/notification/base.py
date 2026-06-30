from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum


class NotificationPriority(str, Enum):
    LOW = "LOW"
    NORMAL = "NORMAL"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


@dataclass(slots=True)
class Notification:
    title: str
    price: float | None
    score: int
    average_market_price: float | None
    percent_below_market: float | None
    link: str
    priority: NotificationPriority = NotificationPriority.NORMAL


class BaseNotifier(ABC):
    name: str = "base"

    @abstractmethod
    async def send(self, notification: Notification) -> None:
        raise NotImplementedError
