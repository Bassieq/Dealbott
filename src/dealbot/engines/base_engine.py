from __future__ import annotations

from abc import ABC, abstractmethod


class BaseEngine(ABC):
    @abstractmethod
    def run(self) -> None:
        raise NotImplementedError
