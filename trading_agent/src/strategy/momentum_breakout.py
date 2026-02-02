from __future__ import annotations
from typing import Dict, Any, Optional
from .base import Strategy

class MomentumBreakout(Strategy):
    id = "momentum_breakout"

    def __init__(self, spread_thresh: float = 0.4, momentum_min: float = 0.02):
        self.spread_thresh = spread_thresh
        self.momentum_min = momentum_min

    def on_features(self, symbol: str, feats: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if feats["ma_spread"] > self.spread_thresh and feats["momentum_5"] > self.momentum_min:
            conf = min(1.0, feats["momentum_5"] / 0.05)
            return {"symbol": symbol, "direction": "LONG", "confidence": conf}
        return None
