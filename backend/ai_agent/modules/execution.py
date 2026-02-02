from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List
import logging

from backend.stock_service import STOCK_SERVICE
from backend.llm.provider import LLMProvider, MockLLM

logger = logging.getLogger(__name__)


@dataclass
class ExecutionResult:
    step: str
    status: str
    output: Dict[str, Any]


class ExecutionModule:
    """Executes plan steps by delegating to domain tools or LLMs."""

    def __init__(self, llm: LLMProvider | None = None) -> None:
        self._llm = llm or MockLLM()

    async def run_step(self, name: str, tool: str, payload: Dict[str, Any]) -> ExecutionResult:
        if tool == "market_snapshot":
            rows = STOCK_SERVICE.list_state()
            tickers = {t.upper() for t in payload.get("tickers", [])}
            snapshot = [row for row in rows if row.get("ticker") in tickers]
            return ExecutionResult(step=name, status="ok", output={"snapshot": snapshot})
        if tool == "llm_report":
            goal = payload.get("goal") or ""
            insights = payload.get("insights") or []
            system = "You are an analytical trading assistant."
            user = f"Goal: {goal}\nInsights: {insights}"
            try:
                report = await self._llm.chat(system=system, user=user)
            except Exception as exc:  # pragma: no cover - network issues
                logger.warning("LLM chat failed: %s", exc)
                report = "LLM unavailable; manual review required."
            return ExecutionResult(step=name, status="ok", output={"report": report})
        if tool == "watchlist_sync":
            tickers = payload.get("tickers") or []
            added = []
            for ticker in tickers:
                if STOCK_SERVICE.add_ticker(ticker):
                    added.append(ticker)
            return ExecutionResult(step=name, status="ok", output={"tracked": added, "requested": tickers})
        return ExecutionResult(step=name, status="skipped", output={"reason": f"Unknown tool {tool}"})
