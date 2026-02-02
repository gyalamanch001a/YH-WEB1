from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict
import re


@dataclass
class InputPayload:
    """Normalized task description for further modules."""

    goal: str
    entities: Dict[str, Any]
    constraints: Dict[str, Any]
    raw: Dict[str, Any]


class InputProcessor:
    """Lightweight NLP heuristic to extract structured hints from task requests."""

    STOCK_PATTERN = re.compile(r"\b([A-Z]{1,5})(?:\.([A-Z]{1,3}))?\b")

    def normalize(self, task: Dict[str, Any]) -> InputPayload:
        goal = task.get("goal") or ""
        context = task.get("context") or {}
        preferences = task.get("preferences") or {}
        text_blob = " ".join(
            [goal]
            + [str(v) for v in context.values()]
            + [str(v) for v in preferences.values()]
        ).lower()
        entities: Dict[str, Any] = {}
        constraints: Dict[str, Any] = {}

        # Extract potential ticker symbols mentioned in the goal
        mentioned_symbols = {
            match.group(0).upper()
            for match in self.STOCK_PATTERN.finditer(task.get("goal", ""))
        }
        if mentioned_symbols:
            entities["tickers"] = sorted(mentioned_symbols)

        if "risk" in text_blob:
            constraints["risk_profile"] = task.get("preferences", {}).get("risk", "moderate")
        if "time" in text_blob or "deadline" in text_blob:
            constraints["deadline"] = task.get("preferences", {}).get("deadline")

        return InputPayload(
            goal=goal,
            entities=entities,
            constraints=constraints,
            raw=task,
        )
