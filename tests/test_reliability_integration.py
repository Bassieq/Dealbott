from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import httpx
import pytest

from dealbot.engines.marktplaats.http_client import AsyncHttpClient
from dealbot.models.ad import Ad
from dealbot.profiles.manager import ProfileManager
from dealbot.profiles.models import Profile
from dealbot.services.deal_scorer import DealScore
from dealbot.services.scheduler import Scheduler
from dealbot.services.telegram_notifier import TelegramNotifier
from dealbot.storage.database import DatabaseManager


class SequencedHttpxClient:
    def __init__(self, sequence: list[object]) -> None:
        self.sequence = sequence
        self.calls = 0

    async def get(
        self, url: str, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        del headers
        self.calls += 1
        if not self.sequence:
            request = httpx.Request("GET", url)
            return httpx.Response(200, request=request, text="ok")
        item = self.sequence.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, httpx.Response):
            return item
        request = httpx.Request("GET", url)
        return httpx.Response(200, request=request, text=str(item))

    async def aclose(self) -> None:
        return None


class StubTelegramTransport:
    def __init__(self) -> None:
        self.calls = 0

    async def post(
        self, url: str, json: dict[str, object], timeout: float = 10.0
    ) -> httpx.Response:
        del json, timeout
        self.calls += 1
        request = httpx.Request("POST", url)
        return httpx.Response(200, request=request, json={"ok": True})


class StubJobRunner:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def __call__(self, profile: Profile) -> dict[str, str]:
        self.calls.append(profile.name)
        await asyncio.sleep(0.01)
        return {"profile": profile.name, "status": "ok"}


@pytest.mark.asyncio
async def test_integration_recovers_from_network_failures_and_timeouts():
    request = httpx.Request("GET", "https://example.com/data")
    sequence = [
        httpx.ConnectError("network down", request=request),
        httpx.ReadTimeout("timeout", request=request),
        httpx.Response(200, request=request, text="healthy"),
    ]
    transport = SequencedHttpxClient(sequence)
    client = AsyncHttpClient(
        timeout=0.1,
        rate_limit_delay=0.0,
        retry_attempts=4,
        backoff_base_seconds=0.01,
        backoff_max_seconds=0.05,
        client=transport,
    )

    text = await client.get_text("https://example.com/data")

    assert text == "healthy"
    assert transport.calls == 3


@pytest.mark.asyncio
async def test_integration_recovers_from_website_errors():
    request = httpx.Request("GET", "https://example.com/page")
    sequence = [
        httpx.Response(500, request=request, text="server error"),
        httpx.Response(503, request=request, text="temporarily unavailable"),
        httpx.Response(200, request=request, text="ok"),
    ]
    transport = SequencedHttpxClient(sequence)
    client = AsyncHttpClient(
        timeout=0.1,
        rate_limit_delay=0.0,
        retry_attempts=4,
        backoff_base_seconds=0.01,
        backoff_max_seconds=0.05,
        client=transport,
    )

    text = await client.get_text("https://example.com/page")

    assert text == "ok"
    assert transport.calls == 3


@pytest.mark.asyncio
async def test_integration_watchdog_restarts_failed_profile_worker(tmp_path):
    db = DatabaseManager(db_path=tmp_path / "watchdog.db")
    manager = ProfileManager(database_manager=db)
    manager.save(Profile(name="alpha", search_query="phone", polling_interval=1))
    runner = StubJobRunner()
    scheduler = Scheduler(
        profile_manager=manager,
        job_runner=runner,
        watchdog_interval=0.05,
    )

    await scheduler.start()
    await asyncio.sleep(0.05)
    scheduler._tasks["alpha"].cancel()
    await asyncio.sleep(0.2)
    health = scheduler.health()
    await scheduler.stop()

    worker = next(item for item in health["workers"] if item["profile"] == "alpha")
    assert worker["restart_count"] >= 1


@pytest.mark.asyncio
async def test_integration_scheduler_resumes_after_restart(tmp_path):
    db = DatabaseManager(db_path=tmp_path / "resume.db")
    manager = ProfileManager(database_manager=db)
    manager.save(Profile(name="resumable", search_query="camera", polling_interval=1))

    with db.get_connection() as connection:
        connection.execute(
            """
            INSERT INTO scheduler_workers(
                profile_name, status, restart_count, last_error, last_started_at,
                last_heartbeat_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "resumable",
                "running",
                0,
                None,
                datetime.now(UTC).isoformat(),
                datetime.now(UTC).isoformat(),
                datetime.now(UTC).isoformat(),
            ),
        )
        connection.commit()

    runner = StubJobRunner()
    scheduler = Scheduler(
        profile_manager=manager,
        job_runner=runner,
        watchdog_interval=0.05,
    )

    await scheduler.start()
    await asyncio.sleep(0.1)
    health = scheduler.health()
    await scheduler.stop()

    worker = next(item for item in health["workers"] if item["profile"] == "resumable")
    assert worker["status"] in {"running", "idle", "restarting"}


@pytest.mark.asyncio
async def test_integration_duplicate_advertisements_are_blocked_and_logged(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("DEALBOT_TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("DEALBOT_TELEGRAM_CHAT_ID", "123")

    db = DatabaseManager(db_path=tmp_path / "duplicates.db")
    notifier = TelegramNotifier(
        database_manager=db,
        transport=StubTelegramTransport(),
    )
    profile = Profile(name="alerts", search_query="iphone", minimum_deal_score=70)
    ad = Ad(title="iPhone", url="https://example.com/ad-1", price=100)
    score = DealScore(advertisement_id=ad.url, score=90, breakdown={})

    first = await notifier.notify(ad, profile, score)
    second = await notifier.notify(ad, profile, score)

    assert first is True
    assert second is False
    with db.get_connection() as connection:
        rows = connection.execute(
            "SELECT status FROM notification_history WHERE profile_name = ? ORDER BY id",
            (profile.name,),
        ).fetchall()

    assert [row[0] for row in rows][-2:] == ["sent", "duplicate"]
