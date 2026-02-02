from __future__ import annotations
from math import floor
from config.settings import settings
from .state import PortfolioState

class PositionSizer:
    def size(self, portfolio: PortfolioState, price: float) -> int:
        risk_dollars = settings.base_capital * (settings.risk_per_trade_pct / 100)
        qty = floor(risk_dollars / max(price, 0.01))
        return max(qty, 0)
