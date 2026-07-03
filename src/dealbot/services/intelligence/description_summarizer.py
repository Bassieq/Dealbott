from __future__ import annotations

from pathlib import Path

from .loaders import dedupe_preserve_order, load_json
from .models import (
    DescriptionSummaryResult,
    MaintenanceDetectionResult,
    MissingInformationDetectionResult,
    PartsExtractionResult,
    ProblemDetectionResult,
)


class DescriptionSummarizer:
    def __init__(self, *, data_dir: Path) -> None:
        self._rules = load_json(data_dir / "summary_rules.json")

    def summarize(
        self,
        *,
        parts: PartsExtractionResult,
        maintenance: MaintenanceDetectionResult,
        problems: ProblemDetectionResult,
        missing_information: MissingInformationDetectionResult,
        source_text: str,
    ) -> DescriptionSummaryResult:
        templates = self._rules.get("templates", {})
        max_lines = int(self._rules.get("max_lines", 4) or 4)
        max_items = int(self._rules.get("max_items_per_line", 4) or 4)

        lines: list[str] = []

        if parts.parts:
            items = self._join_items([part.name for part in parts.parts], max_items)
            lines.append(str(templates.get("parts", "Onderdelen: {items}")).format(items=items))

        if maintenance.maintenance:
            items = self._join_items(maintenance.maintenance, max_items)
            lines.append(str(templates.get("maintenance", "Onderhoud: {items}")).format(items=items))

        if problems.problems:
            items = self._join_items(problems.problems, max_items)
            lines.append(str(templates.get("problems", "Problemen: {items}")).format(items=items))

        if missing_information.missing_information:
            items = self._join_items(missing_information.missing_information, max_items)
            lines.append(str(templates.get("missing", "Ontbrekende info: {items}")).format(items=items))

        if not lines and source_text.strip():
            lines.append(str(templates.get("empty", "Geen extra informatie herkend")))

        return DescriptionSummaryResult(lines=dedupe_preserve_order(lines)[:max_lines])

    def _join_items(self, items: list[str], limit: int) -> str:
        return ", ".join(dedupe_preserve_order(items)[:limit])
