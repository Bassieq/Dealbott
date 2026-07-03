from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .loaders import dedupe_preserve_order, load_json, read_string_list
from .models import DetectedPart, PartsExtractionResult


class PartsExtractor:
    def __init__(self, *, data_dir: Path) -> None:
        self._parts_dir = data_dir / "parts"
        self._synonyms = load_json(data_dir / "synonyms.json")
        self._catalog = self._load_catalog()

    def extract(self, source_text: str) -> PartsExtractionResult:
        haystack = self._normalize(source_text.lower())
        detected: list[DetectedPart] = []
        seen: set[str] = set()

        for entry in self._catalog:
            name = str(entry.get("name", "")).strip()
            if not name:
                continue
            marker = name.lower()
            if marker in seen:
                continue
            if self._is_original(entry):
                continue

            synonyms = [self._normalize(item.lower()) for item in entry.get("synonyms", []) if str(item).strip()]
            synonyms.append(self._normalize(name.lower()))
            if not any(self._contains_phrase(haystack, synonym) for synonym in dedupe_preserve_order(synonyms)):
                continue

            seen.add(marker)
            detected.append(
                DetectedPart(
                    name=name,
                    brand=str(entry.get("brand", "Unknown")),
                    priority=str(entry.get("level", "OEM")),
                    category=str(entry.get("category", "overig")),
                    performance=int(entry.get("performance", 0) or 0),
                )
            )

        detected.sort(key=lambda item: (-item.performance, item.name.lower()))
        return PartsExtractionResult(parts=detected)

    def _load_catalog(self) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for path in sorted(self._parts_dir.glob("*.json")):
            payload = load_json(path)
            category = str(payload.get("category", path.stem)).strip() or path.stem
            rows = payload.get("entries", [])
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                enriched = dict(row)
                enriched["category"] = category
                entries.append(enriched)
        return entries

    def _normalize(self, value: str) -> str:
        normalizations = self._synonyms.get("normalizations", {})
        if not isinstance(normalizations, dict):
            return value
        normalized = value
        for key, replacement in normalizations.items():
            normalized = normalized.replace(str(key).lower(), str(replacement).lower())
        return normalized

    def _contains_phrase(self, haystack: str, term: str) -> bool:
        escaped = re.escape(term)
        pattern = rf"(?<![a-z0-9]){escaped}(?![a-z0-9])"
        return re.search(pattern, haystack, flags=re.IGNORECASE) is not None

    def _is_original(self, entry: dict[str, Any]) -> bool:
        if bool(entry.get("original", False)):
            return True
        markers = read_string_list(self._synonyms, "exclude_part_markers")
        text = str(entry.get("name", "")).lower()
        return any(marker.lower() in text for marker in markers)
