from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(slots=True)
class Ad:
    title: str
    url: str
    price: Optional[float] = None
    description: Optional[str] = None
