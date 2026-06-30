from __future__ import annotations

import json
from typing import Any

import yaml

from ..storage.database import DatabaseManager
from .models import Profile


class ProfileManager:
    def __init__(self, database_manager: DatabaseManager | None = None) -> None:
        self._database_manager = database_manager or DatabaseManager()
        self._database_manager.initialize()

    def validate(self, profile: Profile) -> None:
        if not profile.name.strip():
            raise ValueError("Profile name is required")
        if not profile.search_query.strip():
            raise ValueError("Search query is required")
        if profile.minimum_deal_score < 0 or profile.minimum_deal_score > 100:
            raise ValueError("minimum_deal_score must be between 0 and 100")
        if profile.minimum_price is not None and profile.minimum_price < 0:
            raise ValueError("minimum_price cannot be negative")
        if profile.maximum_price is not None and profile.maximum_price < 0:
            raise ValueError("maximum_price cannot be negative")
        if (
            profile.maximum_price is not None
            and profile.minimum_price is not None
            and profile.maximum_price < profile.minimum_price
        ):
            raise ValueError("maximum_price cannot be less than minimum_price")
        if profile.polling_interval <= 0:
            raise ValueError("polling_interval must be positive")
        if profile.maximum_advertisement_age <= 0:
            raise ValueError("maximum_advertisement_age must be positive")

    def save(self, profile: Profile) -> Profile:
        self.validate(profile)
        with self._database_manager.get_connection() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS profiles (
                    name TEXT PRIMARY KEY,
                    payload TEXT NOT NULL
                )
                """)
            connection.execute(
                "INSERT INTO profiles(name, payload) VALUES(?, ?) ON CONFLICT(name) DO UPDATE SET payload=excluded.payload",
                (profile.name, json.dumps(profile.to_dict())),
            )
            connection.commit()
        return profile

    def get(self, name: str) -> Profile | None:
        with self._database_manager.get_connection() as connection:
            row = connection.execute(
                "SELECT payload FROM profiles WHERE name = ?",
                (name,),
            ).fetchone()
        if row is None:
            return None
        payload = json.loads(row[0])
        return Profile(**payload)

    def list_enabled(self) -> list[Profile]:
        with self._database_manager.get_connection() as connection:
            rows = connection.execute(
                "SELECT payload FROM profiles WHERE json_extract(payload, '$.enabled') = 1"
            ).fetchall()
        return [Profile(**json.loads(row[0])) for row in rows]

    def delete(self, name: str) -> None:
        with self._database_manager.get_connection() as connection:
            connection.execute("DELETE FROM profiles WHERE name = ?", (name,))
            connection.commit()

    def export_json(self, profile: Profile) -> str:
        return json.dumps(profile.to_dict(), indent=2)

    def import_json(self, payload: str) -> Profile:
        data = json.loads(payload)
        return Profile(**data)

    def export_yaml(self, profile: Profile) -> str:
        return yaml.safe_dump(profile.to_dict(), sort_keys=False)

    def import_yaml(self, payload: str) -> Profile:
        data = yaml.safe_load(payload)
        if not isinstance(data, dict):
            raise ValueError("YAML payload must be a mapping")
        return Profile(**data)

    def run_enabled_profiles(
        self, pipeline: Any, context_factory: Any | None = None
    ) -> list[dict[str, Any]]:
        profiles = self.list_enabled()
        results: list[dict[str, Any]] = []
        for profile in profiles:
            context = {"profile": profile, "query": profile.search_query}
            if context_factory is not None:
                context = context_factory(profile)
            results.append(pipeline.run(context))
        return results
