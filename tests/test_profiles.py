import pytest
import json

from dealbot.profiles.manager import ProfileManager
from dealbot.profiles.models import Profile
from dealbot.storage.database import DatabaseManager


def test_profile_validation_rejects_invalid_values() -> None:
    manager = ProfileManager(database_manager=DatabaseManager(db_path=":memory:"))
    profile = Profile(
        name="",
        search_query="",
        search_keywords=[],
        minimum_deal_score=101,
        radius_km=-1,
    )

    with pytest.raises(ValueError):
        manager.validate(profile)


def test_profile_validation_accepts_query_only_profiles() -> None:
    manager = ProfileManager(database_manager=DatabaseManager(db_path=":memory:"))
    profile = Profile(
        name="zip",
        queries=["piaggio zip", "zip sp"],
        required_keywords=["zip"],
    )

    manager.validate(profile)


def test_profile_manager_crud_and_active_listing(tmp_path) -> None:
    database_manager = DatabaseManager(db_path=tmp_path / "profiles.db")
    manager = ProfileManager(database_manager=database_manager)

    profile = Profile(
        name="phones",
        enabled=True,
        engine="marktplaats",
        search_query="iphone 14",
        search_keywords=["iphone", "14"],
        include_keywords=["iphone", "14"],
        exclude_keywords=["broken"],
        exact_phrases=["iphone 14"],
        category="phones",
        condition="used",
        location="Amsterdam",
        postal_code="1011AB",
        radius_km=20,
        minimum_score=80,
        price_min=50.0,
        price_max=200.0,
        telegram_enabled=True,
        notification_cooldown_minutes=10,
        ignore_older_than_hours=48,
        ignore_sellers_with_less_than_ads=2,
        ignore_without_images=True,
        ignore_without_price=True,
        notification_targets=["console"],
        polling_interval=60,
        maximum_advertisement_age=7,
        custom_tags=["tech"],
    )

    created = manager.create(profile)
    loaded = manager.get("phones")

    assert created.name == "phones"
    assert loaded is not None
    assert loaded.search_keywords == ["iphone", "14"]
    assert loaded.include_keywords == ["iphone", "14"]
    assert loaded.location == "Amsterdam"
    assert loaded.postal_code == "1011AB"
    assert loaded.radius_km == 20
    assert loaded.minimum_score == 80
    assert loaded.price_min == 50.0
    assert loaded.price_max == 200.0
    assert manager.list_active()[0].name == "phones"

    updated = manager.update(
        "phones",
        price_max=250.0,
        minimum_score=85,
        radius_km=30,
        include_keywords=["iphone", "pro"],
        location="Utrecht",
    )

    assert updated.minimum_score == 85
    assert updated.price_max == 250.0
    assert updated.radius_km == 30
    assert updated.location == "Utrecht"
    assert updated.effective_query() == "iphone 14"

    disabled = manager.disable("phones")
    assert disabled.enabled is False
    assert manager.list_active() == []

    enabled = manager.enable("phones")
    assert enabled.enabled is True
    assert [p.name for p in manager.list_active()] == ["phones"]

    manager.delete("phones")
    assert manager.get("phones") is None
    assert manager.list_all() == []


def test_profile_manager_supports_json_and_yaml_round_trip() -> None:
    manager = ProfileManager(database_manager=DatabaseManager(db_path=":memory:"))
    profile = Profile(name="cars", search_query="bmw", search_keywords=["bmw"])

    json_payload = manager.export_json(profile)
    yaml_payload = manager.export_yaml(profile)

    assert manager.import_json(json_payload).name == "cars"
    assert manager.import_yaml(yaml_payload).search_query == "bmw"


def test_profile_validation_rejects_invalid_price_range_location_radius_and_score() -> (
    None
):
    manager = ProfileManager(database_manager=DatabaseManager(db_path=":memory:"))

    with pytest.raises(ValueError):
        manager.validate(
            Profile(
                name="bad-price",
                search_query="iphone",
                search_keywords=["iphone"],
                include_keywords=["iphone"],
                price_min=200,
                price_max=100,
            )
        )

    with pytest.raises(ValueError):
        manager.validate(
            Profile(
                name="bad-location",
                search_query="iphone",
                search_keywords=["iphone"],
                include_keywords=["iphone"],
                location="   ",
            )
        )

    with pytest.raises(ValueError):
        manager.validate(
            Profile(
                name="bad-radius",
                search_query="iphone",
                search_keywords=["iphone"],
                include_keywords=["iphone"],
                radius_km=0,
            )
        )

    with pytest.raises(ValueError):
        manager.validate(
            Profile(
                name="bad-score",
                search_query="iphone",
                search_keywords=["iphone"],
                include_keywords=["iphone"],
                minimum_score=150,
            )
        )


def test_profile_validation_rejects_invalid_advanced_filters() -> None:
    manager = ProfileManager(database_manager=DatabaseManager(db_path=":memory:"))

    with pytest.raises(ValueError):
        manager.validate(
            Profile(
                name="bad-postal",
                include_keywords=["iphone"],
                postal_code="12",
            )
        )

    with pytest.raises(ValueError):
        manager.validate(
            Profile(
                name="bad-cooldown",
                include_keywords=["iphone"],
                notification_cooldown_minutes=-1,
            )
        )

    with pytest.raises(ValueError):
        manager.validate(
            Profile(
                name="bad-age",
                include_keywords=["iphone"],
                ignore_older_than_hours=0,
            )
        )


def test_profile_validation_rejects_duplicates_and_invalid_groups() -> None:
    manager = ProfileManager(database_manager=DatabaseManager(db_path=":memory:"))

    with pytest.raises(ValueError):
        manager.validate(
            Profile(
                name="dup-queries",
                queries=["zip sp", "ZIP   SP"],
            )
        )

    with pytest.raises(ValueError):
        manager.validate(
            Profile(
                name="dup-group-names",
                query_groups={"performance": ["zip sp"], " Performance ": ["zip stage6"]},
            )
        )

    with pytest.raises(ValueError):
        manager.validate(
            Profile(
                name="empty-group-name",
                query_groups={"   ": ["zip sp"]},
            )
        )


def test_profile_manager_rejects_invalid_json_and_missing_required_fields(tmp_path) -> None:
    database = DatabaseManager(db_path=tmp_path / "profiles.db")
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir(parents=True, exist_ok=True)

    invalid_json = profiles_dir / "invalid.json"
    invalid_json.write_text("{invalid", encoding="utf-8")

    manager = ProfileManager(database_manager=database, profiles_dir=profiles_dir)
    with pytest.raises(ValueError):
        manager.list_all()

    invalid_json.unlink()
    missing_required = profiles_dir / "missing_required.json"
    missing_required.write_text(json.dumps({"enabled": True}), encoding="utf-8")

    with pytest.raises(ValueError):
        manager.list_all()
