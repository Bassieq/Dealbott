from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from dealbot.app import DealBotApp, main
from dealbot.core.config import Config
from dealbot.engines.marktplaats.engine import MarktplaatsEngine
from dealbot.models.ad import Ad
from dealbot.models.search import Search
from dealbot.profiles.manager import ProfileManager
from dealbot.profiles.models import Profile
from dealbot.services.telegram_notifier import TelegramNotifier
from dealbot.storage.database import DatabaseManager


def _reset_config_singleton() -> None:
    Config._instance = None


def test_profile_cli_create_list_enable_disable_delete(tmp_path: Path, capsys) -> None:
    _reset_config_singleton()
    db_path = tmp_path / "profiles-cli.db"
    Config(database_path=db_path)

    main(
        [
            "profile",
            "create",
            "phones",
            "--include-keyword",
            "iphone",
            "--exclude-keyword",
            "broken",
            "--exact-phrase",
            "iphone 14",
            "--category",
            "phones",
            "--condition",
            "used",
            "--postal-code",
            "1011AB",
            "--radius-km",
            "25",
            "--minimum-score",
            "82",
            "--cooldown-minutes",
            "15",
            "--ignore-without-images",
            "--ignore-without-price",
        ]
    )
    created_output = capsys.readouterr().out
    assert "Created profile: phones" in created_output

    main(["profile", "list"])
    list_output = capsys.readouterr().out
    assert "phones" in list_output

    main(["profile", "edit", "phones", "--minimum-score", "90"])
    edit_output = capsys.readouterr().out
    assert "Updated profile: phones" in edit_output

    main(["profile", "disable", "phones"])
    disable_output = capsys.readouterr().out
    assert "Disabled profile: phones" in disable_output

    main(["profile", "enable", "phones"])
    enable_output = capsys.readouterr().out
    assert "Enabled profile: phones" in enable_output

    main(["profile", "delete", "phones"])
    delete_output = capsys.readouterr().out
    assert "Deleted profile: phones" in delete_output


def test_profile_cli_test_prints_production_counters(capsys, monkeypatch) -> None:
    async def fake_profile_test(self, profile_name: str):
        assert profile_name == "phones"
        return {
            "search_duration_seconds": 1.234,
            "ads_found": 10,
            "new_ads": 4,
            "duplicates": 3,
            "filtered": 2,
            "ads_after_filters": 8,
            "ads_would_notify": 5,
        }

    monkeypatch.setattr(DealBotApp, "profile_test", fake_profile_test)
    main(["profile", "test", "phones"])

    output = capsys.readouterr().out
    assert "Search duration:" in output
    assert "Advertisements found:" in output
    assert "New advertisements:" in output
    assert "Duplicates:" in output
    assert "Filtered:" in output
    assert "Notifications:" in output


class StubEngine(MarktplaatsEngine):
    async def search(self, search: Search) -> list[Ad]:
        del search
        return [
            Ad(
                title="Apple iPhone 14 Pro",
                url="https://example.com/1",
                price=750.0,
                image="https://example.com/1.jpg",
                seller="shop-a",
            ),
            Ad(
                title="Broken iPhone 14",
                url="https://example.com/2",
                price=300.0,
                seller="shop-b",
            ),
            Ad(
                title="Apple iPhone 14 Pro",
                url="https://example.com/3",
                price=None,
                image="https://example.com/3.jpg",
                seller="shop-a",
            ),
        ]

    async def close(self) -> None:
        return None


class StubTransport:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def post(
        self, url: str, json: dict[str, object], timeout: float = 10.0
    ) -> httpx.Response:
        self.calls.append({"url": url, "json": json, "timeout": timeout})
        request = httpx.Request("POST", url)
        return httpx.Response(200, request=request, json={"ok": True})


@pytest.mark.asyncio
async def test_profile_test_reports_filtered_and_notification_candidates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _reset_config_singleton()
    db_path = tmp_path / "profile-test.db"
    settings = Config(database_path=db_path)
    database = DatabaseManager(db_path=db_path)
    manager = ProfileManager(database)
    manager.save(
        Profile(
            name="phones",
            include_keywords=["iphone"],
            exclude_keywords=["broken"],
            exact_phrases=["iphone 14"],
            ignore_without_images=True,
            ignore_without_price=True,
            minimum_score=60,
            telegram_enabled=True,
        )
    )

    monkeypatch.setenv("DEALBOT_TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("DEALBOT_TELEGRAM_CHAT_ID", "123")
    transport = StubTransport()
    notifier = TelegramNotifier(
        config=settings,
        transport=transport,
        database_manager=database,
    )

    app = DealBotApp(
        settings=settings,
        profile_manager=manager,
        engine=StubEngine(),
        notifier=notifier,
    )
    result = await app.profile_test("phones")

    assert result["ads_found"] == 3
    assert result["ads_after_filters"] == 1
    assert result["ads_would_notify"] == 1
    assert len(transport.calls) == 1
