from __future__ import annotations

from .base import BaseNotifier, Notification


class DiscordNotifier(BaseNotifier):
    name = "discord"

    async def send(self, notification: Notification) -> None:
        return None
