from __future__ import annotations
from config.settings import settings
from .state import PortfolioState

class RiskManager:
    def can_open(self, portfolio: PortfolioState) -> bool:
        return len(portfolio.positions) < settings.max_open_positions
