from __future__ import annotations

import sqlite3


class MigrationManager:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def apply(self) -> None:
        self._connection.execute("""
            CREATE TABLE IF NOT EXISTS profiles (
                name TEXT PRIMARY KEY,
                payload TEXT NOT NULL
            )
            """)
        self._connection.execute("""
            CREATE TABLE IF NOT EXISTS searches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                query TEXT NOT NULL,
                location TEXT,
                max_results INTEGER NOT NULL DEFAULT 10,
                last_seen_ad_id TEXT
            )
            """)
        self._connection.execute("""
            CREATE TABLE IF NOT EXISTS advertisements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                external_id TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                url TEXT NOT NULL,
                price REAL,
                description TEXT
            )
            """)
        self._connection.execute("""
            CREATE TABLE IF NOT EXISTS market_observations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_name TEXT NOT NULL,
                normalized_product_name TEXT NOT NULL,
                ad_url TEXT NOT NULL,
                title TEXT NOT NULL,
                price REAL,
                observed_at TEXT NOT NULL
            )
            """)
        self._connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_market_observations_profile_name
            ON market_observations(profile_name)
            """)
        self._connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_market_observations_profile_normalized
            ON market_observations(profile_name, normalized_product_name)
            """)
        self._connection.execute("""
            CREATE TABLE IF NOT EXISTS market_intelligence_stats (
                profile_name TEXT NOT NULL,
                normalized_product_name TEXT NOT NULL,
                sample_size INTEGER NOT NULL,
                average_price REAL,
                median_price REAL,
                standard_deviation REAL,
                lowest_price REAL,
                highest_price REAL,
                trend_7d REAL NOT NULL,
                trend_30d REAL NOT NULL,
                trend_all_time REAL NOT NULL,
                fair_market_value REAL,
                confidence REAL NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(profile_name, normalized_product_name)
            )
            """)
        self._connection.execute("""
            CREATE TABLE IF NOT EXISTS notified_ads (
                profile_name TEXT NOT NULL,
                ad_url TEXT NOT NULL,
                notified_at TEXT NOT NULL,
                PRIMARY KEY(profile_name, ad_url)
            )
            """)
        self._connection.execute("""
            CREATE TABLE IF NOT EXISTS notification_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_name TEXT NOT NULL,
                ad_url TEXT NOT NULL,
                status TEXT NOT NULL,
                detail TEXT,
                created_at TEXT NOT NULL
            )
            """)
        self._connection.execute("""
            CREATE TABLE IF NOT EXISTS scheduler_workers (
                profile_name TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                restart_count INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                last_started_at TEXT,
                last_heartbeat_at TEXT,
                updated_at TEXT NOT NULL
            )
            """)
        self._connection.execute("""
            CREATE TABLE IF NOT EXISTS runtime_metrics (
                key TEXT PRIMARY KEY,
                value REAL NOT NULL,
                updated_at TEXT NOT NULL
            )
            """)
        self._connection.commit()
