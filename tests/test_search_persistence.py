import pytest

from dealbot.models.ad import Ad
from dealbot.models.search import Search
from dealbot.services.search_manager import SearchManager
from dealbot.storage.database import DatabaseManager
from dealbot.storage.repositories import SearchRecord


@pytest.mark.asyncio
async def test_search_manager_persists_searches_and_ads(tmp_path):
    database_manager = DatabaseManager(db_path=tmp_path / "persistence.db")
    manager = SearchManager(database_manager=database_manager)

    search = Search(query="iphone", location="Amsterdam", max_results=5)
    created = await manager.add_search(search)

    assert created.id is not None
    searches = await manager.list_searches()
    assert len(searches) == 1
    assert searches[0].query == "iphone"

    await manager.update_search(created.id, location="Rotterdam")
    updated = await manager.list_searches()
    assert updated[0].location == "Rotterdam"

    ads = [Ad(title="iPhone X", url="https://example.com/1", price=300.0)]
    discovered = await manager.record_discovered_ads(created.id, ads)
    assert discovered == ads

    duplicate = [Ad(title="iPhone X", url="https://example.com/1", price=300.0)]
    second_run = await manager.record_discovered_ads(created.id, duplicate)
    assert second_run == []

    await manager.mark_last_seen_ad(created.id, "https://example.com/1")
    persisted = await manager.list_searches()
    assert persisted[0].last_seen_ad_id == "https://example.com/1"

    await manager.delete_search(created.id)
    assert await manager.list_searches() == []
