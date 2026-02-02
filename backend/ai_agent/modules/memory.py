from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Deque, Dict, List, Optional
from collections import deque


@dataclass
class MemoryRecord:
    """Single memory entry storing what happened and why it matters."""

    event: str
    data: Dict[str, object]
    tags: List[str] = field(default_factory=list)
    timestamp: datetime = field(default_factory=lambda: datetime.utcnow())


class ShortTermMemory:
    """Fast, in-memory buffer of the last N observations or thoughts."""

    def __init__(self, capacity: int = 32) -> None:
        self._capacity = capacity
        self._records: Deque[MemoryRecord] = deque(maxlen=capacity)

    def add(self, record: MemoryRecord) -> None:
        self._records.append(record)

    def snapshot(self) -> List[MemoryRecord]:
        return list(self._records)


class LongTermMemory:
    """Persistent-style memory; currently in-memory but isolated for future storage."""

    def __init__(self) -> None:
        self._records: List[MemoryRecord] = []

    def add(self, record: MemoryRecord) -> None:
        self._records.append(record)

    def find_by_tag(self, tag: str) -> List[MemoryRecord]:
        return [r for r in self._records if tag in r.tags]

    def latest(self, n: int = 5, tag: Optional[str] = None) -> List[MemoryRecord]:
        if tag is None:
            return self._records[-n:]
        return [r for r in reversed(self._records) if tag in r.tags][:n]
