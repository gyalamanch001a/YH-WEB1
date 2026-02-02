from __future__ import annotations
from typing import Dict
from config.settings import settings

class PortfolioState:
    def __init__(self):
        self.cash: float = settings.base_capital
        self.positions: Dict[str, dict] = {}

    def equity(self, price_map: Dict[str, float]) -> float:
        val = self.cash
        for sym, pos in self.positions.items():
            px = price_map.get(sym, pos.get("avg_price", 0))
            val += pos.get("qty", 0) * px
        return val
