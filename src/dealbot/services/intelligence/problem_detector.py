from __future__ import annotations

import re
from pathlib import Path

from .loaders import dedupe_preserve_order, load_json, read_string_list
from .models import ProblemDetectionResult


class ProblemDetector:
    def __init__(self, *, data_dir: Path) -> None:
        self._terms = load_json(data_dir / "red_flags.json")

    def detect(self, source_text: str) -> ProblemDetectionResult:
        haystack = source_text.lower()
        notes: list[str] = []

        for phrase in read_string_list(self._terms, "phrases"):
            lowered = phrase.lower()
            if lowered in haystack:
                notes.append(phrase)

        for pattern in read_string_list(self._terms, "patterns"):
            for match in re.finditer(pattern, source_text, flags=re.IGNORECASE):
                snippet = match.group(0).strip(" .,-;:\n\t")
                if snippet:
                    notes.append(snippet)

        return ProblemDetectionResult(problems=dedupe_preserve_order(notes))