from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

from ..profiles.manager import ProfileManager
from ..profiles.models import Profile
from ..utils.logging import Logger


class Scheduler:
    def __init__(
        self,
        profile_manager: ProfileManager | None = None,
        job_runner: Callable[[Profile], Awaitable[dict[str, Any]]] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self._profile_manager = profile_manager or ProfileManager()
        self._job_runner = job_runner
        self._logger = logger or Logger(name="dealbot.scheduler").get_logger()
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._stop_event = asyncio.Event()
        self._shutdown = False

    async def start(self) -> None:
        self._shutdown = False
        self._stop_event.clear()
        profiles = self._profile_manager.list_enabled()
        for profile in profiles:
            self._tasks[profile.name] = asyncio.create_task(
                self._run_profile_loop(profile)
            )

    async def stop(self) -> None:
        self._shutdown = True
        self._stop_event.set()
        for task in self._tasks.values():
            task.cancel()
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)
        self._tasks.clear()

    async def _run_profile_loop(self, profile: Profile) -> None:
        while not self._stop_event.is_set() and not self._shutdown:
            try:
                await self._run_profile_once(profile)
            except Exception as exc:  # pragma: no cover - defensive logging
                self._logger.exception("Profile %s failed: %s", profile.name, exc)
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(), timeout=profile.polling_interval
                )
            except asyncio.TimeoutError:
                continue

    async def _run_profile_once(self, profile: Profile) -> None:
        if self._job_runner is None:
            self._logger.info("No job runner configured for profile %s", profile.name)
            return
        self._logger.info("Running profile %s", profile.name)
        try:
            result = await self._job_runner(profile)
            self._logger.info("Profile %s completed: %s", profile.name, result)
        except Exception as exc:
            self._logger.exception("Profile %s job failed: %s", profile.name, exc)
            raise

    async def run_once(self, profile: Profile) -> dict[str, Any]:
        if self._job_runner is None:
            return {"profile": profile.name, "status": "skipped"}
        return await self._job_runner(profile)
