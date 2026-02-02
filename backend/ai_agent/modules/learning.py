from __future__ import annotations

from typing import Any, Dict

from .memory import LongTermMemory, MemoryRecord


class LearningModule:
    """Updates long-term memory based on task outcomes."""

    def __init__(self, long_term: LongTermMemory) -> None:
        self._ltm = long_term

    def reinforce(self, goal: str, outcome: Dict[str, Any]) -> None:
        event = outcome.get("summary") or f"Outcome recorded for {goal}"
        record = MemoryRecord(event=event, data=outcome, tags=["outcome", goal[:16]])
        self._ltm.add(record)
