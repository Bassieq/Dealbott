from __future__ import annotations

from pathlib import Path

from .parts_extractor import PartsExtractor
from .models import PartsExtractionResult


class PartsDetector:
    def __init__(self, *, data_dir: Path) -> None:
        self._extractor = PartsExtractor(data_dir=data_dir)

    def detect(self, source_text: str) -> PartsExtractionResult:
        return self._extractor.extract(source_text)