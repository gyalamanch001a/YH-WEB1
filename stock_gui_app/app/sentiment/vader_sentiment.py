from __future__ import annotations
try:
    from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
except ImportError:  # soft dependency
    SentimentIntensityAnalyzer = None  # type: ignore
import yfinance as yf
import pandas as pd

class SentimentService:
    def __init__(self):
        self.analyzer = SentimentIntensityAnalyzer() if SentimentIntensityAnalyzer else None

    def score_headlines(self, ticker: str, limit: int = 10) -> float | None:
        if not self.analyzer:
            return None
        # Placeholder: yfinance does not give news text reliably for sentiment; user should integrate real API.
        try:
            info = yf.Ticker(ticker).news or []  # type: ignore
        except Exception:
            info = []
        texts = [n.get('title','') for n in info][:limit]
        if not texts:
            return None
        scores = [self.analyzer.polarity_scores(t)['compound'] for t in texts if t]
        if not scores:
            return None
        return float(sum(scores)/len(scores))

SENTIMENT = SentimentService()

__all__ = ["SENTIMENT", "SentimentService"]
