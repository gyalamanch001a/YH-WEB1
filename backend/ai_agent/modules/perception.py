from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional
import logging

from ..stock_bridge import StockBridge

logger = logging.getLogger(__name__)


@dataclass
class PerceptionOutput:
    signals: Dict[str, Any]
    notes: List[str]


class PerceptionModule:
    """Collects environment signals (market data, news, watchlists) via bridges."""

    def __init__(self, stock_bridge: Optional[StockBridge] = None) -> None:
        self._stock_bridge = stock_bridge or StockBridge()

    async def perceive(self, entities: Dict[str, Any]) -> PerceptionOutput:
        tickers = entities.get("tickers") or []
        signals: Dict[str, Any] = {}
        notes: List[str] = []
        if tickers:
            market_state = await self._stock_bridge.fetch_market_state(tickers)
            signals["market_state"] = market_state
            notes.append(f"Fetched market snapshot for {', '.join(tickers)}")
        news = await self._stock_bridge.fetch_news(tickers)
        if news:
            signals["news"] = news
            notes.append(f"Aggregated {len(news)} relevant news items")
        sentiment = await self._stock_bridge.fetch_sentiment(tickers)
        if sentiment:
            signals["sentiment"] = sentiment
            notes.append("Calculated blended sentiment score")
        return PerceptionOutput(signals=signals, notes=notes)
