from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from dealbot.app import DealBotApp
from dealbot.core.config import Config
from dealbot.models.ad import Ad
from dealbot.models.search import Search
from dealbot.profiles.manager import ProfileManager
from dealbot.profiles.models import Profile
from dealbot.storage.database import DatabaseManager


class StubEngine:
    def __init__(self, mapping: dict[str, list[Ad]]) -> None:
        self.mapping = mapping
        self.calls: list[str] = []

    async def search(self, search: Search) -> list[Ad]:
        self.calls.append(search.query)
        return list(self.mapping.get(search.query, []))

    async def close(self) -> None:
        return None


class StubNotifier:
    def __init__(self) -> None:
        self.last_notification_reason = "below score threshold"
        self.bot_token = "stub"
        self.chat_id = "stub"

    async def notify(self, *args, **kwargs) -> bool:
        del args, kwargs
        return False

    async def close(self) -> None:
        return None


def _app(tmp_path: Path, engine: StubEngine) -> DealBotApp:
    Config._instance = None
    db_path = tmp_path / "multi-query.db"
    settings = Config(database_path=db_path)
    database = DatabaseManager(db_path=db_path)
    manager = ProfileManager(database_manager=database, profiles_dir=tmp_path / "profiles")
    return DealBotApp(
        settings=settings,
        profile_manager=manager,
        engine=engine,
        notifier=StubNotifier(),
    )


@pytest.mark.asyncio
async def test_execute_profile_queries_merges_duplicates_and_tracks_found_by(tmp_path: Path) -> None:
    ad1 = Ad(title="Piaggio Zip SP", url="https://example.com/1", price=1200.0)
    ad2 = Ad(title="Piaggio Zip Stage6", url="https://example.com/2", price=1400.0)
    ad3 = Ad(title="Piaggio Zip Malossi", url="https://example.com/3", price=1500.0)

    engine = StubEngine(
        {
            "zip sp": [ad1, ad2],
            "zip stage6": [ad1, ad3],
            "zip empty": [],
        }
    )
    app = _app(tmp_path, engine)

    profile = Profile(
        name="Piaggio Zip SP",
        query_groups={
            "performance": ["zip sp", "zip stage6"],
            "projects": ["zip empty", "zip sp"],
        },
        required_keywords=["zip"],
        minimum_price=300,
        maximum_price=6000,
    )

    result = await app._execute_profile_queries(profile, max_results=50)

    assert len(result["queries"]) == 3
    assert len(result["query_stats"]) == 3
    assert len(result["merged_ads"]) == 3
    assert result["duplicates_removed"] == 1
    assert result["group_stats"]["performance"]["queries"] == 2
    assert result["group_stats"]["projects"]["queries"] == 1
    assert result["group_stats"]["performance"]["ads_found"] == 4
    assert result["group_stats"]["performance"]["unique_ads"] == 3
    assert result["group_stats"]["performance"]["duplicates_removed"] == 1
    assert sorted(engine.calls) == ["zip empty", "zip sp", "zip stage6"]

    identity_ad1 = app._ad_identity(ad1)
    assert sorted(result["found_by_identity"][identity_ad1]) == ["zip sp", "zip stage6"]


@pytest.mark.asyncio
async def test_execute_profile_queries_handles_empty_query_collection(tmp_path: Path) -> None:
    engine = StubEngine({})
    app = _app(tmp_path, engine)
    profile = Profile(name="Leeg", queries=["   ", ""])  # pragma: no branch

    result = await app._execute_profile_queries(profile)

    assert result["queries"] == []
    assert result["query_stats"] == []
    assert result["merged_ads"] == []
    assert result["duplicates_removed"] == 0
    assert result["group_stats"] == {}
    assert engine.calls == []


@pytest.mark.asyncio
async def test_run_profile_job_persists_query_stats(tmp_path: Path) -> None:
    ad1 = Ad(title="Piaggio Zip SP", url="https://example.com/a1", price=1200.0)
    ad2 = Ad(title="Piaggio Zip project", url="https://example.com/a2", price=900.0)
    engine = StubEngine({"zip sp": [ad1], "zip project": [ad2]})
    app = _app(tmp_path, engine)

    profile = Profile(
        name="Piaggio Zip SP",
        queries=["zip sp", "zip project"],
        required_keywords=["zip"],
        include_keywords=["zip"],
        minimum_price=300,
        maximum_price=6000,
        telegram_enabled=False,
    )

    result = await app._run_profile_job(profile)

    assert result["queries"] == 2
    assert result["ads"] == 2

    with app.database.get_connection() as connection:
        rows = connection.execute(
            "SELECT profile_name, query, ads_found FROM profile_query_stats ORDER BY query"
        ).fetchall()

    assert [row[0] for row in rows] == ["Piaggio Zip SP", "Piaggio Zip SP"]
    assert [row[1] for row in rows] == ["zip project", "zip sp"]
    assert [row[2] for row in rows] == [1, 1]


@pytest.mark.asyncio
async def test_run_profile_job_logs_profile_and_query_statistics(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    engine = StubEngine({"zip sp": []})
    app = _app(tmp_path, engine)
    profile = Profile(name="Piaggio Zip SP", queries=["zip sp"], include_keywords=["zip"])

    with caplog.at_level(logging.INFO):
        await app._run_profile_job(profile)

    assert any("Running profile: name=Piaggio Zip SP" in message for message in caplog.messages)
    assert any("Query stats profile=Piaggio Zip SP" in message for message in caplog.messages)
    assert any("Profile summary: name=Piaggio Zip SP" in message for message in caplog.messages)


def test_profile_manager_loads_nested_profile_files(tmp_path: Path) -> None:
    database = DatabaseManager(db_path=tmp_path / "nested.db")
    profiles_dir = tmp_path / "profiles"
    scooters_dir = profiles_dir / "Scooters"
    scooters_dir.mkdir(parents=True, exist_ok=True)

    payload = {
        "name": "Piaggio Zip SP",
        "enabled": True,
        "priority": 0,
        "queries": ["piaggio zip", "zip sp"],
        "required_keywords": ["zip"],
        "minimum_price": 300,
        "maximum_price": 6000,
    }
    (scooters_dir / "Piaggio Zip SP.json").write_text(json.dumps(payload), encoding="utf-8")

    manager = ProfileManager(database_manager=database, profiles_dir=profiles_dir)
    active = manager.list_active()

    assert [profile.name for profile in active] == ["Piaggio Zip SP"]
    assert active[0].effective_queries() == ["piaggio zip", "zip sp"]
