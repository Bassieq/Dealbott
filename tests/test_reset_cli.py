from __future__ import annotations

from pathlib import Path

from dealbot.app import main
from dealbot.core.config import Config
from dealbot.profiles.manager import ProfileManager
from dealbot.profiles.models import Profile
from dealbot.storage.database import DatabaseManager


def _reset_config_singleton() -> None:
    Config._instance = None


def _seed_reset_data(database: DatabaseManager) -> None:
    with database.get_connection() as connection:
        connection.execute(
            """
            INSERT INTO advertisements(
                external_id,
                title,
                url,
                ad_identifier,
                price,
                description,
                first_seen_at,
                last_seen_at,
                last_notified_at,
                status
            ) VALUES (?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'), datetime('now'), ?)
            """,
            (
                "https://example.com/ad-1",
                "Ad 1",
                "https://example.com/ad-1",
                "ad-1",
                100.0,
                "desc",
                "active",
            ),
        )
        ad_row = connection.execute(
            "SELECT id FROM advertisements WHERE external_id = ?",
            ("https://example.com/ad-1",),
        ).fetchone()
        assert ad_row is not None

        connection.execute(
            "INSERT INTO searches(query, location, max_results, last_seen_ad_id) VALUES(?, ?, ?, ?)",
            ("iphone", "Amsterdam", 10, "https://example.com/ad-1"),
        )
        connection.execute(
            "INSERT INTO profile_advertisements(profile_name, advertisement_id, first_seen_at, last_seen_at, status) VALUES(?, ?, datetime('now'), datetime('now'), ?)",
            ("phones", int(ad_row["id"]), "active"),
        )
        connection.execute(
            "INSERT INTO notification_history(profile_name, ad_url, status, detail, created_at) VALUES(?, ?, ?, ?, datetime('now'))",
            ("phones", "https://example.com/ad-1", "sent", "ok"),
        )
        connection.execute(
            "INSERT INTO notified_ads(profile_name, ad_url, notified_at) VALUES(?, ?, datetime('now'))",
            ("phones", "https://example.com/ad-1"),
        )
        connection.execute(
            "INSERT INTO runtime_metrics(key, value, updated_at) VALUES(?, ?, datetime('now'))",
            ("ads_found", 5.0),
        )
        connection.execute(
            "INSERT INTO http_request_log(source, url, success, response_time_ms, retries, status_code, error, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, datetime('now'))",
            ("marktplaats", "https://example.com", 1, 100.0, 0, 200, None),
        )
        connection.execute(
            "INSERT INTO advertisement_events(ad_url, event_type, created_at) VALUES(?, ?, datetime('now'))",
            ("https://example.com/ad-1", "discovered_new"),
        )
        connection.execute(
            "INSERT INTO profile_test_runs(profile_name, ads_found, ads_after_filters, ads_would_notify, created_at) VALUES(?, ?, ?, ?, datetime('now'))",
            ("phones", 1, 1, 1),
        )
        connection.commit()


def _count(connection, table: str) -> int:
    row = connection.execute(f"SELECT COUNT(*) AS total FROM {table}").fetchone()
    assert row is not None
    return int(row["total"])


def test_reset_ads_deletes_ads_and_resets_duplicate_state(tmp_path: Path, capsys) -> None:
    _reset_config_singleton()
    db_path = tmp_path / "reset-ads.db"
    Config(database_path=db_path)
    database = DatabaseManager(db_path=db_path)
    database.initialize()
    ProfileManager(database).save(Profile(name="phones", search_query="iphone"))
    _seed_reset_data(database)

    main(["reset", "ads", "--force"])

    output = capsys.readouterr().out
    assert "Reset ads complete:" in output

    with database.get_connection() as connection:
        assert _count(connection, "advertisements") == 0
        assert _count(connection, "profile_advertisements") == 0
        row = connection.execute(
            "SELECT last_seen_ad_id FROM searches LIMIT 1"
        ).fetchone()
        assert row is not None
        assert row["last_seen_ad_id"] is None
        assert _count(connection, "profiles") == 1


def test_reset_notifications_clears_history_and_cooldown(tmp_path: Path, capsys) -> None:
    _reset_config_singleton()
    db_path = tmp_path / "reset-notifications.db"
    Config(database_path=db_path)
    database = DatabaseManager(db_path=db_path)
    database.initialize()
    ProfileManager(database).save(Profile(name="phones", search_query="iphone"))
    _seed_reset_data(database)

    main(["reset", "notifications", "--force"])

    output = capsys.readouterr().out
    assert "Reset notifications complete:" in output

    with database.get_connection() as connection:
        assert _count(connection, "notification_history") == 0
        assert _count(connection, "notified_ads") == 0
        row = connection.execute(
            "SELECT last_notified_at FROM advertisements LIMIT 1"
        ).fetchone()
        assert row is not None
        assert row["last_notified_at"] is None
        assert _count(connection, "profiles") == 1


def test_reset_metrics_clears_runtime_counters(tmp_path: Path, capsys) -> None:
    _reset_config_singleton()
    db_path = tmp_path / "reset-metrics.db"
    Config(database_path=db_path)
    database = DatabaseManager(db_path=db_path)
    database.initialize()
    ProfileManager(database).save(Profile(name="phones", search_query="iphone"))
    _seed_reset_data(database)

    main(["reset", "metrics", "--force"])

    output = capsys.readouterr().out
    assert "Reset metrics complete:" in output

    with database.get_connection() as connection:
        assert _count(connection, "runtime_metrics") == 0
        assert _count(connection, "advertisement_events") == 0
        assert _count(connection, "http_request_log") == 0
        assert _count(connection, "profile_test_runs") == 0
        assert _count(connection, "profiles") == 1


def test_reset_all_resets_everything_but_keeps_profiles(tmp_path: Path, capsys) -> None:
    _reset_config_singleton()
    db_path = tmp_path / "reset-all.db"
    Config(database_path=db_path)
    database = DatabaseManager(db_path=db_path)
    database.initialize()
    manager = ProfileManager(database)
    manager.save(Profile(name="phones", search_query="iphone"))
    manager.save(Profile(name="laptops", search_query="macbook"))
    _seed_reset_data(database)

    main(["reset", "all", "--force"])

    output = capsys.readouterr().out
    assert "Reset all complete." in output

    with database.get_connection() as connection:
        assert _count(connection, "advertisements") == 0
        assert _count(connection, "profile_advertisements") == 0
        assert _count(connection, "notification_history") == 0
        assert _count(connection, "notified_ads") == 0
        assert _count(connection, "runtime_metrics") == 0
        assert _count(connection, "advertisement_events") == 0
        assert _count(connection, "http_request_log") == 0
        assert _count(connection, "profile_test_runs") == 0
        assert _count(connection, "profiles") == 2


def test_reset_requires_confirmation_without_force(tmp_path: Path, monkeypatch, capsys) -> None:
    _reset_config_singleton()
    db_path = tmp_path / "reset-confirm.db"
    Config(database_path=db_path)
    database = DatabaseManager(db_path=db_path)
    database.initialize()
    ProfileManager(database).save(Profile(name="phones", search_query="iphone"))
    _seed_reset_data(database)

    monkeypatch.setattr("builtins.input", lambda _: "no")
    main(["reset", "ads"])

    output = capsys.readouterr().out
    assert "Reset cancelled." in output

    with database.get_connection() as connection:
        assert _count(connection, "advertisements") == 1
        assert _count(connection, "profiles") == 1


def test_reset_all_without_force_accepts_explicit_confirmation(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    _reset_config_singleton()
    db_path = tmp_path / "reset-confirm-yes.db"
    Config(database_path=db_path)
    database = DatabaseManager(db_path=db_path)
    database.initialize()
    ProfileManager(database).save(Profile(name="phones", search_query="iphone"))
    _seed_reset_data(database)

    monkeypatch.setattr("builtins.input", lambda _: "yes")
    main(["reset", "all"])

    output = capsys.readouterr().out
    assert "Reset all complete." in output

    with database.get_connection() as connection:
        assert _count(connection, "advertisements") == 0
        assert _count(connection, "profiles") == 1
