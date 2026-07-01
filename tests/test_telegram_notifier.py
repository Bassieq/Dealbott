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
    assert "📢 Nieuwe advertentie" in text
    assert "Titel:\nPiaggio Zip SP 70cc" in text
    assert "Prijs:\n€1.250" in text
    assert "Locatie:\nRotterdam" in text
    assert "🧠 Analyse" in text
    assert "• Scooter: Piaggio Zip SP" in text
    assert "🛵 Scooter\nPiaggio Zip SP" in text
    assert "⚙️ Motorblok" in text
    assert "• Motorblok: Piaggio" in text
    assert "• Cilinderinhoud: 70cc" in text
    assert "📦 Setup" in text
    assert "• Waarschijnlijke setup: 70cc Sport" in text
    assert "• Build class: Sportsetup" in text
    assert "• Herkende build: Complete sportsetup" in text
    assert "🏷 Merken" in text
    assert "🔩 Onderdelen" in text
    assert "🔧 Revisie" in text
    assert "• Revisiestatus: Complete revisie" in text
    assert "🛠 Onderhoud" in text
    assert "🔍 Technische beoordeling" in text
    assert "• Onderdelen lijken goed op elkaar afgestemd." in text
    assert "📋 Controlepunten" in text
    assert "• Vraag wanneer de zuiger vervangen is." in text
    assert "• Controleer compressie." in text
    assert "🧠 Technische conclusie" in text
    assert "• Waarschijnlijk een nette sportsetup." in text
    assert "• Geschikt voor straatgebruik." in text
    assert "Malossi" in text
    assert "• Sport cilinder" in text
    assert "• Multivar" in text
    assert "• Delta Clutch" in text
    assert "• Malossi Sport" in text
    assert "• Yasuni R" in text
    assert "• PWK21" in text
    assert "• Volledig gereviseerd" in text
    assert "• Nieuwe lagers" in text
    assert "• Nieuwe remmen" in text
    assert "⚠️ Schade" in text
    assert "Motorisch" in text
    assert "• Loopt niet" in text
    assert "Optisch" in text
    assert "• Kappenschade" in text
    assert "Papieren" in text
    assert "• Geen kenteken" in text
    assert "🚀 Prestaties" in text
    assert "• Topsnelheid 110 km/u" in text
    assert "• Rollerbank aanwezig" in text
    assert "❗ Opmerkingen" in text
    assert "• Verkoopreden: Rijbewijs" in text
    assert "📖 Omschrijving" in text
    assert "🔗 Link" in text
    assert "⭐ Deal score" not in text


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
    assert "Prijs:\nOnbekend" in text
    assert "Locatie:\nOnbekend" in text
    assert "🛵 Scooter\nPiaggio Zip" in text
