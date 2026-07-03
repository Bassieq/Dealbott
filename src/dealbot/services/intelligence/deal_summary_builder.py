from __future__ import annotations

from pathlib import Path

from .loaders import dedupe_preserve_order, load_json, read_string_list
from .models import DealSummaryResult, InformationExtractionResult, PartsExtractionResult, SetupAnalysisResult


class DealSummaryBuilder:
    def __init__(self, *, data_dir: Path) -> None:
        self._terms = load_json(data_dir / "deal_overview_terms.json")

    def build(
        self,
        *,
        info: InformationExtractionResult,
        parts: PartsExtractionResult,
        setup: SetupAnalysisResult,
    ) -> DealSummaryResult:
        lines: list[str] = []
        templates = self._terms.get("templates", {}) if isinstance(self._terms.get("templates", {}), dict) else {}
        high_end_threshold = int(self._terms.get("high_end_performance_threshold", 5) or 5)
        many_parts_threshold = int(self._terms.get("many_parts_threshold", 5) or 5)
        maintenance_blob = " ".join(info.maintenance.get("facts", [])).lower()
        important_blob = " ".join(info.important_notes).lower()
        extras_blob = " ".join(info.extras).lower()

        if setup.setup_category:
            template = str(templates.get("setup_present", "Setup-categorie: {setup}"))
            lines.append(template.format(setup=setup.setup_category))

        if any(part.performance >= high_end_threshold for part in parts.parts):
            high_end_line = str(templates.get("high_end_present", "High-end onderdelen aanwezig")).strip()
            if high_end_line:
                lines.append(high_end_line)

        if parts.parts:
            if len(parts.parts) >= many_parts_threshold:
                many_parts_line = str(templates.get("many_tuning_parts", "Veel tuningonderdelen genoemd")).strip()
                if many_parts_line:
                    lines.append(many_parts_line)

            count_template = str(templates.get("parts_count_format", "{count} niet-originele onderdelen genoemd")).strip()
            if count_template:
                lines.append(count_template.format(count=len(parts.parts)))

        if info.maintenance.get("facts"):
            maintenance_line = str(templates.get("maintenance_described", "Onderhoud beschreven")).strip()
            if maintenance_line:
                lines.append(maintenance_line)

        revision_keywords = [term.lower() for term in read_string_list(self._terms, "revision_keywords")]
        if revision_keywords and any(keyword in maintenance_blob for keyword in revision_keywords):
            revision_line = str(templates.get("revision_mentioned", "Revisie vermeld")).strip()
            if revision_line:
                lines.append(revision_line)

        invoice_keywords = [term.lower() for term in read_string_list(self._terms, "invoice_keywords")]
        if invoice_keywords and any(keyword in important_blob for keyword in invoice_keywords):
            invoice_line = str(templates.get("factures_mentioned", "Facturen genoemd")).strip()
            if invoice_line:
                lines.append(invoice_line)

        extras_keywords = [term.lower() for term in read_string_list(self._terms, "extras_keywords")]
        if extras_keywords and any(keyword in extras_blob for keyword in extras_keywords):
            extras_line = str(templates.get("extras_included", "Reserveonderdelen inbegrepen")).strip()
            if extras_line:
                lines.append(extras_line)

        if info.alert_notes:
            alerts_line = str(templates.get("alerts_present", "Opvallende punten genoemd")).strip()
            if alerts_line:
                lines.append(alerts_line)

        return DealSummaryResult(lines=dedupe_preserve_order(lines)[:6])
