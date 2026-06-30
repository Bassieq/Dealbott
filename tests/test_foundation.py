from pathlib import Path
import sqlite3

from dealbot.app import DealBotApp
from dealbot.config import Settings
from dealbot.database import DatabaseManager
from dealbot.logging_config import get_logger


def test_settings_defaults():
    settings = Settings()
    assert settings.database_path.name == "dealbot.db"
    assert settings.log_level == "INFO"


def test_database_manager_initializes_schema(tmp_path: Path):
    db_path = tmp_path / "test.db"
    manager = DatabaseManager(db_path=db_path)
    manager.initialize()

    with sqlite3.connect(db_path) as connection:
        tables = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()

    assert ("settings",) in tables


def test_logger_can_emit_messages():
    logger = get_logger("dealbot.tests")
    logger.info("foundation logger works")


def test_app_initialization(tmp_path: Path):
    settings = Settings(db_path=tmp_path / "dealbot.db")
    app = DealBotApp(settings=settings)

    app.initialize()

    assert app.initialized is True
