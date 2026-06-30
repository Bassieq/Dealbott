from __future__ import annotations

from .config import Settings
from .database import DatabaseManager
from .logging_config import get_logger


class DealBotApp:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings()
        self.logger = get_logger("dealbot.app", level=self.settings.log_level, log_file=self.settings.log_file)
        self.database = DatabaseManager(self.settings.database_path)
        self.initialized = False

    def initialize(self) -> None:
        self.database.initialize()
        self.logger.info("DealBot initialized")
        self.initialized = True

    def run(self) -> None:
        if not self.initialized:
            self.initialize()
        self.logger.info("DealBot is running")


def main() -> None:
    app = DealBotApp()
    app.initialize()
    app.run()
