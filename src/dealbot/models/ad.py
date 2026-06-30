from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(slots=True)
class Ad:
    title: str
    url: str
    advertisement_id: Optional[str] = None
    price: Optional[float] = None
    description: Optional[str] = None
    location: Optional[str] = None
    image: Optional[str] = None
    seller: Optional[str] = None
    seller_advertisement_count: Optional[int] = None
    posting_date: Optional[str] = None
