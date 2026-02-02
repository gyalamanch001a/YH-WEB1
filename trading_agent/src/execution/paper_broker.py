from __future__ import annotations
import uuid, datetime
from config.settings import settings

class PaperBroker:
    def __init__(self, slippage_bps: int | None = None):
        self.slippage_bps = slippage_bps if slippage_bps is not None else settings.slippage_bps

    def execute_market(self, symbol: str, side: str, qty: int, last_price: float):
        slip = last_price * (self.slippage_bps / 10_000)
        fill_px = last_price + slip if side.upper() == "BUY" else last_price - slip
        return {
            "id": str(uuid.uuid4()),
            "symbol": symbol,
            "side": side.upper(),
            "qty": qty,
            "price": fill_px,
            "ts": datetime.datetime.utcnow().isoformat(),
        }
