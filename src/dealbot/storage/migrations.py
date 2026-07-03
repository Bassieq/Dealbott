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
        self._ensure_column("advertisements", "ad_identifier", "TEXT")
        self._ensure_column("advertisements", "seller", "TEXT")
        self._ensure_column("advertisements", "image", "TEXT")
        self._ensure_column("advertisements", "posting_date", "TEXT")
        self._ensure_column("advertisements", "first_seen_at", "TEXT")
        self._ensure_column("advertisements", "last_seen_at", "TEXT")
        self._ensure_column("advertisements", "last_notified_at", "TEXT")
        self._ensure_column("advertisements", "status", "TEXT DEFAULT 'active'")
        self._ensure_column("advertisements", "fingerprint", "TEXT")
        self._connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_advertisements_ad_identifier
            ON advertisements(ad_identifier)
            """)
        self._connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_advertisements_title_seller_price
            ON advertisements(title, seller, price)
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
        self._ensure_column("notification_history", "delay_seconds", "REAL")
        self._connection.execute("""
            CREATE TABLE IF NOT EXISTS feedback_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                advertisement_id TEXT NOT NULL,
                profile_name TEXT NOT NULL,
                telegram_message_id INTEGER,
                telegram_message TEXT NOT NULL,
                original_ad_json TEXT NOT NULL,
                detected_parts_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(profile_name, advertisement_id, telegram_message_id)
            )
            """)
        self._connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_feedback_messages_ad_profile
            ON feedback_messages(advertisement_id, profile_name)
            """)
        self._connection.execute("""
            CREATE TABLE IF NOT EXISTS feedback (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                advertisement_id TEXT NOT NULL,
                profile_name TEXT NOT NULL,
                user_id TEXT NOT NULL,
                user_name TEXT,
                feedback_type TEXT NOT NULL,
                telegram_callback_query_id TEXT,
                telegram_message_id INTEGER,
                telegram_message TEXT NOT NULL,
                original_ad_json TEXT NOT NULL,
                detected_parts_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(advertisement_id, user_id, feedback_type)
            )
            """)
        self._connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_feedback_ad_profile
            ON feedback(advertisement_id, profile_name)
            """)
        self._connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_feedback_type_created
            ON feedback(feedback_type, created_at)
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
        self._ensure_column("scheduler_workers", "last_execution_at", "TEXT")
        self._ensure_column("scheduler_workers", "next_execution_at", "TEXT")
        self._connection.execute("""
            CREATE TABLE IF NOT EXISTS runtime_metrics (
                key TEXT PRIMARY KEY,
                value REAL NOT NULL,
                updated_at TEXT NOT NULL
            )
            """)
        self._connection.execute("""
            CREATE TABLE IF NOT EXISTS http_request_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL,
                url TEXT NOT NULL,
                success INTEGER NOT NULL,
                response_time_ms REAL,
                retries INTEGER NOT NULL DEFAULT 0,
                status_code INTEGER,
                error TEXT,
                created_at TEXT NOT NULL
            )
            """)
        self._connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_http_request_log_source_created_at
            ON http_request_log(source, created_at)
            """)
        self._connection.execute("""
            CREATE TABLE IF NOT EXISTS advertisement_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ad_url TEXT NOT NULL,
                event_type TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """)
        self._connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_advertisement_events_type_created_at
            ON advertisement_events(event_type, created_at)
            """)
        self._connection.execute("""
            CREATE TABLE IF NOT EXISTS profile_test_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_name TEXT NOT NULL,
                ads_found INTEGER NOT NULL,
                ads_after_filters INTEGER NOT NULL,
                ads_would_notify INTEGER NOT NULL,
                created_at TEXT NOT NULL
            )
            """)
        self._connection.execute("""
            CREATE TABLE IF NOT EXISTS profile_query_stats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_name TEXT NOT NULL,
                query TEXT NOT NULL,
                ads_found INTEGER NOT NULL,
                ads_after_parser INTEGER NOT NULL,
                ads_after_merge INTEGER NOT NULL,
                ads_after_filters INTEGER NOT NULL,
                duplicates_removed INTEGER NOT NULL,
                final_notifications INTEGER NOT NULL,
                duration_seconds REAL NOT NULL,
                created_at TEXT NOT NULL
            )
            """)
        self._connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_profile_query_stats_profile_created
            ON profile_query_stats(profile_name, created_at)
            """)
        self._connection.execute("""
            CREATE TABLE IF NOT EXISTS profile_advertisements (
                profile_name TEXT NOT NULL,
                advertisement_id INTEGER NOT NULL,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                status TEXT NOT NULL,
                PRIMARY KEY(profile_name, advertisement_id),
                FOREIGN KEY(advertisement_id) REFERENCES advertisements(id)
            )
            """)
        self._connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_profile_ads_profile_status
            ON profile_advertisements(profile_name, status)
            """)
        self._connection.commit()

    def _ensure_column(self, table: str, column: str, declaration: str) -> None:
        columns = self._connection.execute(f"PRAGMA table_info({table})").fetchall()
        names = {str(row[1]) for row in columns}
        if column in names:
            return
        self._connection.execute(
            f"ALTER TABLE {table} ADD COLUMN {column} {declaration}"
        )
