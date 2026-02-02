from __future__ import annotations
from dataclasses import dataclass
import pandas as pd

@dataclass
class RiskConfig:
    capital: float = 100_000
    risk_pct: float = 0.5        # % capital risk per trade
    max_position_pct: float = 15 # cap single position notional
    min_atr: float = 0.01

class PositionSizer:
    def __init__(self, cfg: RiskConfig | None = None):
        self.cfg = cfg or RiskConfig()

    def size(self, df: pd.DataFrame) -> int:
        if df.empty:
            return 0
        last = df.tail(1).iloc[0]
        price = float(last['Close'])
        atr = float(last.get('ATR14', self.cfg.min_atr))
        if atr <= 0:
            atr = self.cfg.min_atr
        dollar_risk = self.cfg.capital * (self.cfg.risk_pct / 100)
        stop_distance = max(atr, self.cfg.min_atr)
        qty = int(dollar_risk / stop_distance)
        max_notional_qty = int((self.cfg.capital * (self.cfg.max_position_pct/100)) / price)
        return max(0, min(qty, max_notional_qty))

__all__ = ["RiskConfig", "PositionSizer"]
