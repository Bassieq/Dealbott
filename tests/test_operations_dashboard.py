from __future__ import annotations

import json
from pathlib import Path

from dealbot.app import DealBotApp, main
from dealbot.core.config import Config
from dealbot.profiles.manager import ProfileManager
from dealbot.profiles.models import Profile
from dealbot.storage.database import DatabaseManager


def _reset_config_singleton() -> None:
    Config._instance = None


def test_status_command_shows_operations_dashboard(tmp_path: Path, capsys) -> None:
    _reset_config_singleton()
    db_path = tmp_path / "status.db"
    log_path = tmp_path / "dealbot.log"
    settings = Config(database_path=db_path, log_file=log_path)

    database = DatabaseManager(db_path=db_path)
    manager = ProfileManager(database_manager=database)
    manager.save(Profile(name="active", enabled=True, search_query="iphone"))
    manager.save(Profile(name="disabled", enabled=False, search_query="camera"))

    app = DealBotApp(settings=settings, profile_manager=manager)
    app.initialize()

    with database.get_connection() as connection:
        connection.execute(
            """
            INSERT INTO scheduler_workers (
                profile_name,
                status,
                restart_count,
                last_error,
                last_started_at,
                last_heartbeat_at,
                last_execution_at,
                next_execution_at,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
            """,
            (
                "active",
                "running",
                0,
                None,
                "2026-06-30T10:00:00+00:00",
                "2026-06-30T10:05:00+00:00",
                "2026-06-30T10:04:00+00:00",
                "2026-06-30T10:09:00+00:00",
            ),
        )
        connection.execute(
            """
            INSERT INTO http_request_log (
                source, url, success, response_time_ms, retries, status_code, error, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'))
            """,
            ("marktplaats", "https://www.marktplaats.nl", 1, 120.0, 1, 200, None),
        )
        connection.execute(
            "INSERT INTO runtime_metrics(key, value, updated_at) VALUES(?, ?, datetime('now'))",
            ("marktplaats_average_response_ms", 120.0),
        )
        connection.execute(
            "INSERT INTO runtime_metrics(key, value, updated_at) VALUES(?, ?, datetime('now'))",
            ("marktplaats_retry_count", 2),
        )
        connection.execute(
            "INSERT INTO runtime_metrics(key, value, updated_at) VALUES(?, ?, datetime('now'))",
            ("marktplaats_last_success_ts", 1700000000.0),
        )
        connection.execute(
            "INSERT INTO advertisement_events(ad_url, event_type, created_at) VALUES(?, ?, datetime('now'))",
            ("https://example.com/ad-1", "discovered_total"),
        )
        connection.execute(
            "INSERT INTO advertisement_events(ad_url, event_type, created_at) VALUES(?, ?, datetime('now'))",
            ("https://example.com/ad-1", "discovered_new"),
        )
        connection.execute(
            "INSERT INTO notification_history(profile_name, ad_url, status, detail, created_at) VALUES(?, ?, ?, ?, datetime('now'))",
            ("active", "https://example.com/ad-1", "sent", "ok"),
        )
        connection.commit()

    # Recreate config singleton used by CLI command entrypoint.
    _reset_config_singleton()
    Config(database_path=db_path, log_file=log_path)
    main(["status"])

    output = capsys.readouterr().out
    assert "DealBot Status" in output
    assert "Profiles:" in output
    assert "Scheduler:" in output
    assert "Marktplaats:" in output
    assert "Advertisements:" in output
    assert "Telegram:" in output
    assert "Database:" in output
    assert "System:" in output


def test_logs_command_shows_last_100_lines(tmp_path: Path, capsys) -> None:
    _reset_config_singleton()
    db_path = tmp_path / "logs.db"
    log_path = tmp_path / "dealbot.log"
    lines = [f"line-{index}" for index in range(150)]
    log_path.write_text("\n".join(lines), encoding="utf-8")

    Config(database_path=db_path, log_file=log_path)
    main(["logs"])

    output = capsys.readouterr().out
    assert "line-0" not in output
    assert "line-49" not in output
    assert "line-50" in output
    assert "line-149" in output


def test_metrics_command_exports_json(tmp_path: Path, capsys) -> None:
    _reset_config_singleton()
    db_path = tmp_path / "metrics.db"
    log_path = tmp_path / "dealbot.log"
    settings = Config(database_path=db_path, log_file=log_path)
    app = DealBotApp(settings=settings)
    app.initialize()

    with app.database.get_connection() as connection:
        connection.execute(
            "INSERT INTO runtime_metrics(key, value, updated_at) VALUES(?, ?, datetime('now'))",
            ("ads_found", 42.0),
        )
        connection.commit()

    _reset_config_singleton()
    Config(database_path=db_path, log_file=log_path)
    main(["metrics"])

    output = capsys.readouterr().out
    payload = json.loads(output)
    assert "ads_found" in payload
    assert payload["ads_found"]["value"] == 42.0


def test_metrics_persist_across_restart(tmp_path: Path) -> None:
    _reset_config_singleton()
    db_path = tmp_path / "restart-metrics.db"
    log_path = tmp_path / "dealbot.log"
    settings = Config(database_path=db_path, log_file=log_path)

    first_app = DealBotApp(settings=settings)
    first_app.initialize()
    first_app._increment_metric("ads_found", 3)

    _reset_config_singleton()
    second_settings = Config(database_path=db_path, log_file=log_path)
    second_app = DealBotApp(settings=second_settings)
    payload = second_app.metrics_payload()

    assert payload["ads_found"]["value"] >= 3.0
