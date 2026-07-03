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
        test_mode: bool | None = None,
    ):
        if getattr(self, "_initialized", False):
            return

        self.test_mode = (
            self._read_bool("TEST_MODE", default=None)
            if test_mode is None
            else bool(test_mode)
        )
        if self.test_mode is None:
            self.test_mode = self._read_bool("DEALBOT_TEST_MODE", default=False)

        database_path_value = database_path if database_path is not None else db_path
        if database_path_value is not None:
            database_path_str = str(database_path_value)
        elif self.test_mode:
            database_path_str = os.getenv(
                "DEALBOT_TEST_DB_PATH", ".dealbot-testmode/dealbot.testmode.db"
            )
        else:
            database_path_str = os.getenv("DEALBOT_DB_PATH", "dealbot.db")
        self.database_path = Path(database_path_str)
        self.log_level = os.getenv("DEALBOT_LOG_LEVEL", log_level).upper()
        log_file_value = os.getenv("DEALBOT_LOG_FILE")
        self.log_file = (
            Path(log_file)
            if log_file is not None
            else (Path(log_file_value) if log_file_value is not None else None)
        )

        self.http_timeout_seconds = self._read_float(
            "DEALBOT_HTTP_TIMEOUT_SECONDS", default=10.0
        )
        self.http_retry_attempts = self._read_int("DEALBOT_HTTP_RETRY_ATTEMPTS", 4)
        self.http_backoff_base_seconds = self._read_float(
            "DEALBOT_HTTP_BACKOFF_BASE_SECONDS", 0.5
        )
        self.http_backoff_max_seconds = self._read_float(
            "DEALBOT_HTTP_BACKOFF_MAX_SECONDS", 30.0
        )
        self.rate_limit_delay_seconds = self._read_float(
            "DEALBOT_RATE_LIMIT_DELAY_SECONDS", 1.0
        )
        self.scheduler_watchdog_interval_seconds = self._read_float(
            "DEALBOT_SCHEDULER_WATCHDOG_INTERVAL_SECONDS", 5.0
        )
        self.graceful_shutdown_timeout_seconds = self._read_float(
            "DEALBOT_GRACEFUL_SHUTDOWN_TIMEOUT_SECONDS", 20.0
        )
        self.health_check_timeout_seconds = self._read_float(
            "DEALBOT_HEALTH_CHECK_TIMEOUT_SECONDS", 2.0
        )
        self.log_max_bytes = self._read_int("DEALBOT_LOG_MAX_BYTES", 5_000_000)
        self.log_backup_count = self._read_int("DEALBOT_LOG_BACKUP_COUNT", 5)

        self.validate()
        self._initialized = True

    def validate(self) -> None:
        valid_levels = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}
        if self.log_level not in valid_levels:
            raise ValueError(
                f"Invalid log_level '{self.log_level}'. Expected one of {sorted(valid_levels)}"
            )
        if self.http_timeout_seconds <= 0:
            raise ValueError("http_timeout_seconds must be positive")
        if self.http_retry_attempts < 1:
            raise ValueError("http_retry_attempts must be at least 1")
        if self.http_backoff_base_seconds <= 0:
            raise ValueError("http_backoff_base_seconds must be positive")
        if self.http_backoff_max_seconds <= 0:
            raise ValueError("http_backoff_max_seconds must be positive")
        if self.http_backoff_max_seconds < self.http_backoff_base_seconds:
            raise ValueError(
                "http_backoff_max_seconds cannot be less than http_backoff_base_seconds"
            )
        if self.rate_limit_delay_seconds < 0:
            raise ValueError("rate_limit_delay_seconds cannot be negative")
        if self.scheduler_watchdog_interval_seconds <= 0:
            raise ValueError("scheduler_watchdog_interval_seconds must be positive")
        if self.graceful_shutdown_timeout_seconds <= 0:
            raise ValueError("graceful_shutdown_timeout_seconds must be positive")
        if self.health_check_timeout_seconds <= 0:
            raise ValueError("health_check_timeout_seconds must be positive")
        if self.log_max_bytes <= 0:
            raise ValueError("log_max_bytes must be positive")
        if self.log_backup_count < 1:
            raise ValueError("log_backup_count must be at least 1")

    def _read_int(self, key: str, default: int) -> int:
        raw = os.getenv(key)
        if raw is None:
            return default
        try:
            return int(raw)
        except ValueError as exc:  # pragma: no cover - defensive input handling
            raise ValueError(f"Environment variable {key} must be an integer") from exc

    def _read_float(self, key: str, default: float) -> float:
        raw = os.getenv(key)
        if raw is None:
            return default
        try:
            return float(raw)
        except ValueError as exc:  # pragma: no cover - defensive input handling
            raise ValueError(f"Environment variable {key} must be a float") from exc

    def _read_bool(self, key: str, default: bool | None) -> bool | None:
        raw = os.getenv(key)
        if raw is None:
            return default
        normalized = raw.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
        raise ValueError(
            f"Environment variable {key} must be a boolean (true/false, 1/0, yes/no, on/off)"
        )
