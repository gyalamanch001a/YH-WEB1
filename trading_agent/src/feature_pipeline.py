import pandas as pd
from collections import defaultdict, deque
from typing import Deque, Dict, Any
from agent.event_bus import EventBus
from config.settings import settings

class FeaturePipeline:
    def __init__(self, bus: EventBus):
        self.bus = bus
        self.buffers: Dict[str, Deque[dict]] = defaultdict(lambda: deque(maxlen=settings.feature_window))
        bus.subscribe("market.candle", self.on_candle)

    def on_candle(self, evt: dict):
        sym = evt["symbol"]
        self.buffers[sym].append(evt["candle"])
        if len(self.buffers[sym]) < 20:  # warmup
            return
        df = pd.DataFrame(self.buffers[sym])
        feats = self._compute_features(df)
        return self.bus.publish("features.vector", {"symbol": sym, "features": feats, "timestamp": df.iloc[-1]["t"]})

    def _compute_features(self, df: pd.DataFrame) -> Dict[str, Any]:
        closes = df["c"].astype(float)
        returns = closes.pct_change().fillna(0)
        ma_fast = closes.rolling(5).mean().iloc[-1]
        ma_slow = closes.rolling(15).mean().iloc[-1]
        momentum_5 = (closes.iloc[-1] / closes.iloc[-6]) - 1 if len(closes) >= 6 else 0
        vol10 = returns.rolling(10).std().iloc[-1]
        return {
            "close": float(closes.iloc[-1]),
            "ret_1": float(returns.iloc[-1]),
            "vol_10": float(vol10),
            "ma_fast": float(ma_fast),
            "ma_slow": float(ma_slow),
            "ma_spread": float(ma_fast - ma_slow),
            "momentum_5": float(momentum_5),
        }
