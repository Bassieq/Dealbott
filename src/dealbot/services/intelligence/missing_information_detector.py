from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ...models.ad import Ad
from .loaders import dedupe_preserve_order, load_json, read_string_list
from .models import MissingInformationDetectionResult


class MissingInformationDetector:
    def __init__(self, *, data_dir: Path) -> None:
        self._rules = load_json(data_dir / "missing_information.json")

    def detect(
        self,
        ad: Ad,
        *,
        source_text: str,
        vehicle: dict[str, Any] | None = None,
        kenmerken: dict[str, Any] | None = None,
    ) -> MissingInformationDetectionResult:
        haystack = source_text.lower()
        missing: list[str] = []

        checks = self._rules.get("checks", [])
        if isinstance(checks, list):
            for check in checks:
                if not isinstance(check, dict):
                    continue
                label = str(check.get("label", "")).strip()
                if not label:
                    continue
                if self._is_missing(check, ad=ad, haystack=haystack, vehicle=vehicle, kenmerken=kenmerken):
                    missing.append(label)

        return MissingInformationDetectionResult(missing_information=dedupe_preserve_order(missing))

    def _is_missing(
        self,
        check: dict[str, Any],
        *,
        ad: Ad,
        haystack: str,
        vehicle: dict[str, Any] | None,
        kenmerken: dict[str, Any] | None,
    ) -> bool:
        field = str(check.get("field", "")).strip().lower()
        if field == "description":
            return not bool((ad.description or "").strip())
        if field == "location":
            return not bool((ad.location or "").strip())

        phrases = read_string_list(check, "phrases")
        patterns = read_string_list(check, "patterns")

        if field == "vehicle.brand":
            return not bool(vehicle and vehicle.get("brand"))
        if field == "vehicle.model":
            return not bool(vehicle and vehicle.get("model"))

        if any(self._contains_phrase(haystack, phrase.lower()) for phrase in phrases):
            return False
        if any(re.search(pattern, haystack, flags=re.IGNORECASE) for pattern in patterns):
            return False

        # Optional hints from characteristics can suppress missing labels.
        if kenmerken:
            combined = " ".join(str(value) for value in kenmerken.values())
            if field and field in combined.lower():
                return False

        return True

    def _contains_phrase(self, haystack: str, term: str) -> bool:
        return term in haystack