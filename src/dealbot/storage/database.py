from __future__ import annotations

import sqlite3
from pathlib import Path

from .migrations import MigrationManager


class DatabaseManager:
    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path or "dealbot.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._connections: set[sqlite3.Connection] = set()

    def initialize(self) -> None:
        with self.get_connection() as connection:
            MigrationManager(connection).apply()
            connection.execute("""
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """)
            connection.commit()

    def get_connection(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=5000")
        self._connections.add(connection)
        return connection

    def close(self) -> None:
        for connection in list(self._connections):
            connection.close()
            self._connections.discard(connection)

    def set_setting(self, key: str, value: str) -> None:
        with self.get_connection() as connection:
            connection.execute(
                "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            connection.commit()

    def get_setting(self, key: str) -> str | None:
        with self.get_connection() as connection:
            row = connection.execute(
                "SELECT value FROM settings WHERE key = ?",
                (key,),
            ).fetchone()
        return row["value"] if row is not None else None
