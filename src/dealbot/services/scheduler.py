from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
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
        watchdog_interval: float = 5.0,
        graceful_shutdown_timeout: float = 20.0,
    ) -> None:
        self._profile_manager = profile_manager or ProfileManager()
        self._job_runner = job_runner
        self._logger = logger or Logger(name="dealbot.scheduler").get_logger()
        self._database_manager = self._profile_manager._database_manager
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._worker_profiles: dict[str, Profile] = {}
        self._worker_restarts: dict[str, int] = {}
        self._stop_event = asyncio.Event()
        self._shutdown = False
        self._active_profiles: list[Profile] = []
        self._watchdog_interval = watchdog_interval
        self._graceful_shutdown_timeout = graceful_shutdown_timeout
        self._watchdog_task: asyncio.Task[None] | None = None

    def load_active_profiles(self) -> list[Profile]:
        self._active_profiles = self._profile_manager.list_active()
        return list(self._active_profiles)

    def _now(self) -> str:
        return datetime.now(UTC).replace(microsecond=0).isoformat()

    def _persist_worker_state(
        self,
        profile_name: str,
        *,
        status: str,
        last_error: str | None = None,
        heartbeat: bool = False,
        last_execution_at: str | None = None,
        next_execution_at: str | None = None,
    ) -> None:
        with self._database_manager.get_connection() as connection:
            existing = connection.execute(
                "SELECT restart_count FROM scheduler_workers WHERE profile_name = ?",
                (profile_name,),
            ).fetchone()
            restart_count = self._worker_restarts.get(profile_name, 0)
            if existing is not None:
                restart_count = max(restart_count, int(existing["restart_count"]))

            started_at = self._now() if status in {"running", "restarting"} else None
            heartbeat_at = self._now() if heartbeat else None
            connection.execute(
                """
                INSERT INTO scheduler_workers (
                    profile_name,
                    status,
                    restart_count,
                    last_error,
                    last_started_at,
                    last_heartbeat_at,
                    last_execution_at,
                    next_execution_at,
                    updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(profile_name) DO UPDATE SET
                    status=excluded.status,
                    restart_count=excluded.restart_count,
                    last_error=excluded.last_error,
                    last_started_at=COALESCE(excluded.last_started_at, scheduler_workers.last_started_at),
                    last_heartbeat_at=COALESCE(excluded.last_heartbeat_at, scheduler_workers.last_heartbeat_at),
                    last_execution_at=COALESCE(excluded.last_execution_at, scheduler_workers.last_execution_at),
                    next_execution_at=COALESCE(excluded.next_execution_at, scheduler_workers.next_execution_at),
                    updated_at=excluded.updated_at
                """,
                (
                    profile_name,
                    status,
                    restart_count,
                    last_error,
                    started_at,
                    heartbeat_at,
                    last_execution_at,
                    next_execution_at,
                    self._now(),
                ),
            )
            connection.commit()

    def _restore_state_after_restart(self) -> None:
        # Mark previous in-flight workers as interrupted so startup can resume safely.
        with self._database_manager.get_connection() as connection:
            connection.execute(
                """
                UPDATE scheduler_workers
                SET status = 'interrupted', updated_at = ?
                WHERE status IN ('running', 'restarting')
                """,
                (self._now(),),
            )
            connection.commit()

    def _start_worker(self, profile: Profile) -> None:
        self._worker_profiles[profile.name] = profile
        self._tasks[profile.name] = asyncio.create_task(self._run_profile_loop(profile))
        self._persist_worker_state(profile.name, status="running")

    async def start(self, profiles: list[Profile] | None = None) -> None:
        self._shutdown = False
        self._stop_event.clear()
        self._restore_state_after_restart()
        active_profiles = (
            list(profiles) if profiles is not None else self.load_active_profiles()
        )
        self._active_profiles = active_profiles
        for profile in active_profiles:
            self._start_worker(profile)
        self._watchdog_task = asyncio.create_task(self._watchdog_loop())

    async def stop(self) -> None:
        self._shutdown = True
        self._stop_event.set()
        if self._watchdog_task is not None:
            self._watchdog_task.cancel()
        for task in self._tasks.values():
            task.cancel()
        if self._tasks:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*self._tasks.values(), return_exceptions=True),
                    timeout=self._graceful_shutdown_timeout,
                )
            except asyncio.TimeoutError:
                self._logger.warning(
                    "Scheduler shutdown timed out after %.2fs",
                    self._graceful_shutdown_timeout,
                )
        for profile_name in self._tasks:
            self._persist_worker_state(profile_name, status="stopped")
        self._tasks.clear()
        self._worker_profiles.clear()

    async def _run_profile_loop(self, profile: Profile) -> None:
        self._persist_worker_state(profile.name, status="running")
        while not self._stop_event.is_set() and not self._shutdown:
            self._persist_worker_state(profile.name, status="running", heartbeat=True)
            try:
                await self._run_profile_once(profile)
                now = datetime.now(UTC).replace(microsecond=0)
                self._persist_worker_state(
                    profile.name,
                    status="idle",
                    last_execution_at=now.isoformat(),
                    next_execution_at=(
                        now + timedelta(seconds=profile.polling_interval)
                    ).isoformat(),
                )
            except Exception as exc:  # pragma: no cover - defensive logging
                self._logger.exception("Profile %s failed: %s", profile.name, exc)
                now = datetime.now(UTC).replace(microsecond=0)
                self._persist_worker_state(
                    profile.name,
                    status="error",
                    last_error=str(exc),
                    last_execution_at=now.isoformat(),
                    next_execution_at=(
                        now + timedelta(seconds=profile.polling_interval)
                    ).isoformat(),
                )
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(), timeout=profile.polling_interval
                )
            except asyncio.TimeoutError:
                continue

    async def _watchdog_loop(self) -> None:
        while not self._shutdown and not self._stop_event.is_set():
            for profile_name, task in list(self._tasks.items()):
                if not task.done():
                    continue
                if self._shutdown or self._stop_event.is_set():
                    continue
                profile = self._worker_profiles.get(profile_name)
                if profile is None:
                    continue
                self._worker_restarts[profile_name] = (
                    self._worker_restarts.get(profile_name, 0) + 1
                )
                failure_reason = "worker terminated unexpectedly"
                try:
                    task.result()
                except asyncio.CancelledError:
                    failure_reason = "worker cancelled"
                except (
                    Exception
                ) as exc:  # pragma: no cover - defensive watchdog logging
                    failure_reason = str(exc)
                self._logger.warning(
                    "Watchdog restarting worker %s (restart #%s): %s",
                    profile_name,
                    self._worker_restarts[profile_name],
                    failure_reason,
                )
                self._persist_worker_state(
                    profile_name,
                    status="restarting",
                    last_error=failure_reason,
                )
                self._start_worker(profile)
            await asyncio.sleep(self._watchdog_interval)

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

    def health(self) -> dict[str, Any]:
        with self._database_manager.get_connection() as connection:
            rows = connection.execute("""
                SELECT
                    profile_name,
                    status,
                    restart_count,
                    last_error,
                    last_heartbeat_at,
                    last_execution_at,
                    next_execution_at
                FROM scheduler_workers
                """).fetchall()
        return {
            "running_tasks": len(self._tasks),
            "workers": [
                {
                    "profile": row["profile_name"],
                    "status": row["status"],
                    "restart_count": row["restart_count"],
                    "last_error": row["last_error"],
                    "last_heartbeat_at": row["last_heartbeat_at"],
                    "last_execution_at": row["last_execution_at"],
                    "next_execution_at": row["next_execution_at"],
                }
                for row in rows
            ],
        }
