import asyncio

import pytest

from dealbot.profiles.manager import ProfileManager
from dealbot.profiles.models import Profile
from dealbot.services.scheduler import Scheduler
from dealbot.storage.database import DatabaseManager


class StubJobRunner:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def __call__(self, profile: Profile) -> dict[str, str]:
        self.calls.append(profile.name)
        return {"profile": profile.name, "status": "ok"}


@pytest.mark.asyncio
async def test_scheduler_runs_enabled_profiles_and_stops(tmp_path):
    database_manager = DatabaseManager(db_path=tmp_path / "scheduler.db")
    profile_manager = ProfileManager(database_manager=database_manager)
    profile_manager.save(
        Profile(name="alpha", enabled=True, polling_interval=1, search_query="iphone")
    )
    profile_manager.save(
        Profile(name="beta", enabled=True, polling_interval=1, search_query="phone")
    )
    job_runner = StubJobRunner()
    scheduler = Scheduler(profile_manager=profile_manager, job_runner=job_runner)

    await scheduler.start()
    await asyncio.sleep(0.15)
    await scheduler.stop()

    assert job_runner.calls
    assert len(job_runner.calls) >= 2


@pytest.mark.asyncio
async def test_scheduler_run_once_skips_without_runner():
    scheduler = Scheduler()
    profile = Profile(
        name="gamma", enabled=True, polling_interval=1, search_query="camera"
    )
    result = await scheduler.run_once(profile)

    assert result == {"profile": "gamma", "status": "skipped"}
