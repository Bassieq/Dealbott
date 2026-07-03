from __future__ import annotations

import json
from pathlib import Path

from dealbot.models.ad import Ad
from dealbot.services.deal_intelligence import DealIntelligenceService
from dealbot.services.intelligence import (
    DescriptionSummarizer,
    InformationFilterEngine,
    MaintenanceDetector,
    MissingInformationDetector,
    PartsDetector,
    ProblemDetector,
    TelegramFormatter,
)
from dealbot.services.intelligence.models import (
    InformationFilterResult,
    MaintenanceDetectionResult,
    MissingInformationDetectionResult,
    PartsExtractionResult,
    ProblemDetectionResult,
)


def _data_dir() -> Path:
    return Path("/workspaces/Dealbott/src/dealbot/data/intelligence")


def test_parts_catalog_json_is_valid_and_extensible() -> None:
    parts_dir = _data_dir() / "parts"
    payloads = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(parts_dir.glob("*.json"))]

    assert payloads
    priorities = {
        row.get("level")
        for payload in payloads
        for row in payload.get("entries", [])
        if isinstance(row, dict)
    }
    assert {"High-end", "Sport", "Race", "OEM"}.intersection(priorities)

    first = payloads[0]["entries"][0]
    assert "name" in first
    assert "synonyms" in first
    assert "brand" in first
    assert "level" in first


def test_parts_detector_recognizes_parts_and_priorities() -> None:
    detector = PartsDetector(data_dir=_data_dir())
    result = detector.detect("Malossi Sport, Yasuni R, PWK21, VL13, Multivar, Overrange")

    names = [part.name for part in result.parts]
    assert "Malossi Sport" in names
    assert "Yasuni R" in names
    assert "PWK" in names
    assert "VL13" in names
    assert "Malossi Multivar" in names
    assert "Overrange" in names

    priorities = {part.name: part.priority for part in result.parts}
    assert priorities["Malossi Sport"] in {"Sport", "Race"}


def test_problem_detector_returns_literal_problem_phrases() -> None:
    detector = ProblemDetector(data_dir=_data_dir())
    result = detector.detect("Project, loopt niet, geen vonk, geen kenteken en krukas kapot")

    assert "project" in result.problems
    assert "loopt niet" in result.problems
    assert "geen vonk" in result.problems
    assert "geen kenteken" in result.problems
    assert "krukas kapot" in result.problems


def test_maintenance_detector_returns_work_done() -> None:
    detector = MaintenanceDetector(data_dir=_data_dir())
    result = detector.detect(
        "Volledig gereviseerd, nieuwe krukas, nieuwe lagers, nieuwe keerringen, nieuwe remblokken"
    )

    assert "gereviseerd" in result.maintenance
    assert "nieuwe krukas" in result.maintenance
    assert "nieuwe lagers" in result.maintenance
    assert "nieuwe keerringen" in result.maintenance
    assert "nieuwe remblokken" in result.maintenance


def test_missing_information_detector_flags_important_gaps() -> None:
    detector = MissingInformationDetector(data_dir=_data_dir())
    ad = Ad(title="Piaggio Zip", url="https://example.com/zip", description="Kort bericht", location=None)

    result = detector.detect(ad, source_text="Piaggio Zip\nKort bericht", vehicle={}, kenmerken=None)

    assert "Geen kilometerstand" in result.missing_information
    assert "Geen bouwjaar" in result.missing_information
    assert "Geen locatie" in result.missing_information
    assert "Geen beschrijving" not in result.missing_information


def test_description_summarizer_is_template_based() -> None:
    summarizer = DescriptionSummarizer(data_dir=_data_dir())
    summary = summarizer.summarize(
        parts=PartsExtractionResult(parts=PartsDetector(data_dir=_data_dir()).detect("Malossi MHR, Yasuni R, PWK21").parts),
        maintenance=MaintenanceDetectionResult(maintenance=["gereviseerd", "nieuwe lagers"]),
        problems=ProblemDetectionResult(problems=["loopt niet", "geen kenteken"]),
        missing_information=MissingInformationDetectionResult(missing_information=["Geen kilometerstand", "Geen bouwjaar"]),
        source_text="Malossi MHR, Yasuni R, PWK21, gereviseerd",
    )

    assert summary.lines[0].startswith("Onderdelen:")
    assert any(line.startswith("Onderhoud:") for line in summary.lines)
    assert any(line.startswith("Problemen:") for line in summary.lines)
    assert any(line.startswith("Ontbrekende info:") for line in summary.lines)


def test_information_filter_engine_combines_detectors() -> None:
    engine = InformationFilterEngine(data_dir=_data_dir())
    ad = Ad(
        title="Piaggio Zip SP",
        url="https://example.com/zip-1",
        price=1250.0,
        location="Eindhoven",
        description=(
            "Malossi Sport, Yasuni R, PWK21. Volledig gereviseerd met nieuwe lagers en nieuwe keerringen. "
            "Loopt niet en geen vonk."
        ),
    )

    result = engine.analyze(ad)

    assert isinstance(result, InformationFilterResult)
    assert [part.name for part in result.parts.parts]
    assert "gereviseerd" in result.maintenance.maintenance
    assert "loopt niet" in result.problems.problems
    assert any(line.startswith("Onderdelen:") for line in result.summary.lines)
    assert any(line.startswith("Onderhoud:") for line in result.summary.lines)
    assert any(line.startswith("Problemen:") for line in result.summary.lines)


def test_deal_intelligence_service_remains_thin_wrapper() -> None:
    service = DealIntelligenceService()
    ad = Ad(
        title="Piaggio Zip SP",
        url="https://example.com/zip-2",
        price=950.0,
        location="Utrecht",
        description="Malossi Sport, nieuwe lagers, project",
    )

    result = service.analyze(ad)

    assert any(part.name == "Malossi Sport" for part in result.parts.parts)
    assert "nieuwe lagers" in result.maintenance.maintenance
    assert "project" in result.problems.problems


def test_telegram_formatter_is_scanable_and_neutral() -> None:
    formatter = TelegramFormatter(data_dir=_data_dir())
    ad = Ad(
        title="Piaggio Zip SP",
        url="https://example.com/zip-3",
        price=1250.0,
        location="Rotterdam",
        posting_date="Vandaag",
        description="Malossi Sport, nieuwe lagers, project",
    )
    result = InformationFilterResult(
        source_text=ad.description or "",
        vehicle={},
        parts=PartsExtractionResult(parts=PartsDetector(data_dir=_data_dir()).detect(ad.description or "").parts),
        maintenance=MaintenanceDetectionResult(maintenance=["nieuwe lagers"]),
        problems=ProblemDetectionResult(problems=["project"]),
        missing_information=MissingInformationDetectionResult(missing_information=["Geen kilometerstand"]),
        summary=DescriptionSummarizer(data_dir=_data_dir()).summarize(
            parts=PartsExtractionResult(parts=PartsDetector(data_dir=_data_dir()).detect(ad.description or "").parts),
            maintenance=MaintenanceDetectionResult(maintenance=["nieuwe lagers"]),
            problems=ProblemDetectionResult(problems=["project"]),
            missing_information=MissingInformationDetectionResult(missing_information=["Geen kilometerstand"]),
            source_text=ad.description or "",
        ),
    )

    text = formatter.format(ad, result)

    assert "🛵 Scooter Piaggio Zip SP" in text
    assert "💰 Prijs €1.250" in text
    assert "📍 Locatie Rotterdam" in text
    assert "🕒 Geplaatst Vandaag" in text
    assert "🔩 Onderdelen" in text
    assert "🔧 Onderhoud" in text
    assert "⚠️ Problemen" in text
    assert "🧩 Ontbrekende info" in text
    assert "📝 Samenvatting" in text
    assert "deal score" not in text.lower()
    assert "advies" not in text.lower()
