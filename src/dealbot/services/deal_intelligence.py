from __future__ import annotations

from pathlib import Path
from typing import Any

from ..models.ad import Ad
from .intelligence.information_filter_engine import InformationFilterEngine
from .intelligence.models import InformationFilterResult


class DealIntelligenceService:
    def __init__(self, data_dir: Path | None = None) -> None:
        self._engine = InformationFilterEngine(data_dir=data_dir)

    def analyze(
        self,
        ad: Ad,
        *,
        kenmerken: dict[str, Any] | None = None,
    ) -> InformationFilterResult:
        return self._engine.analyze(ad, kenmerken=kenmerken)
