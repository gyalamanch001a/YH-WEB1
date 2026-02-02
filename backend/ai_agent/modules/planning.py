from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List


@dataclass
class PlanStep:
    name: str
    description: str
    tool: str
    payload: Dict[str, Any]


@dataclass
class Plan:
    steps: List[PlanStep]
    summary: str


class PlanningModule:
    """Turns insights into executable, ordered plan steps."""

    def build_plan(self, goal: str, insights: List[str], entities: Dict[str, Any]) -> Plan:
        steps: List[PlanStep] = []
        tickers = entities.get("tickers") or []
        if tickers:
            steps.append(
                PlanStep(
                    name="aggregate_market_data",
                    description=f"Gather latest metrics for {', '.join(tickers)}",
                    tool="market_snapshot",
                    payload={"tickers": tickers},
                )
            )
            steps.append(
                PlanStep(
                    name="generate_summary",
                    description="Explain current outlook and recommended actions",
                    tool="llm_report",
                    payload={"goal": goal, "insights": insights},
                )
            )
            steps.append(
                PlanStep(
                    name="watchlist_update",
                    description="Ensure symbols are present in watchlist",
                    tool="watchlist_sync",
                    payload={"tickers": tickers},
                )
            )
        else:
            steps.append(
                PlanStep(
                    name="free_form_reasoning",
                    description="Produce general strategy guidance",
                    tool="llm_report",
                    payload={"goal": goal, "insights": insights},
                )
            )
        summary = insights[0] if insights else f"Plan created for goal: {goal}"
        return Plan(steps=steps, summary=summary)
