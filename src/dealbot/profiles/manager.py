from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from ..storage.database import DatabaseManager
from .models import Profile


class ProfileManager:
    def __init__(
        self,
        database_manager: DatabaseManager | None = None,
        profiles_dir: str | Path | None = None,
    ) -> None:
        self._database_manager = database_manager or DatabaseManager()
        self._database_manager.initialize()
        if profiles_dir is None:
            profiles_dir = self._database_manager.db_path.parent / "profiles"
        self._profiles_dir = Path(profiles_dir)
        self._profiles_dir.mkdir(parents=True, exist_ok=True)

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
        priority = int(profile.priority)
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
        categories = [value.strip() for value in profile.categories if value.strip()]
        if not categories and category:
            categories = [category]
        if categories and category is None:
            category = categories[0]

        queries = [value.strip() for value in profile.queries if value.strip()]
        if not queries and search_query:
            queries = [search_query]

        query_groups = self._normalize_group_mapping(profile.query_groups)
        keyword_groups = self._normalize_group_mapping(profile.keyword_groups)
        vehicle_brands = [item.strip() for item in profile.vehicle_brands if item.strip()]
        vehicle_models = [item.strip() for item in profile.vehicle_models if item.strip()]
        engine_types = [item.strip() for item in profile.engine_types if item.strip()]
        condition = (
            profile.condition.strip() if isinstance(profile.condition, str) else None
        )
        if condition == "":
            condition = None

        return Profile(
            name=name,
            enabled=profile.enabled,
            engine=profile.engine,
            priority=priority,
            vehicle_brands=vehicle_brands,
            vehicle_models=vehicle_models,
            engine_types=engine_types,
            search_query=search_query,
            queries=queries,
            search_keywords=search_keywords,
            include_keywords=include_keywords,
            exclude_keywords=[
                keyword.strip()
                for keyword in profile.exclude_keywords
                if keyword.strip()
            ],
            exact_phrases=exact_phrases,
            required_keywords=[item.strip() for item in profile.required_keywords if item.strip()],
            optional_keywords=[item.strip() for item in profile.optional_keywords if item.strip()],
            required_parts=[item.strip() for item in profile.required_parts if item.strip()],
            required_models=[item.strip() for item in profile.required_models if item.strip()],
            required_brands=[item.strip() for item in profile.required_brands if item.strip()],
            category=category,
            categories=categories,
            condition=condition,
            minimum_year=profile.minimum_year,
            maximum_year=profile.maximum_year,
            minimum_cc=profile.minimum_cc,
            maximum_cc=profile.maximum_cc,
            query_groups=query_groups,
            keyword_groups=keyword_groups,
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
            source=profile.source,
        )

    def _normalize_group_mapping(self, groups: dict[str, Any]) -> dict[str, list[str]]:
        normalized: dict[str, list[str]] = {}
        if not isinstance(groups, dict):
            return normalized

        for group_name, values in groups.items():
            if not isinstance(group_name, str):
                continue
            flattened: list[str] = []
            if isinstance(values, list):
                candidates = values
            elif isinstance(values, dict):
                candidates = []
                for key in ("queries", "terms", "keywords"):
                    candidate_values = values.get(key, [])
                    if isinstance(candidate_values, list):
                        candidates.extend(candidate_values)
            else:
                candidates = [values]

            for entry in candidates:
                if not isinstance(entry, str):
                    continue
                clean = entry.strip()
                if clean:
                    flattened.append(clean)
            if flattened:
                normalized[group_name.strip()] = flattened

        return normalized

    def validate(self, profile: Profile) -> None:
        if profile.location is not None and not profile.location.strip():
            raise ValueError("location cannot be empty")

        self._validate_group_names(profile.query_groups, "query_groups")
        self._validate_group_names(profile.keyword_groups, "keyword_groups")

        normalized = self._normalize_profile(profile)

        self._validate_no_duplicates(normalized.queries, "queries")
        self._validate_no_duplicates(normalized.include_keywords, "include_keywords")
        self._validate_no_duplicates(normalized.exclude_keywords, "exclude_keywords")
        self._validate_no_duplicates(normalized.required_keywords, "required_keywords")
        self._validate_no_duplicates(normalized.optional_keywords, "optional_keywords")
        self._validate_no_duplicates(normalized.vehicle_brands, "vehicle_brands")
        self._validate_no_duplicates(normalized.vehicle_models, "vehicle_models")
        self._validate_no_duplicates(normalized.engine_types, "engine_types")

        for group_name, values in normalized.query_groups.items():
            if not values:
                raise ValueError(f"query group '{group_name}' cannot be empty")
            self._validate_no_duplicates(values, f"query_groups.{group_name}")
        for group_name, values in normalized.keyword_groups.items():
            if not values:
                raise ValueError(f"keyword group '{group_name}' cannot be empty")
            self._validate_no_duplicates(values, f"keyword_groups.{group_name}")

        grouped_queries = normalized.effective_query_groups()
        if normalized.query_groups and not grouped_queries:
            raise ValueError("query_groups cannot be empty")

        all_queries: list[str] = []
        for values in grouped_queries.values():
            all_queries.extend(values)
        if all_queries:
            self._validate_no_duplicates(all_queries, "effective queries")

        if not normalized.name:
            raise ValueError("Profile name is required")
        if (
            not normalized.queries
            and not normalized.include_keywords
            and not normalized.exact_phrases
            and not normalized.effective_query()
        ):
            raise ValueError(
                "At least one query, include keyword or exact phrase is required"
            )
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
        if not normalized.effective_queries():
            raise ValueError(
                "At least one query, query group, include keyword or exact phrase is required"
            )

    def _validate_no_duplicates(self, values: list[str], label: str) -> None:
        seen: set[str] = set()
        for value in values:
            marker = " ".join(str(value).split()).strip().lower()
            if not marker:
                continue
            if marker in seen:
                raise ValueError(f"Duplicate value in {label}: {value}")
            seen.add(marker)

    def _validate_group_names(self, groups: dict[str, Any], label: str) -> None:
        if not isinstance(groups, dict):
            return
        seen: set[str] = set()
        for raw_name in groups.keys():
            name = str(raw_name).strip()
            if not name:
                raise ValueError(f"{label} contains an empty group name")
            marker = " ".join(name.split()).lower()
            if marker in seen:
                raise ValueError(
                    f"{label} contains duplicate group name after normalization: {name}"
                )
            seen.add(marker)

    def create(self, profile: Profile) -> Profile:
        normalized = self._normalize_profile(profile)
        self.validate(normalized)
        profile_path = self._profile_path(normalized.name)
        if profile_path.exists():
            raise ValueError(f"Profile '{normalized.name}' already exists")
        self._write_profile_file(normalized)
        return normalized

    def update(self, name: str, **changes: Any) -> Profile:
        existing = self.get(name)
        if existing is None:
            raise LookupError(f"Profile '{name}' not found")
        merged = Profile(**{**existing.to_dict(), **changes})
        normalized = self._normalize_profile(merged)
        self.validate(normalized)
        old_path = self._profile_path(name)
        if normalized.name != name and old_path.exists():
            old_path.unlink()
            self._delete_legacy_database_profile(name)
        self._write_profile_file(normalized)
        return normalized

    def save(self, profile: Profile) -> Profile:
        normalized = self._normalize_profile(profile)
        self.validate(normalized)
        self._write_profile_file(normalized)
        return normalized

    def get(self, name: str) -> Profile | None:
        profile_path = self._find_profile_path_by_name(name)
        if not profile_path.exists():
            return None
        payload = self._read_profile_file(profile_path)
        profile = self._normalize_profile(Profile(**payload))
        return Profile(**{**profile.to_dict(), "source": str(profile_path)})

    def list_all(self) -> list[Profile]:
        profiles: list[Profile] = []
        for file_path in self.discover_profile_files():
            payload = self._read_profile_file(file_path)
            profile = self._normalize_profile(Profile(**payload))
            profiles.append(Profile(**{**profile.to_dict(), "source": str(file_path)}))
        return sorted(
            profiles, key=lambda item: (-int(item.priority), item.name.lower())
        )

    def discover_profile_files(self) -> list[Path]:
        return sorted(self._profiles_dir.rglob("*.json"), key=lambda value: str(value))

    def list_enabled(self) -> list[Profile]:
        return [profile for profile in self.list_all() if profile.enabled]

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
        profile_path = self._find_profile_path_by_name(name)
        if profile_path.exists():
            profile_path.unlink()
        self._delete_legacy_database_profile(name)

    def list_legacy_database_profiles(self) -> list[Profile]:
        self._ensure_table()
        with self._database_manager.get_connection() as connection:
            rows = connection.execute(
                "SELECT payload FROM profiles ORDER BY name"
            ).fetchall()
        profiles: list[Profile] = []
        for row in rows:
            payload = json.loads(row[0])
            normalized = self._normalize_profile(Profile(**payload))
            profiles.append(Profile(**{**normalized.to_dict(), "source": "database"}))
        return profiles

    def export_json(self, profile: Profile) -> str:
        return json.dumps(profile.to_dict(), indent=2)

    def import_json(self, payload: str) -> Profile:
        data = json.loads(payload)
        if not isinstance(data, dict):
            raise ValueError("JSON payload must be a mapping")
        return self._normalize_profile(Profile(**data))

    def export_yaml(self, profile: Profile) -> str:
        return yaml.safe_dump(profile.to_dict(), sort_keys=False)

    def import_yaml(self, payload: str) -> Profile:
        data = yaml.safe_load(payload)
        if not isinstance(data, dict):
            raise ValueError("YAML payload must be a mapping")
        return self._normalize_profile(Profile(**data))

    def _profile_path(self, profile_name: str) -> Path:
        return self._profiles_dir / f"{profile_name}.json"

    def _find_profile_path_by_name(self, profile_name: str) -> Path:
        direct = self._profile_path(profile_name)
        if direct.exists():
            return direct

        matches = [
            path
            for path in self._profiles_dir.rglob("*.json")
            if path.stem.strip().lower() == profile_name.strip().lower()
        ]
        if matches:
            return sorted(matches, key=lambda value: str(value))[0]
        return direct

    def _write_profile_file(self, profile: Profile) -> None:
        path = self._profile_path(profile.name)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = profile.to_dict()
        payload["source"] = str(path)
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self._upsert_legacy_database_profile(profile)

    def _read_profile_file(self, path: Path) -> dict[str, Any]:
        text = path.read_text(encoding="utf-8")
        try:
            payload = json.loads(text, object_pairs_hook=self._reject_duplicate_keys)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON in profile file '{path}': {exc}") from exc
        if not isinstance(payload, dict):
            raise ValueError(f"Profile file '{path}' must contain a JSON object")
        missing_required = [key for key in ("name",) if key not in payload]
        if missing_required:
            raise ValueError(
                f"Profile file '{path}' is missing required fields: {', '.join(missing_required)}"
            )
        return payload

    def _reject_duplicate_keys(self, pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        for key, value in pairs:
            if key in payload:
                raise ValueError(f"Duplicate key in JSON profile: {key}")
            payload[key] = value
        return payload

    def _upsert_legacy_database_profile(self, profile: Profile) -> None:
        self._ensure_table()
        payload = profile.to_dict()
        with self._database_manager.get_connection() as connection:
            connection.execute(
                """
                INSERT INTO profiles(name, payload)
                VALUES(?, ?)
                ON CONFLICT(name) DO UPDATE SET payload = excluded.payload
                """,
                (profile.name, json.dumps(payload)),
            )
            connection.commit()

    def _delete_legacy_database_profile(self, name: str) -> None:
        self._ensure_table()
        with self._database_manager.get_connection() as connection:
            connection.execute("DELETE FROM profiles WHERE name = ?", (name,))
            connection.commit()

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
