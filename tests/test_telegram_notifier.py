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
        name="alerts", enabled=True, minimum_deal_score=70, search_query="piaggio zip sp"
    )
    ad = Ad(
        title="Piaggio Zip SP",
        url="https://example.com/1",
        price=950.0,
        description="Gereviseerd, Malossi Sport en Yasuni R",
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
async def test_notifier_logs_duplicate_skip_reason(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("DEALBOT_TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("DEALBOT_TELEGRAM_CHAT_ID", "123")
    database_manager = DatabaseManager(db_path=tmp_path / "telegram.db")
    transport = StubTransport()
    notifier = TelegramNotifier(database_manager=database_manager, transport=transport)
    profile = Profile(
        name="alerts", enabled=True, minimum_deal_score=70, search_query="piaggio zip sp"
    )
    ad = Ad(
        title="Piaggio Zip SP",
        url="https://example.com/dup-1",
        price=950.0,
    )
    score = DealScore(advertisement_id=ad.url, score=90, breakdown={})

    with caplog.at_level("INFO"):
        assert await notifier.notify(ad, profile, score) is True
        assert await notifier.notify(ad, profile, score) is False

    assert notifier.last_notification_reason == "duplicate"
    assert any("Already notified: NO" in record.message for record in caplog.records)
    assert any("Already notified: YES" in record.message for record in caplog.records)
    assert any("FINAL RESULT:" in record.message for record in caplog.records)
    assert any("SKIPPED" in record.message for record in caplog.records)


@pytest.mark.asyncio
async def test_notifier_skips_duplicates_and_low_scores(tmp_path, monkeypatch):
    monkeypatch.setenv("DEALBOT_TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("DEALBOT_TELEGRAM_CHAT_ID", "123")
    database_manager = DatabaseManager(db_path=tmp_path / "telegram.db")
    transport = StubTransport()
    notifier = TelegramNotifier(database_manager=database_manager, transport=transport)
    profile = Profile(
        name="alerts", enabled=True, minimum_deal_score=70, search_query="piaggio zip sp"
    )
    ad = Ad(title="Piaggio Zip", url="https://example.com/2", price=50.0)
    low_score = DealScore(
        advertisement_id=ad.url, score=60, breakdown={"PriceScoreRule": 60}
    )

    assert await notifier.notify(ad, profile, low_score) is False
    assert notifier.last_notification_reason == "below score threshold"
    assert (
        await notifier.notify(
            ad,
            profile,
            DealScore(
                advertisement_id=ad.url, score=80, breakdown={"PriceScoreRule": 80}
            ),
        )
        is True
    )
    assert notifier.last_notification_reason == "sent"


@pytest.mark.asyncio
async def test_notifier_retries_after_transport_error_without_false_duplicate(
    tmp_path, monkeypatch
):
    class FlakyTransport:
        def __init__(self) -> None:
            self.calls = 0

        async def post(
            self, url: str, json: dict[str, object], timeout: float = 10.0
        ) -> httpx.Response:
            self.calls += 1
            request = httpx.Request("POST", url)
            if self.calls == 1:
                raise RuntimeError("temporary transport failure")
            return httpx.Response(200, request=request, json={"ok": True})

    monkeypatch.setenv("DEALBOT_TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("DEALBOT_TELEGRAM_CHAT_ID", "123")

    transport = FlakyTransport()
    notifier = TelegramNotifier(
        database_manager=DatabaseManager(db_path=tmp_path / "telegram.db"),
        transport=transport,
    )
    profile = Profile(
        name="alerts", enabled=True, minimum_deal_score=70, search_query="piaggio zip sp"
    )
    ad = Ad(title="Piaggio Zip", url="https://example.com/5", price=50.0)
    score = DealScore(advertisement_id=ad.url, score=90, breakdown={"PriceScoreRule": 90})

    first = await notifier.notify(ad, profile, score)
    second = await notifier.notify(ad, profile, score)

    assert first is False
    assert second is True
    assert transport.calls == 2


@pytest.mark.asyncio
async def test_notifier_reports_missing_configuration_reason(tmp_path, monkeypatch):
    monkeypatch.delenv("DEALBOT_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("DEALBOT_TELEGRAM_CHAT_ID", raising=False)

    notifier = TelegramNotifier(database_manager=DatabaseManager(db_path=tmp_path / "telegram.db"))
    profile = Profile(name="alerts", enabled=True, minimum_deal_score=70, search_query="piaggio zip sp")
    ad = Ad(title="Piaggio Zip", url="https://example.com/3", price=50.0)
    score = DealScore(advertisement_id=ad.url, score=95, breakdown={"PriceScoreRule": 95})

    sent = await notifier.notify(ad, profile, score)

    assert sent is False
    assert notifier.last_notification_reason == "missing configuration"


@pytest.mark.asyncio
async def test_notifier_reports_transport_error_reason(tmp_path, monkeypatch):
    class FailingTransport:
        async def post(self, url: str, json: dict[str, object], timeout: float = 10.0):
            del url, json, timeout
            raise RuntimeError("boom")

    monkeypatch.setenv("DEALBOT_TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("DEALBOT_TELEGRAM_CHAT_ID", "123")

    notifier = TelegramNotifier(
        database_manager=DatabaseManager(db_path=tmp_path / "telegram.db"),
        transport=FailingTransport(),
    )
    profile = Profile(name="alerts", enabled=True, minimum_deal_score=70, search_query="piaggio zip sp")
    ad = Ad(title="Piaggio Zip", url="https://example.com/4", price=50.0)
    score = DealScore(advertisement_id=ad.url, score=95, breakdown={"PriceScoreRule": 95})

    sent = await notifier.notify(ad, profile, score)

    assert sent is False
    assert notifier.last_notification_reason == "transport error"


@pytest.mark.asyncio
async def test_notifier_message_contains_analyzer_sections_and_formats(tmp_path, monkeypatch):
    monkeypatch.setenv("DEALBOT_TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("DEALBOT_TELEGRAM_CHAT_ID", "123")
    database_manager = DatabaseManager(db_path=tmp_path / "telegram.db")
    transport = StubTransport()
    notifier = TelegramNotifier(database_manager=database_manager, transport=transport)
    profile = Profile(
        name="alerts", enabled=True, minimum_deal_score=70, search_query="piaggio zip sp"
    )
    ad = Ad(
        title="Piaggio Zip SP 70cc",
        url="https://example.com/zip",
        price=1250.0,
        description=(
            "Piaggio blok. Volledig gereviseerd, nieuwe lagers en nieuwe keerringen. "
            "PWK21, Malossi Sport, Malossi Multivar, Malossi Delta Clutch, Yasuni R. "
            "Loopt niet, kappenschade en geen kenteken. "
            "110 km/u GPS en 18pk rollerbank. Nieuwe remmen. Verkoop wegens rijbewijs."
        ),
    )
    score = DealScore(
        advertisement_id=ad.url, score=90, breakdown={"PriceScoreRule": 90}
    )

    sent = await notifier.notify(ad, profile, score, market_context={"location": "Rotterdam"})

    assert sent is True
    assert len(transport.calls) == 1
    payload = transport.calls[0]["json"]
    text = str(payload["text"])
    assert "🛵 Scooter Piaggio Zip SP 70cc" in text
    assert "💰 Prijs €1.250" in text
    assert "📍 Locatie Rotterdam" in text
    assert "🕒 Geplaatst Onbekend" in text
    assert "🔩 Onderdelen" in text
    assert "- Malossi Sport [Sport]" in text
    assert "- Yasuni R [Sport]" in text
    assert "- PWK [Sport]" in text
    assert "🔧 Onderhoud" in text
    assert "- gereviseerd" in text
    assert "- nieuwe lagers" in text
    assert "⚠️ Problemen" in text
    assert "- loopt niet" in text
    assert "- geen kenteken" in text
    assert "🧩 Ontbrekende info" in text
    assert "📝 Samenvatting" in text
    assert "- Onderdelen:" in text
    assert "- Onderhoud:" in text
    assert "- Problemen:" in text
    assert "- Ontbrekende info:" in text
    assert "🔗 https://example.com/zip" in text
    assert "deal score" not in text.lower()


@pytest.mark.asyncio
async def test_notifier_message_uses_safe_fallbacks_for_unknown_values(tmp_path, monkeypatch):
    monkeypatch.setenv("DEALBOT_TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("DEALBOT_TELEGRAM_CHAT_ID", "123")
    database_manager = DatabaseManager(db_path=tmp_path / "telegram.db")
    transport = StubTransport()
    notifier = TelegramNotifier(database_manager=database_manager, transport=transport)
    profile = Profile(name="alerts", enabled=True, minimum_deal_score=70, search_query="zip")
    ad = Ad(
        title="Piaggio Zip",
        url="https://example.com/zip-unknown",
        description="",
    )
    score = DealScore(advertisement_id=ad.url, score=90, breakdown={"PriceScoreRule": 90})

    sent = await notifier.notify(ad, profile, score, market_context={})

    assert sent is True
    text = str(transport.calls[0]["json"]["text"])
    assert "💰 Prijs Onbekend" in text
    assert "📍 Locatie Onbekend" in text
    assert "🛵 Scooter Piaggio Zip" in text
    assert "────────────" in text
