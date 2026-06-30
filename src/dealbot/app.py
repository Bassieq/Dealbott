from __future__ import annotations

from .core.config import Config
from .storage.database import DatabaseManager
from .utils.logging import Logger


class DealBotApp:
    def __init__(self, settings: Config | None = None) -> None:
        self.settings = settings or Config()
        self.logger = Logger(
            name="dealbot.app",
            level=self.settings.log_level,
            log_file=self.settings.log_file,
        ).get_logger()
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
