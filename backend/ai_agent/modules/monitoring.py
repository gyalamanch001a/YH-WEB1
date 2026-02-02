from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List


@dataclass
class MonitoringEvent:
    name: str
    payload: Dict[str, Any]
    timestamp: datetime


class MonitoringModule:
    """Tracks agent lifecycle events for observability."""

    def __init__(self) -> None:
        self._events: List[MonitoringEvent] = []

    def log(self, name: str, payload: Dict[str, Any]) -> None:
        self._events.append(MonitoringEvent(name=name, payload=payload, timestamp=datetime.utcnow()))

    def flush(self) -> List[MonitoringEvent]:
        data = list(self._events)
        self._events.clear()
        return data
