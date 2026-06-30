from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(init=False, slots=True)
class Settings:
    app_name: str
    database_path: Path | None
    log_level: str
    log_file: Path | None

    def __init__(
        self,
        app_name: str = "DealBot",
        database_path: str | Path | None = None,
        log_level: str = "INFO",
        log_file: str | Path | None = None,
        db_path: str | Path | None = None,
    ) -> None:
        self.app_name = app_name
        if database_path is None:
            database_path = db_path
        if database_path is None:
            default_db = Path(os.getenv("DEALBOT_DB_PATH", "dealbot.db"))
            self.database_path = default_db
        else:
            self.database_path = Path(database_path)

        if log_file is None:
            log_path = os.getenv("DEALBOT_LOG_FILE")
            self.log_file = Path(log_path) if log_path else None
        else:
            self.log_file = Path(log_file)

        self.log_level = os.getenv("DEALBOT_LOG_LEVEL", log_level).upper()
