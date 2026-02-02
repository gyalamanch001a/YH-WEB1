from __future__ import annotations
import pandas as pd
from pathlib import Path
from typing import List

TICKERS_CSV = Path("data/tickers.csv")

COLUMNS = ["ticker"]

def load_tickers() -> pd.DataFrame:
    if not TICKERS_CSV.exists():
        return pd.DataFrame(columns=COLUMNS)
    df = pd.read_csv(TICKERS_CSV)
    if "ticker" not in df.columns:
        df = pd.DataFrame(columns=COLUMNS)
    df["ticker"] = df["ticker"].astype(str).str.upper().str.strip()
    return df.drop_duplicates(subset=["ticker"]).reset_index(drop=True)

def add_ticker(symbol: str) -> bool:
    sym = symbol.upper().strip()
    if not sym:
        return False
    df = load_tickers()
    if sym in df["ticker"].values:
        return False
    df.loc[len(df)] = [sym]
    TICKERS_CSV.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(TICKERS_CSV, index=False)
    return True

def remove_ticker(symbol: str) -> bool:
    sym = symbol.upper().strip()
    df = load_tickers()
    before = len(df)
    df = df[df["ticker"] != sym]
    if len(df) == before:
        return False
    df.to_csv(TICKERS_CSV, index=False)
    return True

__all__ = ["load_tickers", "add_ticker", "remove_ticker"]
