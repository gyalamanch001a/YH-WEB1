from __future__ import annotations
from typing import List, Dict, Any, Optional
from .base import Strategy

class EnsembleRouter:
    def __init__(self, strategies: List[Strategy]):
        self.strategies = strategies

    def route(self, symbol: str, feats: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        signals = []
        for s in self.strategies:
            sig = s.on_features(symbol, feats)
            if sig:
                sig["strategy_id"] = s.id
                signals.append(sig)
        if not signals:
            return None
        signals.sort(key=lambda x: x.get("confidence", 0), reverse=True)
        return signals[0]
