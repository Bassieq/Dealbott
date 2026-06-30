import pytest

from dealbot.profiles.manager import ProfileManager
from dealbot.profiles.models import Profile
from dealbot.storage.database import DatabaseManager


def test_profile_validation_rejects_invalid_values() -> None:
    manager = ProfileManager(database_manager=DatabaseManager(db_path=":memory:"))
    profile = Profile(name="", search_query="", minimum_deal_score=101)

    with pytest.raises(ValueError):
        manager.validate(profile)


def test_profile_manager_persists_and_lists_enabled_profiles(tmp_path) -> None:
    database_manager = DatabaseManager(db_path=tmp_path / "profiles.db")
    manager = ProfileManager(database_manager=database_manager)

    profile = Profile(
        name="phones",
        enabled=True,
        engine="marktplaats",
        search_query="iphone",
        minimum_deal_score=80,
        minimum_price=50.0,
        maximum_price=200.0,
        allowed_locations=["Amsterdam"],
        notification_targets=["console"],
        polling_interval=60,
        maximum_advertisement_age=7,
        custom_tags=["tech"],
    )

    saved = manager.save(profile)
    loaded = manager.get("phones")

    assert saved.name == "phones"
    assert loaded is not None
    assert loaded.search_query == "iphone"
    assert manager.list_enabled()[0].name == "phones"


def test_profile_manager_supports_json_and_yaml_round_trip() -> None:
    manager = ProfileManager(database_manager=DatabaseManager(db_path=":memory:"))
    profile = Profile(name="cars", search_query="bmw")

    json_payload = manager.export_json(profile)
    yaml_payload = manager.export_yaml(profile)

    assert manager.import_json(json_payload).name == "cars"
    assert manager.import_yaml(yaml_payload).search_query == "bmw"
