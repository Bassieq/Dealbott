from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class BaseEngine(ABC):
    @abstractmethod
    async def run(self) -> Any:
        raise NotImplementedError
