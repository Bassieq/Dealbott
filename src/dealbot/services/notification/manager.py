from __future__ import annotations

from dataclasses import dataclass
from ...models.ad import Ad
from ...services.deal_scorer import DealScore
from .base import BaseNotifier, Notification, NotificationPriority


@dataclass(slots=True)
class NotificationConfig:
    minimum_score: int = 70
    default_priority: NotificationPriority = NotificationPriority.NORMAL
    enabled_notifiers: tuple[str, ...] = ("console",)


class NotificationManager:
    def __init__(
        self,
        config: NotificationConfig | None = None,
        notifiers: list[BaseNotifier] | None = None,
    ) -> None:
        self._config = config or NotificationConfig()
        self._notifiers = notifiers or []

    def register(self, notifier: BaseNotifier) -> None:
        self._notifiers.append(notifier)

    async def notify(
        self, ad: Ad, score: DealScore, average_market_price: float | None = None
    ) -> list[Notification]:
        if score.score < self._config.minimum_score:
            return []

        percent_below_market = None
        if average_market_price is not None and average_market_price:
            percent_below_market = (
                ((average_market_price - float(ad.price or 0)) / average_market_price)
                * 100
                if ad.price is not None
                else None
            )

        notification = Notification(
            title=ad.title,
            price=ad.price,
            score=score.score,
            average_market_price=average_market_price,
            percent_below_market=percent_below_market,
            link=ad.url,
            priority=self._config.default_priority,
        )
        sent_notifications: list[Notification] = []
        for notifier in self._notifiers:
            if notifier.name not in self._config.enabled_notifiers:
                continue
            await notifier.send(notification)
            sent_notifications.append(notification)
        return sent_notifications
