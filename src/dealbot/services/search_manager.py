from __future__ import annotations

from datetime import UTC, datetime

from ..models.ad import Ad
from ..models.search import Search
from ..storage.database import DatabaseManager
from ..storage.repositories import (
    AdvertisementRecord,
    AdvertisementRepository,
    SearchRecord,
    SearchRepository,
)


class SearchManager:
    def __init__(self, database_manager: DatabaseManager | None = None) -> None:
        self._database_manager = database_manager or DatabaseManager()
        self._database_manager.initialize()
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

    async def mark_last_seen_ad(self, search_id: int, advertisement_id: str) -> None:
        await self.update_search(search_id, last_seen_ad_id=advertisement_id)

    def _record_ad_event(self, ad_url: str, event_type: str) -> None:
        with self._database_manager.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO advertisement_events (ad_url, event_type, created_at)
                VALUES (?, ?, ?)
                """,
                (
                    ad_url,
                    event_type,
                    datetime.now(UTC).replace(microsecond=0).isoformat(),
                ),
            )
            connection.commit()
