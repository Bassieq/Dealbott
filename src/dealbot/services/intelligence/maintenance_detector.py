from __future__ import annotations

from pathlib import Path

from .loaders import dedupe_preserve_order, load_json, read_string_list
from .models import MaintenanceDetectionResult


class MaintenanceDetector:
    def __init__(self, *, data_dir: Path) -> None:
        self._terms = load_json(data_dir / "maintenance_terms.json")

    def detect(self, source_text: str) -> MaintenanceDetectionResult:
        haystack = source_text.lower()
        phrases = read_string_list(self._terms, "phrases")
        detected = [phrase for phrase in phrases if self._contains_phrase(haystack, phrase.lower())]
        return MaintenanceDetectionResult(maintenance=dedupe_preserve_order(detected))

    def _contains_phrase(self, haystack: str, term: str) -> bool:
        return term in haystack