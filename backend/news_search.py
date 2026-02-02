import os
import re
from typing import List, Dict, Any, Tuple
import httpx

HEADER_KEY = "Ocp-Apim-Subscription-Key"
BING_ENDPOINT = "https://api.bing.microsoft.com/v7.0/news/search"

TICKER_RE = re.compile(r"\b[A-Z]{1,5}\b")
DISALLOW = set([
    # Common finance & macro terms
    "USD","USA","CEO","CFO","CTO","COO","ETF","EPS","IPO","AI","EV","GDP","PMI","RSI","MACD","CPI","PCE","FED","ECB","BOJ","NYSE","NASDAQ","AMEX","REIT","SPAC",
    # Generic time / period markers
    "Q","FY","H1","H2","Q1","Q2","Q3","Q4","YOY","YTD",
    # Short ambiguous tokens
    "TV","UK","EU","US","U","A","I","T","F","X",
])

async def bing_news_search(query: str, count: int = 15) -> List[Dict[str, Any]]:
    key = os.environ.get("BING_API_KEY")
    if not key:
        raise RuntimeError("BING_API_KEY not set")
    params = {"q": query, "count": count, "freshness": "Day", "textFormat": "Raw"}
    headers = {HEADER_KEY: key}
    async with httpx.AsyncClient(timeout=12.0) as client:
        r = await client.get(BING_ENDPOINT, params=params, headers=headers)
        r.raise_for_status()
        data = r.json()
        return data.get("value", [])

def extract_tickers(items: List[Dict[str, Any]]) -> Tuple[List[str], List[Dict[str, str]]]:
    """Heuristically extract probable tickers from news items.

    Improvements:
    - Enforce length 2-5 (avoid single-letter noise) unless clearly contextual.
    - Frequency threshold: only keep tokens appearing >=2 times across all titles/descriptions unless length >=3.
    - Expanded DISALLOW list and numeric filtering.
    - Deduplicate while preserving original order of first appearance.
    """
    raw_tokens: List[str] = []
    sources: List[Dict[str, str]] = []
    for it in items:
        title = (it.get("name") or "").strip()
        url = (it.get("url") or "").strip()
        if title and url:
            sources.append({"title": title, "url": url})
        text = " ".join(filter(None, [title, it.get("description")]))
        if not text:
            continue
        for m in TICKER_RE.findall(text):
            # Fast rejects
            if m in DISALLOW: continue
            if any(ch.isdigit() for ch in m):
                # Skip mixed alphanumerics unless length 3-4 and ends with digit (common warrant/series) – exclude for now
                continue
            if len(m) == 1:  # single letters too noisy
                continue
            if len(m) > 5:  # outside exchange limits (NYSE/NASDAQ up to 5)
                continue
            raw_tokens.append(m)
    # Frequency map
    from collections import Counter
    freq = Counter(raw_tokens)
    seen = set()
    filtered: List[str] = []
    for token in raw_tokens:
        if token in seen: continue
        # Keep if length >=3 OR appears at least twice
        if len(token) >= 3 or freq[token] >= 2:
            seen.add(token)
            filtered.append(token)
    return filtered, sources
