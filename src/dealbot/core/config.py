from __future__ import annotations

import os
from pathlib import Path


class Config:
    _instance = None

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(
        self,
        database_path: str | Path | None = None,
        log_level: str = "INFO",
        log_file: str | Path | None = None,
        db_path: str | Path | None = None,
    ):
        if getattr(self, "_initialized", False):
            return

        if database_path is None:
            database_path = db_path

        self.database_path = Path(database_path or os.getenv("DEALBOT_DB_PATH", "dealbot.db"))
        self.log_level = os.getenv("DEALBOT_LOG_LEVEL", log_level).upper()
        self.log_file = Path(log_file) if log_file is not None else (Path(os.getenv("DEALBOT_LOG_FILE")) if os.getenv("DEALBOT_LOG_FILE") else None)
        self._initialized = True
