from __future__ import annotations

import asyncio
from typing import Any, Dict, Iterable, List

from backend.stock_service import STOCK_SERVICE
from backend import news_search


class StockBridge:
    """Asynchronous facade bridging the agent with existing backend primitives."""

    async def fetch_market_state(self, tickers: Iterable[str]) -> List[Dict[str, Any]]:
        tickers_list = [t.upper() for t in tickers]
        if not tickers_list:
            return []

        def _task() -> List[Dict[str, Any]]:
            rows = STOCK_SERVICE.list_state()
            return [r for r in rows if r.get("ticker") in tickers_list]

        return await asyncio.to_thread(_task)

    async def fetch_news(self, tickers: Iterable[str]) -> List[Dict[str, Any]]:
        tickers_list = [t.upper() for t in tickers]
        if not tickers_list:
            return []
        news_items: List[Dict[str, Any]] = []
        for ticker in tickers_list:
            try:
                query = f"{ticker} stock"
                data = await news_search.bing_news_search(query, count=8)
            except Exception:
                data = []
            for item in data or []:
                enriched = {
                    "ticker": ticker,
                    "title": item.get("name"),
                    "url": item.get("url"),
                    "summary": item.get("description"),
                }
                news_items.append(enriched)
        return news_items

    async def fetch_sentiment(self, tickers: Iterable[str]) -> Dict[str, float]:
        tickers_list = [t.upper() for t in tickers]
        if not tickers_list:
            return {}

        async def _score(ticker: str) -> float:
            try:
                articles = await news_search.bing_news_search(f"{ticker} stock", count=6)
            except Exception:
                articles = []
            if not articles:
                return 0.0
            positives = sum(1 for a in articles if 'up' in (a.get('description','') or '').lower())
            negatives = sum(1 for a in articles if 'down' in (a.get('description','') or '').lower())
            total = max(len(articles), 1)
            return (positives - negatives) / total

        scores = await asyncio.gather(*[_score(t) for t in tickers_list])
        return {ticker: score for ticker, score in zip(tickers_list, scores)}
