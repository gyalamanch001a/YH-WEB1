from __future__ import annotations
import pandas as pd
from functools import lru_cache

# --- Indicator primitives ---

def sma(series: pd.Series, n: int) -> pd.Series:
    return series.rolling(n).mean()

def ema(series: pd.Series, n: int) -> pd.Series:
    return series.ewm(span=n, adjust=False).mean()

def rsi(series: pd.Series, n: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0).rolling(n).mean()
    loss = (-delta.clip(upper=0)).rolling(n).mean()
    rs = gain / (loss.replace(0, 1e-9))
    return 100 - (100 / (1 + rs))

def bollinger(series: pd.Series, n: int = 20, k: float = 2.0):
    ma = sma(series, n)
    std = series.rolling(n).std()
    upper = ma + k * std
    lower = ma - k * std
    return ma, upper, lower

def macd(series: pd.Series, fast=12, slow=26, signal=9):
    fast_ema = ema(series, fast)
    slow_ema = ema(series, slow)
    line = fast_ema - slow_ema
    signal_line = ema(line, signal)
    hist = line - signal_line
    return line, signal_line, hist

def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    high = df['High'] if 'High' in df else df['Close']
    low = df['Low'] if 'Low' in df else df['Close']
    close = df['Close']
    prev_close = close.shift(1)
    tr = pd.concat([
        (high - low),
        (high - prev_close).abs(),
        (low - prev_close).abs()
    ], axis=1).max(axis=1)
    return tr.rolling(n).mean()

# --- Dynamic enrichment ---

def enrich(df: pd.DataFrame, indicators: list[str]) -> pd.DataFrame:
    if df.empty:
        return df
    close = df["Close"].astype(float)
    for ind in indicators:
        if ind == "SMA20" and "SMA20" not in df.columns:
            df["SMA20"] = sma(close, 20)
        elif ind == "EMA20" and "EMA20" not in df.columns:
            df["EMA20"] = ema(close, 20)
        elif ind == "RSI14" and "RSI14" not in df.columns:
            df["RSI14"] = rsi(close, 14)
        elif ind == "BOLL" and "BOLL_M" not in df.columns:
            m, u, l = bollinger(close, 20, 2)
            df["BOLL_M"], df["BOLL_U"], df["BOLL_L"] = m, u, l
        elif ind == "MACD" and "MACD" not in df.columns:
            line, signal_line, hist = macd(close)
            df["MACD"], df["MACD_SIGNAL"], df["MACD_HIST"] = line, signal_line, hist
        elif ind == "ATR14" and "ATR14" not in df.columns:
            df["ATR14"] = atr(df, 14)
    return df

__all__ = ["enrich", "sma", "ema", "rsi", "bollinger", "macd", "atr"]
