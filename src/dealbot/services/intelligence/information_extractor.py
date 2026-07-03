from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ...models.ad import Ad
from .loaders import dedupe_preserve_order, load_json, read_string_list
from .models import InformationExtractionResult


class InformationExtractor:
    def __init__(
        self,
        *,
        data_dir: Path,
    ) -> None:
        self._maintenance_terms = load_json(data_dir / "maintenance_terms.json")
        self._red_flags = load_json(data_dir / "red_flags.json")
        self._seller_terms = load_json(data_dir / "seller_terms.json")
        self._extras_terms = load_json(data_dir / "extras_terms.json")
        self._vehicle_terms = load_json(data_dir / "vehicle_terms.json")

    def extract(self, ad: Ad, *, kenmerken: dict[str, Any] | None) -> InformationExtractionResult:
        source_text = self._build_source_text(ad, kenmerken)
        haystack = source_text.lower()

        vehicle = self._extract_vehicle(haystack)
        seller = self._extract_seller(haystack, source_text)
        maintenance = self._extract_maintenance(haystack)
        extras = self._extract_extras(haystack, source_text)
        important_notes = dedupe_preserve_order(
            seller.get("facts", []) + extras
        )
        alert_notes = self._extract_alert_notes(haystack, source_text)

        return InformationExtractionResult(
            vehicle=vehicle,
            seller=seller,
            maintenance=maintenance,
            extras=extras,
            important_notes=important_notes,
            alert_notes=alert_notes,
            source_text=source_text,
        )

    def _build_source_text(self, ad: Ad, kenmerken: dict[str, Any] | None) -> str:
        parts = [ad.title or "", ad.description or ""]
        if ad.price is not None:
            parts.append(str(ad.price))
        if ad.location:
            parts.append(ad.location)
        if ad.posting_date:
            parts.append(ad.posting_date)
        if kenmerken:
            for key, value in kenmerken.items():
                if isinstance(value, (list, tuple, set)):
                    values = ", ".join(str(item) for item in value)
                    parts.append(f"{key}: {values}")
                else:
                    parts.append(f"{key}: {value}")
        return "\n".join(parts)

    def _contains_phrase(self, haystack: str, term: str) -> bool:
        escaped = re.escape(term.lower())
        return re.search(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])", haystack, flags=re.IGNORECASE) is not None

    def _extract_vehicle(self, haystack: str) -> dict[str, Any]:
        result: dict[str, Any] = {}

        brands = read_string_list(self._vehicle_terms, "brands")
        for brand in brands:
            if self._contains_phrase(haystack, brand.lower()):
                result["brand"] = brand
                break

        models = read_string_list(self._vehicle_terms, "models")
        for model in models:
            if self._contains_phrase(haystack, model.lower()):
                result["model"] = model
                break

        engine_terms = read_string_list(self._vehicle_terms, "engine_terms")
        engines = [term for term in engine_terms if self._contains_phrase(haystack, term.lower())]
        if engines:
            result["engine"] = ", ".join(engines)

        license_terms = read_string_list(self._vehicle_terms, "license_terms")
        licenses = [term for term in license_terms if self._contains_phrase(haystack, term.lower())]
        if licenses:
            result["license"] = licenses[0]

        year_pattern = str(self._vehicle_terms.get("year_pattern", "")).strip()
        if year_pattern:
            year_match = re.search(year_pattern, haystack, flags=re.IGNORECASE)
            if year_match:
                result["year"] = year_match.group(1)

        kilometer_pattern = str(self._vehicle_terms.get("kilometer_pattern", "")).strip()
        if kilometer_pattern:
            km_match = re.search(kilometer_pattern, haystack, flags=re.IGNORECASE)
            if km_match:
                result["kilometers"] = f"{km_match.group(1)} km"

        return result

    def _extract_seller(self, haystack: str, source_text: str) -> dict[str, Any]:
        facts: list[str] = []
        for phrase in read_string_list(self._seller_terms, "phrases"):
            lowered = phrase.lower()
            if self._contains_phrase(haystack, lowered) or (" " not in lowered and lowered in haystack):
                facts.append(phrase)

        for pattern in read_string_list(self._seller_terms, "patterns"):
            for match in re.finditer(pattern, source_text, flags=re.IGNORECASE):
                snippet = match.group(0).strip(" .,-;:\n\t")
                if snippet:
                    facts.append(snippet)

        return {"facts": dedupe_preserve_order(facts)}

    def _extract_maintenance(self, haystack: str) -> dict[str, Any]:
        phrases = read_string_list(self._maintenance_terms, "phrases")
        found = [phrase for phrase in phrases if self._contains_phrase(haystack, phrase.lower())]
        return {"facts": dedupe_preserve_order(found)}

    def _extract_extras(self, haystack: str, source_text: str) -> list[str]:
        entries: list[str] = []
        for phrase in read_string_list(self._extras_terms, "phrases"):
            lowered = phrase.lower()
            if self._contains_phrase(haystack, lowered) or lowered in haystack:
                entries.append(phrase)

        for pattern in read_string_list(self._extras_terms, "patterns"):
            for match in re.finditer(pattern, source_text, flags=re.IGNORECASE):
                snippet = match.group(0).strip(" .,-;:\n\t")
                if snippet:
                    entries.append(snippet)

        return dedupe_preserve_order(entries)

    def _extract_alert_notes(self, haystack: str, source_text: str) -> list[str]:
        notes: list[str] = []
        for phrase in read_string_list(self._red_flags, "phrases"):
            lowered = phrase.lower()
            if self._contains_phrase(haystack, lowered) or (" " not in lowered and lowered in haystack):
                notes.append(phrase)

        for pattern in read_string_list(self._red_flags, "patterns"):
            for match in re.finditer(pattern, source_text, flags=re.IGNORECASE):
                snippet = match.group(0).strip(" .,-;:\n\t")
                if snippet:
                    notes.append(snippet)

        return dedupe_preserve_order(notes)
