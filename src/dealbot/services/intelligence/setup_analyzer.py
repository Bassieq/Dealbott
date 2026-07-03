from __future__ import annotations

from pathlib import Path

from .loaders import load_json, read_string_list
from .models import PartsExtractionResult, SetupAnalysisResult


class SetupAnalyzer:
    def __init__(self, *, data_dir: Path) -> None:
        self._rules = load_json(data_dir / "setup_rules.json")

    def analyze(self, parts_result: PartsExtractionResult) -> SetupAnalysisResult:
        names = {part.name.lower() for part in parts_result.parts}
        best_match: tuple[int, dict[str, object]] | None = None

        for rule in self._rules.get("rules", []):
            if not isinstance(rule, dict):
                continue
            requires_all = [term.lower() for term in read_string_list(rule, "requires_all")]
            requires_any = [term.lower() for term in read_string_list(rule, "requires_any")]
            if requires_all and not all(any(req in name for name in names) for req in requires_all):
                continue
            if requires_any and not any(any(req in name for name in names) for req in requires_any):
                continue

            score = len(requires_all) * 3 + len(requires_any)
            if best_match is None or score > best_match[0]:
                best_match = (score, rule)

        if best_match is None:
            return SetupAnalysisResult(setup_category=None)

        rule_payload = best_match[1]
        return SetupAnalysisResult(
            setup_category=str(rule_payload.get("name", "")).strip() or None,
            compatibility_notes=read_string_list(rule_payload, "compatibility_notes"),
            missing_parts=read_string_list(rule_payload, "missing_parts"),
            incompatible_combinations=read_string_list(rule_payload, "incompatible_combinations"),
            completeness_notes=read_string_list(rule_payload, "completeness_notes"),
        )
