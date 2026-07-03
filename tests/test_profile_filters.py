from __future__ import annotations

from pathlib import Path

from dealbot.app import DealBotApp
from dealbot.core.config import Config
from dealbot.models.ad import Ad
from dealbot.profiles.manager import ProfileManager
from dealbot.profiles.models import Profile
from dealbot.storage.database import DatabaseManager


def test_category_slug_does_not_filter_out_matching_ads(tmp_path: Path) -> None:
    Config._instance = None
    db_path = tmp_path / "profile-filters.db"
    settings = Config(database_path=db_path)
    database = DatabaseManager(db_path=db_path)
    manager = ProfileManager(database)

    profile = Profile(
        name="cars",
        search_query="bmw",
        include_keywords=["bmw"],
        category="auto-s",
        telegram_enabled=True,
    )
    manager.save(profile)

    app = DealBotApp(settings=settings, profile_manager=manager)
    ads = [
        Ad(
            title="BMW 3-serie Touring",
            url="https://example.com/bmw-1",
            description="netjes onderhouden",
            price=9500.0,
            image="https://example.com/1.jpg",
        )
    ]

    filtered = app._apply_profile_filters(profile, ads)

    assert len(filtered) == 1
    assert filtered[0].title == "BMW 3-serie Touring"


def test_profile_filter_logging_includes_rejection_reason(tmp_path: Path, caplog) -> None:
    Config._instance = None
    db_path = tmp_path / "profile-filters-log.db"
    settings = Config(database_path=db_path)
    database = DatabaseManager(db_path=db_path)
    manager = ProfileManager(database)

    profile = Profile(
        name="scooters",
        search_query="piaggio zip sp",
        required_keywords=["zip", "sp"],
        price_max=3000,
    )
    manager.save(profile)

    app = DealBotApp(settings=settings, profile_manager=manager)
    ads = [
        Ad(
            title="Piaggio Zip",
            url="https://example.com/zip-1",
            description="mooie scooter",
            price=2500.0,
            seller="Seller A",
        )
    ]

    with caplog.at_level("INFO"):
        filtered, stats = app._apply_profile_filters(
            profile,
            ads,
            found_by_identity={app._ad_identity(ads[0]): ["piaggio zip sp"]},
            return_stats=True,
            log_decisions=True,
        )

    assert filtered == []
    assert stats["rejected_total"] == 1
    assert stats["rejected_by_reason"]["required keywords"] == 1
    assert any("Advertisement:" in record.message for record in caplog.records)
    assert any("FINAL RESULT:" in record.message for record in caplog.records)
    assert any("SKIPPED" in record.message for record in caplog.records)
