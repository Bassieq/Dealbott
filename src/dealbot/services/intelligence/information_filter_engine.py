from __future__ import annotations

from pathlib import Path
from typing import Any

from ...models.ad import Ad
from .description_summarizer import DescriptionSummarizer
from .information_extractor import InformationExtractor
from .maintenance_detector import MaintenanceDetector
from .missing_information_detector import MissingInformationDetector
from .models import InformationFilterResult
from .parts_detector import PartsDetector
from .problem_detector import ProblemDetector


class InformationFilterEngine:
    def __init__(self, *, data_dir: Path | None = None) -> None:
        self._data_dir = data_dir or Path(__file__).resolve().parent.parent.parent / "data" / "intelligence"
        self._extractor = InformationExtractor(data_dir=self._data_dir)
        self._parts = PartsDetector(data_dir=self._data_dir)
        self._maintenance = MaintenanceDetector(data_dir=self._data_dir)
        self._problems = ProblemDetector(data_dir=self._data_dir)
        self._missing_information = MissingInformationDetector(data_dir=self._data_dir)
        self._summarizer = DescriptionSummarizer(data_dir=self._data_dir)

    def analyze(
        self,
        ad: Ad,
        *,
        kenmerken: dict[str, Any] | None = None,
    ) -> InformationFilterResult:
        extraction = self._extractor.extract(ad, kenmerken=kenmerken)
        parts = self._parts.detect(extraction.source_text)
        maintenance = self._maintenance.detect(extraction.source_text)
        problems = self._problems.detect(extraction.source_text)
        missing_information = self._missing_information.detect(
            ad,
            source_text=extraction.source_text,
            vehicle=extraction.vehicle,
            kenmerken=kenmerken,
        )
        summary = self._summarizer.summarize(
            parts=parts,
            maintenance=maintenance,
            problems=problems,
            missing_information=missing_information,
            source_text=extraction.source_text,
        )

        return InformationFilterResult(
            source_text=extraction.source_text,
            vehicle=extraction.vehicle,
            parts=parts,
            maintenance=maintenance,
            problems=problems,
            missing_information=missing_information,
            summary=summary,
        )