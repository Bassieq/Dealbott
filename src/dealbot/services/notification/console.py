from __future__ import annotations

from .base import BaseNotifier, Notification


class ConsoleNotifier(BaseNotifier):
    name = "console"

    async def send(self, notification: Notification) -> None:
        return None
