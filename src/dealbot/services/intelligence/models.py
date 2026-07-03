from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class DetectedPart:
    name: str
    brand: str
    priority: str
    category: str
    performance: int = 0


@dataclass(slots=True)
class InformationExtractionResult:
    vehicle: dict[str, Any]
    seller: dict[str, Any]
    maintenance: dict[str, Any]
    extras: list[str]
    important_notes: list[str]
    alert_notes: list[str]
    source_text: str


@dataclass(slots=True)
class PartsExtractionResult:
    parts: list[DetectedPart]


@dataclass(slots=True)
class MaintenanceDetectionResult:
    maintenance: list[str]


@dataclass(slots=True)
class ProblemDetectionResult:
    problems: list[str]


@dataclass(slots=True)
class MissingInformationDetectionResult:
    missing_information: list[str]


@dataclass(slots=True)
class SetupAnalysisResult:
    setup_category: str | None
    compatibility_notes: list[str] = field(default_factory=list)
    missing_parts: list[str] = field(default_factory=list)
    incompatible_combinations: list[str] = field(default_factory=list)
    completeness_notes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class DescriptionSummaryResult:
    lines: list[str]


@dataclass(slots=True)
class DealSummaryResult:
    lines: list[str]


@dataclass(slots=True)
class InformationFilterResult:
    source_text: str
    vehicle: dict[str, Any]
    parts: PartsExtractionResult
    maintenance: MaintenanceDetectionResult
    problems: ProblemDetectionResult
    missing_information: MissingInformationDetectionResult
    summary: DescriptionSummaryResult
