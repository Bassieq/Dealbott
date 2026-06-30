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

        database_path_value = database_path if database_path is not None else db_path
        database_path_str = (
            str(database_path_value)
            if database_path_value is not None
            else os.getenv("DEALBOT_DB_PATH", "dealbot.db")
        )
        self.database_path = Path(database_path_str)
        self.log_level = os.getenv("DEALBOT_LOG_LEVEL", log_level).upper()
        log_file_value = os.getenv("DEALBOT_LOG_FILE")
        self.log_file = (
            Path(log_file)
            if log_file is not None
            else (Path(log_file_value) if log_file_value is not None else None)
        )
        self._initialized = True
