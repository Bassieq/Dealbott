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
    price: float | None = None
    description: str | None = None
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
                INSERT OR IGNORE INTO advertisements (external_id, title, url, price, description)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    record.external_id,
                    record.title,
                    record.url,
                    record.price,
                    record.description,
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
            rows = connection.execute(
                "SELECT id, external_id, title, url, price, description FROM advertisements ORDER BY id"
            ).fetchall()
            return [
                AdvertisementRecord(
                    id=row[0],
                    external_id=row[1],
                    title=row[2],
                    url=row[3],
                    price=row[4],
                    description=row[5],
                )
                for row in rows
            ]
