from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional
import logging

from backend.llm.provider import LLMProvider, MockLLM

logger = logging.getLogger(__name__)


@dataclass
class ReasoningOutput:
    insights: List[str]
    rationale: str


class ReasoningModule:
    """Combines structured signals with LLM analysis to derive insights."""

    def __init__(self, llm: Optional[LLMProvider] = None) -> None:
        self._llm = llm or MockLLM()

    async def analyze(self, goal: str, signals: Dict[str, Any]) -> ReasoningOutput:
        if not signals:
            return ReasoningOutput(insights=["No signals available; action deferred."], rationale="Empty context")
        prompt_parts = [f"Goal: {goal}"]
        for key, value in signals.items():
            prompt_parts.append(f"{key} -> {value}")
        prompt = "\n".join(prompt_parts)
        try:
            rationale = await self._llm.summarize(prompt)
        except Exception as exc:  # pragma: no cover - network errors
            logger.warning("LLM summarize failed: %s", exc)
            rationale = "LLM unavailable; fallback heuristics applied."
        heuristics = self._derive_heuristic_insights(signals)
        insights: List[str] = heuristics
        if rationale and rationale not in insights:
            insights.append(rationale)
        return ReasoningOutput(insights=insights, rationale=rationale or "")

    def _derive_heuristic_insights(self, signals: Dict[str, Any]) -> List[str]:
        insights: List[str] = []
        market_state = signals.get("market_state") or []
        for row in market_state:
            ticker = row.get("ticker")
            rsi = row.get("rsi14")
            atr = row.get("atr14")
            last_close = row.get("last_close")
            prev_close = row.get("prev_close")
            if ticker and rsi is not None:
                if rsi < 35:
                    insights.append(f"{ticker} appears oversold (RSI {rsi:.1f}).")
                elif rsi > 65:
                    insights.append(f"{ticker} appears overbought (RSI {rsi:.1f}).")
            if ticker and last_close and prev_close:
                change = ((last_close - prev_close) / prev_close) * 100
                insights.append(f"{ticker} daily change {change:.2f}% with ATR {atr:.2f}.")
        return insights or ["No notable heuristic signals found."]
