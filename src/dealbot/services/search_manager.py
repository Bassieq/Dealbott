from __future__ import annotations

import hashlib
import sqlite3
import time
from dataclasses import dataclass
from datetime import UTC, datetime

from ..models.ad import Ad
from ..models.search import Search
from ..core.config import Config
from ..storage.database import DatabaseManager
from ..storage.repositories import (
    AdvertisementRecord,
    AdvertisementRepository,
    SearchRecord,
    SearchRepository,
)


class SearchManager:
    def __init__(
        self,
        database_manager: DatabaseManager | None = None,
        test_mode: bool | None = None,
    ) -> None:
        self._database_manager = database_manager or DatabaseManager()
        self._database_manager.initialize()
        config = Config()
        self._test_mode = config.test_mode if test_mode is None else bool(test_mode)
        self._search_repository = SearchRepository(self._database_manager)
        self._advertisement_repository = AdvertisementRepository(self._database_manager)

    async def add_search(self, search: Search) -> SearchRecord:
        record = SearchRecord(
            query=search.query,
            location=search.location,
            max_results=search.max_results,
        )
        return self._search_repository.create(record)

    async def update_search(
        self,
        search_id: int,
        *,
        query: str | None = None,
        location: str | None = None,
        max_results: int | None = None,
        last_seen_ad_id: str | None = None,
    ) -> None:
        current = self._search_repository.get_by_id(search_id)
        if current is None:
            raise LookupError(f"Search {search_id} not found")
        if query is not None:
            current.query = query
        if location is not None:
            current.location = location
        if max_results is not None:
            current.max_results = max_results
        if last_seen_ad_id is not None:
            current.last_seen_ad_id = last_seen_ad_id
        self._search_repository.update(current)

    async def delete_search(self, search_id: int) -> None:
        self._search_repository.delete(search_id)

    async def list_searches(self) -> list[SearchRecord]:
        return self._search_repository.list()

    async def record_discovered_ads(
        self, search_id: int, advertisements: list[Ad]
    ) -> list[Ad]:
        if self._test_mode:
            del search_id
            return list(advertisements)

        discovered: list[Ad] = []
        for ad in advertisements:
            self._record_ad_event(ad.url, "discovered_total")
            if self._advertisement_repository.exists(ad.url):
                self._record_ad_event(ad.url, "duplicate_skipped")
                continue
            record = AdvertisementRecord(
                external_id=ad.url,
                title=ad.title,
                url=ad.url,
                price=ad.price,
                description=ad.description,
            )
            self._advertisement_repository.create(record)
            self._record_ad_event(ad.url, "discovered_new")
            discovered.append(ad)
        return discovered

    async def synchronize_profile_ads(
        self, profile_name: str, advertisements: list[Ad]
    ) -> SearchSyncResult:
        started = time.monotonic()
        if self._test_mode:
            return SearchSyncResult(
                total_ads=len(advertisements),
                new_ads=list(advertisements),
                duplicates=0,
                edited=0,
                removed=0,
                duration_seconds=time.monotonic() - started,
            )

        now_iso = datetime.now(UTC).replace(microsecond=0).isoformat()
        seen_ids: set[int] = set()
        new_ads: list[Ad] = []
        duplicates = 0
        edited = 0

        with self._database_manager.get_connection() as connection:
            for ad in advertisements:
                self._record_ad_event(ad.url, "discovered_total", connection)
                sold_detected = self._is_sold(ad)
                status = "sold" if sold_detected else "active"
                fingerprint = self._fingerprint(ad)

                row = self._find_existing_row(connection, ad)
                if row is None:
                    cursor = connection.execute(
                        """
                        INSERT INTO advertisements (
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
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            ad.url,
                            ad.title,
                            ad.url,
                            ad.advertisement_id,
                            ad.price,
                            ad.description,
                            ad.seller,
                            ad.image,
                            ad.posting_date,
                            now_iso,
                            now_iso,
                            status,
                            fingerprint,
                        ),
                    )
                    lastrowid = cursor.lastrowid
                    if lastrowid is None:
                        raise RuntimeError("Failed to persist advertisement")
                    ad_id = int(lastrowid)
                    new_ads.append(ad)
                    self._record_ad_event(ad.url, "discovered_new", connection)
                    if sold_detected:
                        self._record_ad_event(ad.url, "sold_detected", connection)
                else:
                    ad_id = int(row["id"])
                    duplicates += 1
                    self._record_ad_event(ad.url, "duplicate_skipped", connection)
                    if (row["fingerprint"] or "") != fingerprint:
                        edited += 1
                        self._record_ad_event(ad.url, "edited", connection)
                    connection.execute(
                        """
                        UPDATE advertisements
                        SET
                            external_id = ?,
                            title = ?,
                            url = ?,
                            ad_identifier = ?,
                            price = ?,
                            description = ?,
                            seller = ?,
                            image = ?,
                            posting_date = ?,
                            last_seen_at = ?,
                            status = ?,
                            fingerprint = ?
                        WHERE id = ?
                        """,
                        (
                            ad.url,
                            ad.title,
                            ad.url,
                            ad.advertisement_id,
                            ad.price,
                            ad.description,
                            ad.seller,
                            ad.image,
                            ad.posting_date,
                            now_iso,
                            status,
                            fingerprint,
                            ad_id,
                        ),
                    )
                    if sold_detected and (row["status"] or "active") != "sold":
                        self._record_ad_event(ad.url, "sold_detected", connection)

                connection.execute(
                    """
                    INSERT INTO profile_advertisements (
                        profile_name,
                        advertisement_id,
                        first_seen_at,
                        last_seen_at,
                        status
                    ) VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(profile_name, advertisement_id) DO UPDATE SET
                        last_seen_at = excluded.last_seen_at,
                        status = excluded.status
                    """,
                    (profile_name, ad_id, now_iso, now_iso, status),
                )
                seen_ids.add(ad_id)

            removed_rows = connection.execute(
                """
                SELECT pa.advertisement_id, a.url
                FROM profile_advertisements pa
                JOIN advertisements a ON a.id = pa.advertisement_id
                WHERE pa.profile_name = ?
                  AND pa.status = 'active'
                """,
                (profile_name,),
            ).fetchall()

            removed_count = 0
            for row in removed_rows:
                if int(row["advertisement_id"]) in seen_ids:
                    continue
                removed_count += 1
                connection.execute(
                    """
                    UPDATE profile_advertisements
                    SET status = 'removed'
                    WHERE profile_name = ? AND advertisement_id = ?
                    """,
                    (profile_name, row["advertisement_id"]),
                )
                connection.execute(
                    """
                    UPDATE advertisements
                    SET status = 'removed'
                    WHERE id = ?
                    """,
                    (row["advertisement_id"],),
                )
                self._record_ad_event(str(row["url"]), "removed", connection)

            connection.commit()

        total_ads = len(advertisements)
        duration_seconds = time.monotonic() - started
        duplicate_rate = (duplicates / total_ads) if total_ads > 0 else 0.0
        new_ads_per_hour = self._new_ads_last_hour()

        self._set_metric(
            "search_average_duration_seconds",
            self._rolling_average("search_average_duration_seconds", duration_seconds),
        )
        self._set_metric("search_duplicate_rate", duplicate_rate)
        self._set_metric("search_new_ads_per_hour", float(new_ads_per_hour))

        return SearchSyncResult(
            total_ads=total_ads,
            new_ads=new_ads,
            duplicates=duplicates,
            edited=edited,
            removed=removed_count,
            duration_seconds=duration_seconds,
        )

    async def mark_last_seen_ad(self, search_id: int, advertisement_id: str) -> None:
        if self._test_mode:
            del search_id, advertisement_id
            return
        await self.update_search(search_id, last_seen_ad_id=advertisement_id)

    async def record_profile_query_stats(
        self,
        *,
        profile_name: str,
        query_stats: list[dict[str, object]],
    ) -> None:
        if not query_stats:
            return

        created_at = datetime.now(UTC).replace(microsecond=0).isoformat()
        with self._database_manager.get_connection() as connection:
            for stat in query_stats:
                connection.execute(
                    """
                    INSERT INTO profile_query_stats (
                        profile_name,
                        query,
                        ads_found,
                        ads_after_parser,
                        ads_after_merge,
                        ads_after_filters,
                        duplicates_removed,
                        final_notifications,
                        duration_seconds,
                        created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        profile_name,
                        str(stat.get("query", "")),
                        int(stat.get("ads_found", 0) or 0),
                        int(stat.get("ads_after_parser", 0) or 0),
                        int(stat.get("ads_after_merge", 0) or 0),
                        int(stat.get("ads_after_filters", 0) or 0),
                        int(stat.get("duplicates_removed", 0) or 0),
                        int(stat.get("final_notifications", 0) or 0),
                        float(stat.get("duration_seconds", 0.0) or 0.0),
                        created_at,
                    ),
                )
            connection.commit()

    def _record_ad_event(
        self,
        ad_url: str,
        event_type: str,
        connection: sqlite3.Connection | None = None,
    ) -> None:
        created_at = datetime.now(UTC).replace(microsecond=0).isoformat()
        if connection is not None:
            connection.execute(
                """
                INSERT INTO advertisement_events (ad_url, event_type, created_at)
                VALUES (?, ?, ?)
                """,
                (ad_url, event_type, created_at),
            )
            return
        with self._database_manager.get_connection() as db_connection:
            db_connection.execute(
                """
                INSERT INTO advertisement_events (ad_url, event_type, created_at)
                VALUES (?, ?, ?)
                """,
                (ad_url, event_type, created_at),
            )
            db_connection.commit()

    def _find_existing_row(self, connection: sqlite3.Connection, ad: Ad):
        row = connection.execute(
            "SELECT * FROM advertisements WHERE url = ? OR external_id = ? LIMIT 1",
            (ad.url, ad.url),
        ).fetchone()
        if row is not None:
            return row

        if ad.advertisement_id:
            row = connection.execute(
                "SELECT * FROM advertisements WHERE ad_identifier = ? LIMIT 1",
                (ad.advertisement_id,),
            ).fetchone()
            if row is not None:
                return row

        seller = (ad.seller or "").strip()
        if seller and ad.price is not None:
            row = connection.execute(
                """
                SELECT *
                FROM advertisements
                WHERE title = ?
                  AND COALESCE(seller, '') = ?
                  AND price = ?
                LIMIT 1
                """,
                (ad.title, seller, ad.price),
            ).fetchone()
            if row is not None:
                return row

        return None

    def _fingerprint(self, ad: Ad) -> str:
        payload = "|".join(
            [
                ad.title or "",
                ad.url or "",
                ad.advertisement_id or "",
                ad.seller or "",
                str(ad.price) if ad.price is not None else "",
                ad.description or "",
                ad.image or "",
            ]
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _is_sold(self, ad: Ad) -> bool:
        text = f"{ad.title or ''} {ad.description or ''}".lower()
        return "verkocht" in text or "sold" in text

    def _set_metric(self, key: str, value: float) -> None:
        with self._database_manager.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO runtime_metrics(key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value=excluded.value,
                    updated_at=excluded.updated_at
                """,
                (
                    key,
                    value,
                    datetime.now(UTC).replace(microsecond=0).isoformat(),
                ),
            )
            connection.commit()

    def _rolling_average(self, key: str, new_value: float) -> float:
        with self._database_manager.get_connection() as connection:
            row = connection.execute(
                "SELECT value FROM runtime_metrics WHERE key = ?",
                (key,),
            ).fetchone()
        if row is None:
            return new_value
        current = float(row["value"])
        return (current * 0.8) + (new_value * 0.2)

    def _new_ads_last_hour(self) -> int:
        with self._database_manager.get_connection() as connection:
            row = connection.execute("""
                SELECT COUNT(*) AS total
                FROM advertisement_events
                WHERE event_type = 'discovered_new'
                  AND created_at >= datetime('now', '-1 hour')
                """).fetchone()
        if row is None:
            return 0
        return int(row["total"])


@dataclass(slots=True)
class SearchSyncResult:
    total_ads: int
    new_ads: list[Ad]
    duplicates: int
    edited: int
    removed: int
    duration_seconds: float
