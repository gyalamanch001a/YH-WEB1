from __future__ import annotations
import pandas as pd
import yfinance as yf
from typing import Dict, List
from ..indicators.core import enrich
from ..models.trainer import train_high_low

class BacktestResult(pd.DataFrame):
    @property
    def _constructor(self):  # preserves subclass on operations
        return BacktestResult

    def metrics(self):
        if self.empty:
            return {}
        eq = self['equity']
        returns = eq.pct_change().fillna(0)
        cagr = (eq.iloc[-1] / max(eq.iloc[0], 1e-9)) ** (252/len(eq)) - 1 if len(eq) > 10 else 0
        dd = (eq / eq.cummax() - 1).min()
        sharpe = (returns.mean() / (returns.std() + 1e-9)) * (252 ** 0.5)
        hit_rate = (self['pnl'] > 0).mean()
        return {
            'CAGR': cagr,
            'MaxDrawdown': dd,
            'Sharpe': sharpe,
            'HitRate': hit_rate,
            'Trades': int((self['pnl']!=0).sum())
        }

def run_backtest(ticker: str, lookback_years: int = 1, initial_capital: float = 10_000) -> BacktestResult:
    df = yf.download(ticker, period=f"{lookback_years}y", interval="1d", progress=False)
    if df.empty:
        return BacktestResult(columns=['date','equity','pnl','entry','exit','pred_high','pred_low'])
    df = df.rename(columns=str.title)
    equity = initial_capital
    records = []
    # rolling window start after 120 bars
    for i in range(120, len(df)-1):
        window = df.iloc[:i].copy()
        enrich(window, ["SMA20","EMA20","RSI14","MACD","ATR14"])
        model_bundle = train_high_low(window)
        if not model_bundle:
            continue
        today = df.iloc[i]
        tomorrow = df.iloc[i+1]
        enriched_today = enrich(df.iloc[:i+1].copy(), ["SMA20","EMA20","RSI14","MACD","ATR14"]).tail(1)
        ph, pl = model_bundle.predict(enriched_today)
        entry = float(today['Close'])
        # simple rule: if predicted high offers >=1.2R vs predicted low, take trade
        risk = entry - pl if (entry - pl) > 0 else 0.0
        reward = ph - entry
        take = reward / (risk + 1e-9) >= 1.2 and reward > 0 and risk > 0
        pnl = 0.0
        if take:
            exit_px = float(tomorrow['Close'])
            pnl = exit_px - entry
            equity += pnl
        records.append({
            'date': today.name,
            'equity': equity,
            'pnl': pnl,
            'entry': entry if take else None,
            'exit': float(tomorrow['Close']) if take else None,
            'pred_high': ph,
            'pred_low': pl
        })
    return BacktestResult(records)

__all__ = ["run_backtest", "BacktestResult"]
