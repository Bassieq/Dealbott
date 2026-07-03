import pytest

from dealbot.models.ad import Ad
from dealbot.models.search import Search
from dealbot.services.search_manager import SearchManager
from dealbot.storage.database import DatabaseManager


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

    sync_first = await manager.synchronize_profile_ads(
        "phones",
        [
            Ad(
                title="iPhone X",
                url="https://example.com/a",
                advertisement_id="111",
                seller="seller-a",
                price=300.0,
                description="clean",
            ),
            Ad(
                title="iPhone X",
                url="https://example.com/b",
                advertisement_id="222",
                seller="seller-b",
                price=280.0,
                description="great",
            ),
        ],
    )
    assert sync_first.total_ads == 2
    assert len(sync_first.new_ads) == 2
    assert sync_first.duplicates == 0
    assert sync_first.edited == 0
    assert sync_first.removed == 0

    # Same ad id should be treated as duplicate, changed content should be edited.
    sync_second = await manager.synchronize_profile_ads(
        "phones",
        [
            Ad(
                title="iPhone X refreshed",
                url="https://example.com/a-changed",
                advertisement_id="111",
                seller="seller-a",
                price=305.0,
                description="updated",
            )
        ],
    )
    assert sync_second.total_ads == 1
    assert len(sync_second.new_ads) == 0
    assert sync_second.duplicates == 1
    assert sync_second.edited == 1
    assert sync_second.removed == 1

    # Same title+seller+price should be treated as duplicate even with new URL.
    sync_third = await manager.synchronize_profile_ads(
        "phones",
        [
            Ad(
                title="iPhone X refreshed",
                url="https://example.com/canonical-new-url",
                seller="seller-a",
                price=305.0,
                description="updated",
            )
        ],
    )
    assert sync_third.duplicates >= 1

    await manager.delete_search(created.id)
    assert await manager.list_searches() == []


@pytest.mark.asyncio
async def test_search_manager_test_mode_disables_duplicates_and_last_seen(tmp_path):
    database_manager = DatabaseManager(db_path=tmp_path / "testmode.db")
    manager = SearchManager(database_manager=database_manager, test_mode=True)

    sync = await manager.synchronize_profile_ads(
        "phones",
        [
            Ad(title="iPhone X", url="https://example.com/a", price=300.0),
            Ad(title="iPhone X", url="https://example.com/a", price=300.0),
        ],
    )

    assert sync.total_ads == 2
    assert len(sync.new_ads) == 2
    assert sync.duplicates == 0

    search = Search(query="iphone", location="Amsterdam", max_results=5)
    created = await manager.add_search(search)
    await manager.mark_last_seen_ad(created.id, "https://example.com/a")
    persisted = await manager.list_searches()
    assert persisted[0].last_seen_ad_id is None
