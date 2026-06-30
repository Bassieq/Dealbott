from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(slots=True)
class Search:
    query: str
    location: Optional[str] = None
    max_results: int = 10
