from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Protocol


class ConnectionProvider(Protocol):
    def get_connection(self) -> sqlite3.Connection: ...


@dataclass(slots=True)
class SearchRecord:
    id: int | None = None
    query: str = ""
    location: str | None = None
    max_results: int = 10
    last_seen_ad_id: str | None = None


@dataclass(slots=True)
class AdvertisementRecord:
    external_id: str
    title: str
    url: str
    ad_identifier: str | None = None
    price: float | None = None
    description: str | None = None
    seller: str | None = None
    image: str | None = None
    posting_date: str | None = None
    first_seen_at: str | None = None
    last_seen_at: str | None = None
    status: str = "active"
    fingerprint: str | None = None
    id: int | None = None


class SearchRepository:
    def __init__(self, connection_provider: ConnectionProvider) -> None:
        self._connection_provider = connection_provider

    def create(self, record: SearchRecord) -> SearchRecord:
        with self._connection_provider.get_connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO searches (query, location, max_results, last_seen_ad_id)
                VALUES (?, ?, ?, ?)
                """,
                (
                    record.query,
                    record.location,
                    record.max_results,
                    record.last_seen_ad_id,
                ),
            )
            connection.commit()
            if cursor.lastrowid is None:
                return record
            record.id = int(cursor.lastrowid)
            return record

    def list(self) -> list[SearchRecord]:
        with self._connection_provider.get_connection() as connection:
            rows = connection.execute(
                "SELECT id, query, location, max_results, last_seen_ad_id FROM searches ORDER BY id"
            ).fetchall()
            return [
                SearchRecord(
                    id=row[0],
                    query=row[1],
                    location=row[2],
                    max_results=row[3],
                    last_seen_ad_id=row[4],
                )
                for row in rows
            ]

    def update(self, record: SearchRecord) -> None:
        if record.id is None:
            raise ValueError("SearchRecord.id is required for updates")
        with self._connection_provider.get_connection() as connection:
            connection.execute(
                """
                UPDATE searches
                SET query = ?, location = ?, max_results = ?, last_seen_ad_id = ?
                WHERE id = ?
                """,
                (
                    record.query,
                    record.location,
                    record.max_results,
                    record.last_seen_ad_id,
                    record.id,
                ),
            )
            connection.commit()

    def delete(self, search_id: int) -> None:
        with self._connection_provider.get_connection() as connection:
            connection.execute("DELETE FROM searches WHERE id = ?", (search_id,))
            connection.commit()

    def get_by_id(self, search_id: int) -> SearchRecord | None:
        with self._connection_provider.get_connection() as connection:
            row = connection.execute(
                "SELECT id, query, location, max_results, last_seen_ad_id FROM searches WHERE id = ?",
                (search_id,),
            ).fetchone()
        if row is None:
            return None
        return SearchRecord(
            id=row[0],
            query=row[1],
            location=row[2],
            max_results=row[3],
            last_seen_ad_id=row[4],
        )


class AdvertisementRepository:
    def __init__(self, connection_provider: ConnectionProvider) -> None:
        self._connection_provider = connection_provider

    def create(self, record: AdvertisementRecord) -> AdvertisementRecord:
        with self._connection_provider.get_connection() as connection:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO advertisements (
                    external_id,
                    title,
                    url,
                    ad_identifier,
                    price,
                    description,
                    seller,
                    image,
                    posting_date,
                    first_seen_at,
                    last_seen_at,
                    status,
                    fingerprint
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.external_id,
                    record.title,
                    record.url,
                    record.ad_identifier,
                    record.price,
                    record.description,
                    record.seller,
                    record.image,
                    record.posting_date,
                    record.first_seen_at,
                    record.last_seen_at,
                    record.status,
                    record.fingerprint,
                ),
            )
            connection.commit()
            if cursor.rowcount == 0:
                return record
            if cursor.lastrowid is None:
                return record
            record.id = int(cursor.lastrowid)
            return record

    def exists(self, external_id: str) -> bool:
        with self._connection_provider.get_connection() as connection:
            row = connection.execute(
                "SELECT 1 FROM advertisements WHERE external_id = ?",
                (external_id,),
            ).fetchone()
        return row is not None

    def list(self) -> list[AdvertisementRecord]:
        with self._connection_provider.get_connection() as connection:
            rows = connection.execute("""
                SELECT
                    id,
                    external_id,
                    title,
                    url,
                    ad_identifier,
                    price,
                    description,
                    seller,
                    image,
                    posting_date,
                    first_seen_at,
                    last_seen_at,
                    status,
                    fingerprint
                FROM advertisements
                ORDER BY id
                """).fetchall()
            return [
                AdvertisementRecord(
                    id=row[0],
                    external_id=row[1],
                    title=row[2],
                    url=row[3],
                    ad_identifier=row[4],
                    price=row[5],
                    description=row[6],
                    seller=row[7],
                    image=row[8],
                    posting_date=row[9],
                    first_seen_at=row[10],
                    last_seen_at=row[11],
                    status=row[12],
                    fingerprint=row[13],
                )
                for row in rows
            ]

    def delete_all(self) -> int:
        with self._connection_provider.get_connection() as connection:
            cursor = connection.execute("DELETE FROM advertisements")
            connection.commit()
        return int(cursor.rowcount or 0)

    def clear_profile_advertisements(self) -> int:
        with self._connection_provider.get_connection() as connection:
            cursor = connection.execute("DELETE FROM profile_advertisements")
            connection.commit()
        return int(cursor.rowcount or 0)

    def reset_search_last_seen(self) -> int:
        with self._connection_provider.get_connection() as connection:
            cursor = connection.execute(
                "UPDATE searches SET last_seen_ad_id = NULL WHERE last_seen_ad_id IS NOT NULL"
            )
            connection.commit()
        return int(cursor.rowcount or 0)

    def reset_last_notified_at(self) -> int:
        with self._connection_provider.get_connection() as connection:
            cursor = connection.execute(
                "UPDATE advertisements SET last_notified_at = NULL WHERE last_notified_at IS NOT NULL"
            )
            connection.commit()
        return int(cursor.rowcount or 0)


class NotificationRepository:
    def __init__(self, connection_provider: ConnectionProvider) -> None:
        self._connection_provider = connection_provider

    def clear_history(self) -> int:
        with self._connection_provider.get_connection() as connection:
            cursor = connection.execute("DELETE FROM notification_history")
            connection.commit()
        return int(cursor.rowcount or 0)

    def clear_notified_ads(self) -> int:
        with self._connection_provider.get_connection() as connection:
            cursor = connection.execute("DELETE FROM notified_ads")
            connection.commit()
        return int(cursor.rowcount or 0)


class MetricsRepository:
    def __init__(self, connection_provider: ConnectionProvider) -> None:
        self._connection_provider = connection_provider

    def clear_runtime_metrics(self) -> int:
        with self._connection_provider.get_connection() as connection:
            cursor = connection.execute("DELETE FROM runtime_metrics")
            connection.commit()
        return int(cursor.rowcount or 0)

    def clear_advertisement_events(self) -> int:
        with self._connection_provider.get_connection() as connection:
            cursor = connection.execute("DELETE FROM advertisement_events")
            connection.commit()
        return int(cursor.rowcount or 0)

    def clear_http_request_log(self) -> int:
        with self._connection_provider.get_connection() as connection:
            cursor = connection.execute("DELETE FROM http_request_log")
            connection.commit()
        return int(cursor.rowcount or 0)

    def clear_profile_test_runs(self) -> int:
        with self._connection_provider.get_connection() as connection:
            cursor = connection.execute("DELETE FROM profile_test_runs")
            connection.commit()
        return int(cursor.rowcount or 0)
