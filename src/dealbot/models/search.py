from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(slots=True)
class Search:
    query: str
    location: Optional[str] = None
    postal_code: Optional[str] = None
    radius_km: Optional[int] = None
    category: Optional[str] = None
    condition: Optional[str] = None
    max_results: int = 10
