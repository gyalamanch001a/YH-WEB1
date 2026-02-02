from __future__ import annotations
from typing import Dict
from agent.event_bus import EventBus
from strategy.momentum_breakout import MomentumBreakout
from strategy.ensemble_router import EnsembleRouter
from portfolio.state import PortfolioState
from portfolio.risk import RiskManager
from portfolio.position_sizer import PositionSizer
from execution.paper_broker import PaperBroker

class SignalProcessor:
    def __init__(self, bus: EventBus):
        self.bus = bus
        self.router = EnsembleRouter([MomentumBreakout()])
        self.portfolio = PortfolioState()
        self.risk = RiskManager()
        self.sizer = PositionSizer()
        self.broker = PaperBroker()
        self.latest_prices: Dict[str, float] = {}
        bus.subscribe("features.vector", self.on_features)

    def on_features(self, payload: dict):
        sym = payload["symbol"]
        feats = payload["features"]
        self.latest_prices[sym] = feats["close"]
        sig = self.router.route(sym, feats)
        if not sig:
            return
        if not self.risk.can_open(self.portfolio):
            return
        qty = self.sizer.size(self.portfolio, feats["close"])
        if qty <= 0:
            return
        fill = self.broker.execute_market(sym, "BUY", qty, feats["close"])
        # update portfolio
        pos = self.portfolio.positions.get(sym)
        if pos:
            # simple additive (no avg recompute for simplicity)
            pos["qty"] += qty
        else:
            self.portfolio.positions[sym] = {"qty": qty, "avg_price": fill["price"]}
        return self.bus.publish("execution.fill", fill)
