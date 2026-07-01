from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..models.ad import Ad


CATALOG_FILE = Path(__file__).resolve().parent.parent / "data" / "parts_catalog.json"
KNOWLEDGE_BASE_FILE = Path(__file__).resolve().parent.parent / "data" / "knowledge_base.json"


@dataclass(slots=True)
class AdAnalysis:
    section_terms: dict[str, list[str]]
    grouped_terms: dict[str, dict[str, list[str]]]
    match_confidence: dict[str, float]
    brands_found: list[str]
    parts_by_brand: dict[str, list[str]]
    scooters: list[str]
    engine_blocks: list[str]
    displacements: list[str]
    found_parts: dict[str, list[str]]
    positive_features: list[str]
    revisions: list[str]
    complete_block_revision: bool
    maintenance: list[str]
    sales_reasons: list[str]
    performance: list[str]
    likely_setup: str | None
    setup_class: str | None
    setup_summary: str
    analysis_summary: list[str]
    recognized_builds: list[str]
    technical_assessment: list[str]
    missing_information: list[str]
    inconsistencies: list[str]
    revision_status: str | None
    maintenance_checks: list[str]
    technical_conclusion: list[str]
    damage_by_category: dict[str, list[str]]
    attention_points: list[str]
    missing_parts: list[str]


class AdAnalyzer:
    _catalog_cache: dict[str, Any] | None = None
    _knowledge_base_cache: dict[str, Any] | None = None

    def __init__(
        self,
        catalog_path: Path | None = None,
        knowledge_base_path: Path | None = None,
    ) -> None:
        self._catalog_path = catalog_path or CATALOG_FILE
        self._knowledge_base_path = knowledge_base_path or KNOWLEDGE_BASE_FILE
        self._catalog = self._load_catalog(self._catalog_path)
        self._knowledge_base = self._load_knowledge_base(self._knowledge_base_path)

    def analyze(
        self,
        ad: Ad,
        *,
        properties: dict[str, Any] | None = None,
        extra_text: list[str] | None = None,
    ) -> AdAnalysis:
        haystack = self._build_haystack(ad, properties=properties, extra_text=extra_text)
        brands = self._as_string_list(self._catalog.get("brands", []))
        brand_markers = {brand.lower() for brand in brands}

        section_terms: dict[str, list[str]] = {}
        grouped_terms: dict[str, dict[str, list[str]]] = {}
        match_confidence: dict[str, float] = {}

        sections = self._catalog.get("sections", {})
        for section_name, section_config in sections.items():
            if not isinstance(section_config, dict):
                continue
            mode = str(section_config.get("mode", "list"))
            if mode == "list":
                terms = self._as_string_list(section_config.get("terms", []))
                matches = self._match_terms(haystack, terms)
                if matches:
                    section_terms[section_name] = matches
                    confidence = float(section_config.get("confidence", 1.0))
                    for term in matches:
                        term_confidence = (
                            0.4 if term.lower() in brand_markers else confidence
                        )
                        match_confidence[term] = max(
                            match_confidence.get(term, 0.0), term_confidence
                        )
            elif mode == "groups":
                groups_payload = section_config.get("groups", {})
                if not isinstance(groups_payload, dict):
                    continue
                section_groups: dict[str, list[str]] = {}
                confidence = float(section_config.get("confidence", 1.0))
                for group_name, group_terms in groups_payload.items():
                    terms = self._as_string_list(group_terms)
                    matches = self._match_terms(haystack, terms)
                    if not matches:
                        continue
                    section_groups[str(group_name)] = matches
                    for term in matches:
                        term_confidence = (
                            0.4 if term.lower() in brand_markers else confidence
                        )
                        match_confidence[term] = max(
                            match_confidence.get(term, 0.0), term_confidence
                        )
                if section_groups:
                    grouped_terms[section_name] = section_groups

        direct_brand_matches = self._match_terms(haystack, brands)
        for brand in direct_brand_matches:
            match_confidence[brand] = max(match_confidence.get(brand, 0.0), 0.4)

        found_parts = grouped_terms.get("parts", {})
        part_details = self._collect_part_details(found_parts)
        parts_by_brand = self._group_parts_by_brand(found_parts, brands)
        inferred_brands = list(parts_by_brand.keys())
        brands_found = self._dedupe_preserve_order(direct_brand_matches + inferred_brands)

        scooters = section_terms.get("scooters", [])
        engine_blocks = section_terms.get("engine_blocks", [])
        displacements = section_terms.get("displacements", [])
        positive_features = section_terms.get("positive_features", [])
        revisions = section_terms.get("revisions", [])
        complete_block_revision = self._detect_complete_block_revision(haystack)
        if complete_block_revision and "Complete blokrevisie" not in revisions:
            revisions = ["Complete blokrevisie", *revisions]
        maintenance = section_terms.get("maintenance", [])
        sales_reasons = section_terms.get("sales_reasons", [])
        performance = self._extract_performance(haystack, section_terms.get("performance_terms", []))
        likely_setup, setup_class, setup_summary = self._detect_setup(found_parts, part_details)
        analysis_summary = self._build_analysis_summary(
            scooters=scooters,
            engine_blocks=engine_blocks,
            found_parts=found_parts,
            setup_summary=setup_summary,
        )
        missing_parts = section_terms.get("missing_parts", [])
        recognized_builds = self._detect_complete_builds(found_parts)
        revision_status = self._detect_revision_status(haystack, revisions)
        technical_assessment = self._build_technical_assessment(found_parts, part_details)
        missing_information = self._detect_missing_information(
            found_parts,
            displacements=displacements,
            part_details=part_details,
        )
        inconsistencies = self._detect_inconsistencies(
            haystack,
            found_parts=found_parts,
            displacements=displacements,
            part_details=part_details,
        )
        maintenance_checks = self._build_maintenance_checks(found_parts, part_details)
        technical_conclusion = self._build_technical_conclusion(
            setup_class,
            recognized_builds,
            found_parts=found_parts,
            part_details=part_details,
            technical_assessment=technical_assessment,
            inconsistencies=inconsistencies,
            missing_information=missing_information,
        )
        damage_by_category = grouped_terms.get("damage", {})
        attention_points = [
            term
            for terms in damage_by_category.values()
            for term in terms
        ]

        return AdAnalysis(
            section_terms=section_terms,
            grouped_terms=grouped_terms,
            match_confidence=match_confidence,
            brands_found=brands_found,
            parts_by_brand=parts_by_brand,
            scooters=scooters,
            engine_blocks=engine_blocks,
            displacements=displacements,
            found_parts=found_parts,
            positive_features=positive_features,
            revisions=revisions,
            complete_block_revision=complete_block_revision,
            maintenance=maintenance,
            sales_reasons=sales_reasons,
            performance=performance,
            likely_setup=likely_setup,
            setup_class=setup_class,
            setup_summary=setup_summary,
            analysis_summary=analysis_summary,
            recognized_builds=recognized_builds,
            technical_assessment=technical_assessment,
            missing_information=missing_information,
            inconsistencies=inconsistencies,
            revision_status=revision_status,
            maintenance_checks=maintenance_checks,
            technical_conclusion=technical_conclusion,
            damage_by_category=damage_by_category,
            attention_points=attention_points,
            missing_parts=missing_parts,
        )

    def _build_analysis_summary(
        self,
        *,
        scooters: list[str],
        engine_blocks: list[str],
        found_parts: dict[str, list[str]],
        setup_summary: str,
    ) -> list[str]:
        summary = [
            f"Scooter: {self._first_or_unknown(scooters)}",
            f"Motorblok: {self._first_or_unknown(engine_blocks)}",
            f"Cilinder: {self._first_in_group(found_parts, 'Cilinders')}",
            f"Uitlaat: {self._first_in_group(found_parts, 'Uitlaten')}",
            f"Carburateur: {self._first_in_group(found_parts, 'Carburateurs')}",
            f"Variateur: {self._first_in_group(found_parts, 'Variateurs')}",
            setup_summary,
        ]
        return summary

    def _detect_setup(
        self,
        found_parts: dict[str, list[str]],
        part_details: dict[str, dict[str, Any]],
    ) -> tuple[str | None, str | None, str]:
        profiles = self._setup_profiles()
        for profile in profiles:
            if self._profile_matches(found_parts, profile):
                setup_class = str(profile.get("name", "")).strip() or None
                likely_setup = str(profile.get("label", "")).strip() or setup_class
                summary = str(profile.get("summary", "")).strip()
                if likely_setup or summary:
                    return likely_setup, setup_class, summary or "Deze scooter lijkt een afgestemde setup te hebben."

        cilinders = " ".join(found_parts.get("Cilinders", [])).lower()
        uitlaten = " ".join(found_parts.get("Uitlaten", [])).lower()
        carbs = " ".join(found_parts.get("Carburateurs", [])).lower()
        variateurs = " ".join(found_parts.get("Variateurs", [])).lower()

        race_hits = [
            any(keyword in cilinders for keyword in ["mhr", "evolution", "r/t"]),
            any(keyword in uitlaten for keyword in ["c21", "c20", "carrera", "r1400", "r1200", "r/t"]),
            any(keyword in carbs for keyword in ["pwk28", "pwk30", "pwk26"]),
            any(keyword in variateurs for keyword in ["overrange", "r/t"]),
        ]
        if found_parts.get("Cilinders") and sum(1 for hit in race_hits if hit) >= 2:
            return (
                "Race setup",
                "Race",
                "Deze scooter lijkt een race-georienteerde setup te hebben.",
            )

        sport_hits = [
            any(keyword in cilinders for keyword in ["sport", "corsa", "airsal sport", "dr evolution"]),
            any(keyword in uitlaten for keyword in ["yasuni r", "yasuni z", "c16"]),
            any(keyword in carbs for keyword in ["pwk19", "pwk21", "pwk24"]),
            any(keyword in variateurs for keyword in ["multivar", "hi-speed", "sport pro"]),
        ]
        if found_parts.get("Cilinders") and sum(1 for hit in sport_hits if hit) >= 2:
            return (
                "70cc Sport",
                "Sportsetup",
                "Deze scooter lijkt een sportief opgebouwde straatsetup te hebben.",
            )

        if found_parts:
            return (
                "Straatsetup",
                "Straatsetup",
                "Deze scooter lijkt een straatgerichte setup te hebben.",
            )
        return (None, None, "Deze scooter heeft nog onvoldoende setup-indicaties.")

    def _extract_performance(self, haystack: str, performance_terms: list[str]) -> list[str]:
        entries: list[str] = []
        for match in re.finditer(r"\b(\d{2,3})\s*km\s*/?\s*u\b", haystack, flags=re.IGNORECASE):
            entries.append(f"Topsnelheid {match.group(1)} km/u")
        for match in re.finditer(r"\b(\d{1,2}(?:[\.,]\d{1,2})?)\s*pk\b", haystack, flags=re.IGNORECASE):
            entries.append(f"Vermogen {match.group(1).replace(',', '.')} pk")

        term_blob = " ".join(performance_terms).lower()
        if "rollerbank" in term_blob and self._contains_term(haystack, "rollerbank"):
            entries.append("Rollerbank aanwezig")
        if "gps" in term_blob and self._contains_term(haystack, "gps"):
            entries.append("GPS-meting genoemd")
        if "vermogen" in term_blob and self._contains_term(haystack, "vermogen"):
            entries.append("Vermogen vermeld")
        return self._dedupe_preserve_order(entries)

    def _detect_complete_builds(self, found_parts: dict[str, list[str]]) -> list[str]:
        flattened = set(self._flatten_found_parts(found_parts))
        recognized: list[str] = []
        for build in self._knowledge_base.get("builds", []):
            if not isinstance(build, dict):
                continue
            build_name = str(build.get("name", "")).strip()
            if not build_name:
                continue

            required_parts = self._as_string_list(build.get("required_parts", []))
            if required_parts and not all(part in flattened for part in required_parts):
                continue

            required_parts_any = self._as_string_list(build.get("required_parts_any", []))
            if required_parts_any and not any(part in flattened for part in required_parts_any):
                continue

            requirements = build.get("requirements", {})
            if not isinstance(requirements, dict):
                requirements = {}

            matched_categories = 0
            for category, options in requirements.items():
                if not isinstance(options, list):
                    continue
                if any(option in found_parts.get(str(category), []) for option in options):
                    matched_categories += 1

            min_categories = int(build.get("min_categories", len(requirements) or 0))
            if matched_categories >= min_categories:
                recognized.append(build_name)

        return self._dedupe_preserve_order(recognized)

    def _build_technical_assessment(
        self,
        found_parts: dict[str, list[str]],
        part_details: dict[str, dict[str, Any]],
    ) -> list[str]:
        assessments: list[str] = []
        cylinders = found_parts.get("Cilinders", [])
        carbs = found_parts.get("Carburateurs", [])
        exhausts = found_parts.get("Uitlaten", [])
        variators = found_parts.get("Variateurs", [])

        for cylinder in cylinders:
            knowledge = part_details.get(cylinder)
            if not isinstance(knowledge, dict):
                continue

            recommended_carbs = self._part_option_list(knowledge, "carbs", "recommended_carbs")
            recommended_exhausts = self._part_option_list(knowledge, "exhausts", "recommended_exhausts")
            recommended_variators = self._part_option_list(knowledge, "variators", "recommended_variators")

            carb_matches = [carb for carb in carbs if carb in recommended_carbs]
            exhaust_matches = [exhaust for exhaust in exhausts if exhaust in recommended_exhausts]
            variator_matches = [variator for variator in variators if variator in recommended_variators]

            if carbs and exhausts and carb_matches and exhaust_matches:
                assessments.append("Onderdelen lijken goed op elkaar afgestemd.")
                continue

            if carbs:
                carb_size_warning = self._evaluate_carb_size(carbs, knowledge, recommended_carbs)
                if carb_size_warning:
                    assessments.append(carb_size_warning)
                elif carb_matches:
                    assessments.append("Carburateur past logisch bij de cilindersetup.")
                elif recommended_carbs:
                    assessments.append(
                        "Carburateur wijkt af van de gebruikelijke combinatie voor deze setup."
                    )

            if exhausts:
                if exhaust_matches:
                    assessments.append("Uitlaat sluit goed aan op de cilindersetup.")
                elif recommended_exhausts:
                    assessments.append("Uitlaat wijkt af van de gebruikelijke match voor deze setup.")

            if variators:
                if variator_matches:
                    assessments.append("Variateur past logisch bij de rest van de setup.")
                elif recommended_variators:
                    assessments.append("Variateur wijkt af van de gebruikelijke combinatie voor deze setup.")

        if not cylinders and carbs and exhausts:
            assessments.append("Setup bevat meerdere onderdelen, maar de cilinderconfiguratie blijft onduidelijk.")

        return self._dedupe_preserve_order(assessments)

    def _detect_missing_information(
        self,
        found_parts: dict[str, list[str]],
        *,
        displacements: list[str],
        part_details: dict[str, dict[str, Any]],
    ) -> list[str]:
        missing_information: list[str] = []
        support_categories = ["Uitlaten", "Carburateurs", "Inlaat", "Variateurs"]
        if any(found_parts.get(category) for category in support_categories) and not found_parts.get("Cilinders"):
            missing_information.append("Cilinder wordt nergens genoemd.")

        tuned_displacements = {"70cc", "80cc", "94cc", "100cc", "172cc", "180cc", "210cc"}
        if any(displacement in tuned_displacements for displacement in displacements) and not found_parts.get("Cilinders"):
            missing_information.append("Merk cilinder ontbreekt.")

        if found_parts.get("Cilinders") and not found_parts.get("Carburateurs"):
            missing_information.append("Carburateur wordt nergens genoemd.")

        if self._has_tier(part_details, "race", "sprint", "circuit") and not found_parts.get("Krukassen"):
            missing_information.append("Krukas wordt nergens genoemd.")

        return missing_information

    def _detect_inconsistencies(
        self,
        haystack: str,
        *,
        found_parts: dict[str, list[str]],
        displacements: list[str],
        part_details: dict[str, dict[str, Any]],
    ) -> list[str]:
        inconsistencies: list[str] = []
        rules = self._knowledge_base.get("rules", {})
        if not isinstance(rules, dict):
            return inconsistencies

        originality_markers = self._as_string_list(rules.get("originality_markers", []))
        originality_message = str(rules.get("originality_message", "")).strip()
        tuning_categories = [
            "Cilinders",
            "Uitlaten",
            "Carburateurs",
            "Variateurs",
            "Krukassen",
            "Ontstekingen",
            "Inlaat",
            "Koppeling",
        ]
        has_tuning_parts = any(found_parts.get(category) for category in tuning_categories)
        if originality_message and has_tuning_parts:
            if any(self._contains_term(haystack, marker) for marker in originality_markers):
                inconsistencies.append(originality_message)

        large_carb_threshold = int(rules.get("50cc_large_carb_threshold", 28))
        large_carb_message = str(rules.get("50cc_large_carb_message", "")).strip()
        if "50cc" in displacements and large_carb_message:
            carb_sizes = self._extract_numeric_sizes(found_parts.get("Carburateurs", []))
            if any(size >= large_carb_threshold for size in carb_sizes):
                inconsistencies.append(large_carb_message)

        if self._contains_term(haystack, "origineel") and self._has_tier(part_details, "sport", "mid-race", "race", "sprint", "circuit"):
            inconsistencies.append(originality_message or "Advertentie noemt originele scooter maar bevat tuningonderdelen.")

        return self._dedupe_preserve_order(inconsistencies)

    def _build_maintenance_checks(
        self,
        found_parts: dict[str, list[str]],
        part_details: dict[str, dict[str, Any]],
    ) -> list[str]:
        checks: list[str] = []
        for part in self._flatten_found_parts(found_parts):
            knowledge = part_details.get(part)
            if not isinstance(knowledge, dict):
                continue
            checks.extend(self._part_option_list(knowledge, "checks", "maintenance_checks"))

            defaults = self._knowledge_defaults().get("checks_by_type", {})
            if isinstance(defaults, dict):
                checks.extend(self._as_string_list(defaults.get(str(knowledge.get("type", "")), [])))
        return self._dedupe_preserve_order(checks)

    def _build_technical_conclusion(
        self,
        setup_class: str | None,
        recognized_builds: list[str],
        *,
        found_parts: dict[str, list[str]],
        part_details: dict[str, dict[str, Any]],
        technical_assessment: list[str],
        inconsistencies: list[str],
        missing_information: list[str],
    ) -> list[str]:
        if inconsistencies or missing_information:
            return [
                "Technische setup oogt niet volledig consistent.",
                "Vraag door naar de exacte onderdelen en afstelling.",
                "Controleer of de advertentietekst overeenkomt met de daadwerkelijke opbouw.",
            ]

        build_conclusion = self._find_build_conclusion(recognized_builds)
        if build_conclusion:
            return build_conclusion

        if setup_class:
            profile_conclusion = self._find_setup_conclusion(setup_class)
            if profile_conclusion:
                return profile_conclusion

        for cylinder in found_parts.get("Cilinders", []):
            knowledge = part_details.get(cylinder)
            if not isinstance(knowledge, dict):
                continue
            conclusion = self._part_option_list(knowledge, "conclusion")
            if conclusion:
                return conclusion

        if technical_assessment and not inconsistencies and not missing_information:
            return [
                "Setup oogt technisch redelijk samenhangend.",
                "Onderdelen lijken grotendeels op elkaar afgestemd.",
                "Controleer slijtage en afstelling bij bezichtiging.",
            ]

        if self._flatten_found_parts(found_parts):
            return [
                "Er worden meerdere tuningonderdelen genoemd.",
                "De precieze setup blijft nog deels onduidelijk.",
                "Vraag naar aanvullende specificaties van het blok.",
            ]

        return [
            "Technische setup blijft onduidelijk op basis van de advertentie.",
            "Er zijn te weinig concrete onderdelen genoemd.",
            "Vraag naar meer details over de huidige opbouw.",
        ]

    def _find_build_conclusion(self, recognized_builds: list[str]) -> list[str]:
        if not recognized_builds:
            return []
        for build in self._knowledge_base.get("builds", []):
            if not isinstance(build, dict):
                continue
            build_name = str(build.get("name", "")).strip()
            if build_name not in recognized_builds:
                continue
            conclusion = self._as_string_list(build.get("conclusion", []))
            if conclusion:
                return conclusion
        return []

    def _find_setup_conclusion(self, setup_class: str) -> list[str]:
        for profile in self._setup_profiles():
            profile_name = str(profile.get("name", "")).strip()
            if profile_name != setup_class:
                continue
            conclusion = self._as_string_list(profile.get("conclusion", []))
            if conclusion:
                return conclusion
        return []

    def _evaluate_carb_size(
        self,
        carbs: list[str],
        knowledge: dict[str, Any],
        recommended_carbs: list[str],
    ) -> str | None:
        found_sizes = self._extract_numeric_sizes(carbs)
        recommended_sizes = self._extract_numeric_sizes(recommended_carbs)
        expected_range = self._extract_expected_range(
            str(knowledge.get("carb_range") or knowledge.get("expected_carb_size") or "")
        )
        if found_sizes and expected_range is not None:
            smallest_expected, largest_expected = expected_range
            largest_found = max(found_sizes)
            if largest_found >= largest_expected + 3:
                return "Carburateur lijkt erg groot voor deze setup."
            if largest_found <= smallest_expected - 2:
                return "Carburateur lijkt te klein voor deze setup."
        if not found_sizes or not recommended_sizes:
            return None
        largest_found = max(found_sizes)
        largest_recommended = max(recommended_sizes)
        smallest_recommended = min(recommended_sizes)
        if largest_found >= largest_recommended + 4:
            return "Carburateur lijkt erg groot voor deze setup."
        if largest_found <= smallest_recommended - 4:
            return "Carburateur lijkt te klein voor deze setup."
        return None

    def _extract_numeric_sizes(self, parts: list[str]) -> list[float]:
        sizes: list[float] = []
        for part in parts:
            match = re.search(r"(\d{1,2}(?:[\.,]\d)?)", part)
            if match:
                sizes.append(float(match.group(1).replace(",", ".")))
        return sizes

    def _extract_expected_range(self, raw_value: str) -> tuple[float, float] | None:
        values = [float(item.replace(",", ".")) for item in re.findall(r"\d{1,2}(?:[\.,]\d)?", raw_value)]
        if not values:
            return None
        if len(values) == 1:
            return (values[0], values[0])
        return (min(values), max(values))

    def _detect_revision_status(self, haystack: str, revisions: list[str]) -> str | None:
        del revisions
        matches: list[tuple[int, str]] = []
        for rule in self._revision_rules():
            phrases = self._as_string_list(rule.get("phrases", []))
            if not phrases:
                continue
            matched_count = sum(1 for phrase in phrases if self._contains_term(haystack, phrase))
            required_count = int(rule.get("required_count", 1))
            if matched_count < required_count:
                continue
            priority = int(rule.get("priority", 0))
            status = str(rule.get("name", "")).strip()
            if status:
                matches.append((priority, status))
        if not matches:
            return None
        matches.sort(reverse=True)
        return matches[0][1]

    def _detect_complete_block_revision(self, haystack: str) -> bool:
        phrases = self._as_string_list(self._catalog.get("complete_block_revision_phrases", []))
        if not phrases:
            return False
        for phrase in phrases:
            if self._contains_term(haystack, phrase):
                return True
        return False

    def _build_haystack(
        self,
        ad: Ad,
        *,
        properties: dict[str, Any] | None,
        extra_text: list[str] | None,
    ) -> str:
        blocks = [
            (ad.title or "").strip(),
            (ad.description or "").strip(),
            (ad.location or "").strip(),
            (ad.seller or "").strip(),
            (ad.advertisement_id or "").strip(),
        ]
        if properties:
            for value in properties.values():
                blocks.append(str(value).strip())
        if extra_text:
            blocks.extend(str(value).strip() for value in extra_text)
        return "\n".join(block for block in blocks if block)

    def _group_parts_by_brand(
        self, found_parts: dict[str, list[str]], brands: list[str]
    ) -> dict[str, list[str]]:
        grouped: dict[str, list[str]] = {}
        ordered_brands = sorted(brands, key=len, reverse=True)
        for category, terms in found_parts.items():
            for term in terms:
                brand = self._resolve_brand(term, ordered_brands)
                if brand is None:
                    continue
                label = self._brand_specific_label(term, brand, category)
                grouped.setdefault(brand, [])
                if label not in grouped[brand]:
                    grouped[brand].append(label)
        return grouped

    def _resolve_brand(self, term: str, brands: list[str]) -> str | None:
        for brand in brands:
            pattern = self._term_to_pattern(brand)
            if re.search(pattern, term, flags=re.IGNORECASE):
                return brand
        return None

    def _brand_specific_label(self, term: str, brand: str, category: str) -> str:
        remainder = re.sub(self._term_to_pattern(brand), "", term, flags=re.IGNORECASE).strip()
        remainder = re.sub(r"\s+", " ", remainder)
        if not remainder:
            return term
        if category.lower() == "cilinders":
            return f"{remainder} cilinder"
        return remainder

    def _match_terms(self, haystack: str, terms: list[str]) -> list[str]:
        if not haystack:
            return []
        ordered_terms = sorted(self._dedupe_preserve_order(terms), key=len, reverse=True)
        matches: list[str] = []
        for term in ordered_terms:
            if self._contains_term(haystack, term):
                if self._is_generic_relative_to_matches(term, matches):
                    continue
                matches.append(term)
        return matches

    def _is_generic_relative_to_matches(self, term: str, current_matches: list[str]) -> bool:
        term_tokens = set(self._normalize_tokens(term))
        if not term_tokens:
            return False
        for matched in current_matches:
            matched_tokens = set(self._normalize_tokens(matched))
            if term_tokens.issubset(matched_tokens) and len(matched_tokens) > len(term_tokens):
                return True
        return False

    def _contains_term(self, haystack: str, term: str) -> bool:
        return re.search(self._term_to_pattern(term), haystack, flags=re.IGNORECASE) is not None

    def _term_to_pattern(self, term: str) -> str:
        parts = re.findall(r"[A-Za-z0-9]+", term)
        if not parts:
            return re.escape(term)
        joined = r"[\s\-_/]*".join(re.escape(part) for part in parts)
        return rf"(?<![A-Za-z0-9]){joined}(?![A-Za-z0-9]|-[A-Za-z])"

    def _first_or_unknown(self, values: list[str]) -> str:
        if not values:
            return "Onbekend"
        return values[0]

    def _flatten_found_parts(self, categorized_parts: dict[str, list[str]]) -> list[str]:
        flattened: list[str] = []
        for parts in categorized_parts.values():
            flattened.extend(parts)
        return self._dedupe_preserve_order(flattened)

    def _collect_part_details(self, found_parts: dict[str, list[str]]) -> dict[str, dict[str, Any]]:
        details: dict[str, dict[str, Any]] = {}
        knowledge_parts = self._knowledge_parts()
        for part in self._flatten_found_parts(found_parts):
            knowledge = knowledge_parts.get(part)
            if isinstance(knowledge, dict):
                details[part] = self._resolve_part_knowledge(part, knowledge)
        return details

    def _resolve_part_knowledge(self, part_name: str, knowledge: dict[str, Any]) -> dict[str, Any]:
        resolved: dict[str, Any] = {"name": part_name}
        preset_name = str(knowledge.get("preset", "")).strip()
        if preset_name:
            preset = self._knowledge_presets().get(preset_name)
            if isinstance(preset, dict):
                resolved.update(preset)
        resolved.update(knowledge)
        return resolved

    def _knowledge_parts(self) -> dict[str, Any]:
        payload = self._knowledge_base.get("parts", {})
        if not isinstance(payload, dict):
            return {}
        return payload

    def _knowledge_defaults(self) -> dict[str, Any]:
        payload = self._knowledge_base.get("defaults", {})
        if not isinstance(payload, dict):
            return {}
        return payload

    def _knowledge_presets(self) -> dict[str, Any]:
        payload = self._knowledge_base.get("presets", {})
        if not isinstance(payload, dict):
            return {}
        return payload

    def _setup_profiles(self) -> list[dict[str, Any]]:
        payload = self._knowledge_base.get("setup_profiles", [])
        if not isinstance(payload, list):
            return []
        profiles = [item for item in payload if isinstance(item, dict)]
        profiles.sort(key=lambda item: int(item.get("priority", 0)), reverse=True)
        return profiles

    def _revision_rules(self) -> list[dict[str, Any]]:
        payload = self._knowledge_base.get("revision_statuses", [])
        if not isinstance(payload, list):
            return []
        rules = [item for item in payload if isinstance(item, dict)]
        rules.sort(key=lambda item: int(item.get("priority", 0)), reverse=True)
        return rules

    def _profile_matches(self, found_parts: dict[str, list[str]], profile: dict[str, Any]) -> bool:
        requirements = profile.get("requirements", {})
        if not isinstance(requirements, dict):
            requirements = {}

        required_any = self._as_string_list(profile.get("required_parts_any", []))
        if required_any and not any(part in self._flatten_found_parts(found_parts) for part in required_any):
            return False

        matched_categories = 0
        for category, options in requirements.items():
            if not isinstance(options, list):
                continue
            if any(option in found_parts.get(str(category), []) for option in options):
                matched_categories += 1

        min_categories = int(profile.get("min_categories", len(requirements) or 0))
        return matched_categories >= min_categories

    def _part_option_list(self, knowledge: dict[str, Any], *keys: str) -> list[str]:
        for key in keys:
            values = self._as_string_list(knowledge.get(key, []))
            if values:
                return values
        return []

    def _has_tier(
        self,
        part_details: dict[str, dict[str, Any]],
        *tiers: str,
    ) -> bool:
        wanted = {tier.lower() for tier in tiers}
        for knowledge in part_details.values():
            part_tier = str(knowledge.get("tier") or knowledge.get("performance_tier") or "").lower()
            if part_tier in wanted:
                return True
        return False

    def _first_in_group(self, found_parts: dict[str, list[str]], group: str) -> str:
        values = found_parts.get(group, [])
        if not values:
            return "Onbekend"
        return values[0]

    def _normalize_tokens(self, text: str) -> list[str]:
        return [token.lower() for token in re.findall(r"[A-Za-z0-9]+", text)]

    @classmethod
    def _load_catalog(cls, catalog_path: Path) -> dict[str, Any]:
        if cls._catalog_cache is not None:
            return cls._catalog_cache
        with catalog_path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
        if not isinstance(payload, dict):
            raise ValueError("Catalog must be a JSON object")
        cls._catalog_cache = payload
        return payload

    @classmethod
    def _load_knowledge_base(cls, knowledge_base_path: Path) -> dict[str, Any]:
        if cls._knowledge_base_cache is not None:
            return cls._knowledge_base_cache
        with knowledge_base_path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
        if not isinstance(payload, dict):
            raise ValueError("Knowledge base must be a JSON object")
        cls._knowledge_base_cache = payload
        return payload

    @staticmethod
    def _as_string_list(values: object) -> list[str]:
        if not isinstance(values, list):
            return []
        return [str(item).strip() for item in values if str(item).strip()]

    @staticmethod
    def _dedupe_preserve_order(values: list[str]) -> list[str]:
        deduped: list[str] = []
        seen: set[str] = set()
        for value in values:
            marker = value.lower()
            if marker in seen:
                continue
            seen.add(marker)
            deduped.append(value)
        return deduped
