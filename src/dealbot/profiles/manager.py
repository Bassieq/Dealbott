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

    def _ensure_table(self) -> None:
        with self._database_manager.get_connection() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS profiles (
                    name TEXT PRIMARY KEY,
                    payload TEXT NOT NULL
                )
                """)
            connection.commit()

    def _normalize_profile(self, profile: Profile) -> Profile:
        name = profile.name.strip()
        search_keywords = [keyword.strip() for keyword in profile.search_keywords]
        search_keywords = [keyword for keyword in search_keywords if keyword]
        include_keywords = [keyword.strip() for keyword in profile.include_keywords]
        include_keywords = [keyword for keyword in include_keywords if keyword]
        if not include_keywords:
            include_keywords = list(search_keywords)

        exact_phrases = [phrase.strip() for phrase in profile.exact_phrases]
        exact_phrases = [phrase for phrase in exact_phrases if phrase]

        search_query = profile.search_query.strip()
        if not search_query:
            composed_terms = [
                *include_keywords,
                *[f'"{phrase}"' for phrase in exact_phrases],
            ]
            search_query = " ".join(composed_terms).strip()

        if not search_keywords and include_keywords:
            search_keywords = list(include_keywords)
        if not include_keywords and search_query:
            include_keywords = [
                part
                for part in search_query.split()
                if part and not part.startswith('"')
            ]

        location = profile.location
        if location is None and profile.allowed_locations:
            location = profile.allowed_locations[0]
        location = location.strip() if isinstance(location, str) else None
        if location == "":
            location = None

        postal_code = profile.postal_code
        if postal_code is not None:
            postal_code = postal_code.strip().upper()
            if postal_code == "":
                postal_code = None

        allowed_locations = list(profile.allowed_locations)
        if location is not None:
            allowed_locations = [location]

        minimum_score = (
            profile.minimum_score
            if profile.minimum_score is not None
            else profile.minimum_deal_score
        )
        price_min = (
            profile.price_min
            if profile.price_min is not None
            else profile.minimum_price
        )
        price_max = (
            profile.price_max
            if profile.price_max is not None
            else profile.maximum_price
        )

        category = (
            profile.category.strip() if isinstance(profile.category, str) else None
        )
        if category == "":
            category = None
        condition = (
            profile.condition.strip() if isinstance(profile.condition, str) else None
        )
        if condition == "":
            condition = None

        return Profile(
            name=name,
            enabled=profile.enabled,
            engine=profile.engine,
            search_query=search_query,
            search_keywords=search_keywords,
            include_keywords=include_keywords,
            exclude_keywords=[
                keyword.strip()
                for keyword in profile.exclude_keywords
                if keyword.strip()
            ],
            exact_phrases=exact_phrases,
            category=category,
            condition=condition,
            location=location,
            postal_code=postal_code,
            radius_km=profile.radius_km,
            minimum_deal_score=minimum_score,
            minimum_score=minimum_score,
            telegram_enabled=profile.telegram_enabled,
            notification_cooldown_minutes=profile.notification_cooldown_minutes,
            minimum_price=price_min,
            maximum_price=price_max,
            price_min=price_min,
            price_max=price_max,
            ignore_older_than_hours=profile.ignore_older_than_hours,
            ignore_sellers_with_less_than_ads=profile.ignore_sellers_with_less_than_ads,
            ignore_without_images=profile.ignore_without_images,
            ignore_without_price=profile.ignore_without_price,
            allowed_locations=allowed_locations,
            notification_targets=list(profile.notification_targets),
            polling_interval=profile.polling_interval,
            maximum_advertisement_age=profile.maximum_advertisement_age,
            custom_tags=list(profile.custom_tags),
        )

    def validate(self, profile: Profile) -> None:
        if profile.location is not None and not profile.location.strip():
            raise ValueError("location cannot be empty")

        normalized = self._normalize_profile(profile)

        if not normalized.name:
            raise ValueError("Profile name is required")
        if not normalized.include_keywords and not normalized.exact_phrases:
            raise ValueError("At least one include keyword or exact phrase is required")
        if normalized.minimum_score is not None and (
            normalized.minimum_score < 0 or normalized.minimum_score > 100
        ):
            raise ValueError("minimum_score must be between 0 and 100")
        if normalized.minimum_price is not None and normalized.minimum_price < 0:
            raise ValueError("minimum_price cannot be negative")
        if normalized.maximum_price is not None and normalized.maximum_price < 0:
            raise ValueError("maximum_price cannot be negative")
        if (
            normalized.maximum_price is not None
            and normalized.minimum_price is not None
            and normalized.maximum_price < normalized.minimum_price
        ):
            raise ValueError("maximum_price cannot be less than minimum_price")
        if normalized.postal_code is not None and len(normalized.postal_code) < 4:
            raise ValueError("postal_code must contain at least 4 characters")
        if normalized.radius_km is not None and normalized.radius_km <= 0:
            raise ValueError("radius_km must be positive")
        if (
            normalized.notification_cooldown_minutes is not None
            and normalized.notification_cooldown_minutes < 0
        ):
            raise ValueError("notification_cooldown_minutes cannot be negative")
        if (
            normalized.ignore_older_than_hours is not None
            and normalized.ignore_older_than_hours <= 0
        ):
            raise ValueError("ignore_older_than_hours must be positive")
        if (
            normalized.ignore_sellers_with_less_than_ads is not None
            and normalized.ignore_sellers_with_less_than_ads < 0
        ):
            raise ValueError("ignore_sellers_with_less_than_ads cannot be negative")
        if normalized.polling_interval <= 0:
            raise ValueError("polling_interval must be positive")
        if normalized.maximum_advertisement_age <= 0:
            raise ValueError("maximum_advertisement_age must be positive")

    def create(self, profile: Profile) -> Profile:
        normalized = self._normalize_profile(profile)
        self.validate(normalized)
        self._ensure_table()
        with self._database_manager.get_connection() as connection:
            connection.execute(
                "INSERT INTO profiles(name, payload) VALUES(?, ?)",
                (normalized.name, json.dumps(normalized.to_dict())),
            )
            connection.commit()
        return normalized

    def update(self, name: str, **changes: Any) -> Profile:
        existing = self.get(name)
        if existing is None:
            raise LookupError(f"Profile '{name}' not found")
        merged = Profile(**{**existing.to_dict(), **changes})
        normalized = self._normalize_profile(merged)
        self.validate(normalized)
        with self._database_manager.get_connection() as connection:
            connection.execute(
                "UPDATE profiles SET payload = ? WHERE name = ?",
                (json.dumps(normalized.to_dict()), name),
            )
            connection.commit()
        if normalized.name != name:
            with self._database_manager.get_connection() as connection:
                connection.execute(
                    "UPDATE profiles SET name = ? WHERE name = ?",
                    (normalized.name, name),
                )
                connection.commit()
        return normalized

    def save(self, profile: Profile) -> Profile:
        normalized = self._normalize_profile(profile)
        self.validate(normalized)
        self._ensure_table()
        with self._database_manager.get_connection() as connection:
            connection.execute(
                "INSERT INTO profiles(name, payload) VALUES(?, ?) ON CONFLICT(name) DO UPDATE SET payload=excluded.payload",
                (normalized.name, json.dumps(normalized.to_dict())),
            )
            connection.commit()
        return normalized

    def get(self, name: str) -> Profile | None:
        self._ensure_table()
        with self._database_manager.get_connection() as connection:
            row = connection.execute(
                "SELECT payload FROM profiles WHERE name = ?",
                (name,),
            ).fetchone()
        if row is None:
            return None
        payload = json.loads(row[0])
        return self._normalize_profile(Profile(**payload))

    def list_all(self) -> list[Profile]:
        self._ensure_table()
        with self._database_manager.get_connection() as connection:
            rows = connection.execute(
                "SELECT payload FROM profiles ORDER BY name"
            ).fetchall()
        return [self._normalize_profile(Profile(**json.loads(row[0]))) for row in rows]

    def list_enabled(self) -> list[Profile]:
        self._ensure_table()
        with self._database_manager.get_connection() as connection:
            rows = connection.execute(
                "SELECT payload FROM profiles WHERE json_extract(payload, '$.enabled') = 1"
            ).fetchall()
        return [self._normalize_profile(Profile(**json.loads(row[0]))) for row in rows]

    def list_active(self) -> list[Profile]:
        return self.list_enabled()

    def set_enabled(self, name: str, enabled: bool) -> Profile:
        updated = self.update(name, enabled=enabled)
        return updated

    def enable(self, name: str) -> Profile:
        return self.set_enabled(name, True)

    def disable(self, name: str) -> Profile:
        return self.set_enabled(name, False)

    def delete(self, name: str) -> None:
        self._ensure_table()
        with self._database_manager.get_connection() as connection:
            connection.execute("DELETE FROM profiles WHERE name = ?", (name,))
            connection.commit()

    def export_json(self, profile: Profile) -> str:
        return json.dumps(profile.to_dict(), indent=2)

    def import_json(self, payload: str) -> Profile:
        data = json.loads(payload)
        return self._normalize_profile(Profile(**data))

    def export_yaml(self, profile: Profile) -> str:
        return yaml.safe_dump(profile.to_dict(), sort_keys=False)

    def import_yaml(self, payload: str) -> Profile:
        data = yaml.safe_load(payload)
        if not isinstance(data, dict):
            raise ValueError("YAML payload must be a mapping")
        return self._normalize_profile(Profile(**data))

    def run_enabled_profiles(
        self, pipeline: Any, context_factory: Any | None = None
    ) -> list[dict[str, Any]]:
        profiles = self.list_active()
        results: list[dict[str, Any]] = []
        for profile in profiles:
            context = {"profile": profile, "query": profile.effective_query()}
            if context_factory is not None:
                context = context_factory(profile)
            results.append(pipeline.run(context))
        return results
