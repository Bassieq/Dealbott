import pytest

from dealbot.models.ad import Ad
from dealbot.services.deal_scorer import DealScore
from dealbot.services.notification import (
    ConsoleNotifier,
    NotificationConfig,
    NotificationManager,
)


from dealbot.services.notification.base import BaseNotifier, Notification


class RecordingNotifier(BaseNotifier):
    name = "recording"

    def __init__(self) -> None:
        self.sent: list[Notification] = []

    async def send(self, notification: Notification) -> None:
        self.sent.append(notification)


@pytest.mark.asyncio
async def test_notification_manager_filters_by_minimum_score() -> None:
    notifier = RecordingNotifier()
    manager = NotificationManager(
        config=NotificationConfig(minimum_score=80), notifiers=[notifier]
    )
    ad = Ad(title="Cheap phone", url="https://example.com/1", price=50.0)
    score = DealScore(advertisement_id=ad.url, score=70, breakdown={})

    notifications = await manager.notify(ad, score, average_market_price=100.0)

    assert notifications == []
    assert notifier.sent == []


@pytest.mark.asyncio
async def test_notification_manager_builds_message_and_uses_console() -> None:
    notifier = ConsoleNotifier()
    manager = NotificationManager(
        config=NotificationConfig(minimum_score=60, enabled_notifiers=("console",)),
        notifiers=[notifier],
    )
    ad = Ad(title="Great phone", url="https://example.com/2", price=80.0)
    score = DealScore(advertisement_id=ad.url, score=85, breakdown={})

    notifications = await manager.notify(ad, score, average_market_price=100.0)

    assert len(notifications) == 1
    assert notifications[0].title == "Great phone"
    assert notifications[0].price == 80.0
    assert notifications[0].score == 85
    assert notifications[0].average_market_price == 100.0
    assert notifications[0].percent_below_market == 20.0
    assert notifications[0].link == "https://example.com/2"
