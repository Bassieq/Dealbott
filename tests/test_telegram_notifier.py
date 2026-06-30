import pytest
import httpx

from dealbot.models.ad import Ad
from dealbot.profiles.models import Profile
from dealbot.services.deal_scorer import DealScore
from dealbot.services.telegram_notifier import TelegramNotifier
from dealbot.storage.database import DatabaseManager


class StubTransport:
    def __init__(self, *, fail_first: bool = False) -> None:
        self.fail_first = fail_first
        self.calls: list[dict[str, object]] = []
        self.attempts = 0

    async def post(
        self, url: str, json: dict[str, object], timeout: float = 10.0
    ) -> httpx.Response:
        self.calls.append({"url": url, "json": json, "timeout": timeout})
        self.attempts += 1
        if self.fail_first and self.attempts == 1:
            raise RuntimeError("temporary failure")
        request = httpx.Request("POST", url)
        return httpx.Response(200, request=request, json={"ok": True})


@pytest.mark.asyncio
async def test_notifier_sends_new_ads_when_score_meets_threshold(tmp_path, monkeypatch):
    monkeypatch.setenv("DEALBOT_TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("DEALBOT_TELEGRAM_CHAT_ID", "123")
    database_manager = DatabaseManager(db_path=tmp_path / "telegram.db")
    transport = StubTransport()
    notifier = TelegramNotifier(database_manager=database_manager, transport=transport)
    profile = Profile(
        name="alerts", enabled=True, minimum_deal_score=70, search_query="iphone"
    )
    ad = Ad(
        title="Great phone",
        url="https://example.com/1",
        price=100.0,
        description="Great condition",
    )
    score = DealScore(
        advertisement_id=ad.url, score=85, breakdown={"PriceScoreRule": 85}
    )

    sent = await notifier.notify(
        ad,
        profile,
        score,
        market_context={
            "location": "Amsterdam",
            "percentage_below_market": "10%",
            "first_image": "https://img.example/1.jpg",
        },
    )

    assert sent is True
    assert len(transport.calls) == 1


@pytest.mark.asyncio
async def test_notifier_skips_duplicates_and_low_scores(tmp_path, monkeypatch):
    monkeypatch.setenv("DEALBOT_TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("DEALBOT_TELEGRAM_CHAT_ID", "123")
    database_manager = DatabaseManager(db_path=tmp_path / "telegram.db")
    transport = StubTransport()
    notifier = TelegramNotifier(database_manager=database_manager, transport=transport)
    profile = Profile(
        name="alerts", enabled=True, minimum_deal_score=70, search_query="iphone"
    )
    ad = Ad(title="Phone", url="https://example.com/2", price=50.0)
    low_score = DealScore(
        advertisement_id=ad.url, score=60, breakdown={"PriceScoreRule": 60}
    )

    assert await notifier.notify(ad, profile, low_score) is False
    assert (
        await notifier.notify(
            ad,
            profile,
            DealScore(
                advertisement_id=ad.url, score=80, breakdown={"PriceScoreRule": 80}
            ),
        )
        is False
    )
