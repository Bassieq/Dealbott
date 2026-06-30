from __future__ import annotations

from .base import BaseNotifier, Notification


class TelegramNotifier(BaseNotifier):
    name = "telegram"

    async def send(self, notification: Notification) -> None:
        return None
