import asyncio, datetime, random
from typing import Dict, Any
from config.settings import settings
from agent.event_bus import EventBus

class MockProvider:
    async def fetch_latest(self, symbol: str) -> Dict[str, Any]:
        base = 100 + random.random()*5
        return {
            "t": datetime.datetime.utcnow().isoformat(),
            "o": base,
            "h": base + random.random(),
            "l": base - random.random(),
            "c": base + (random.random()-0.5),
            "v": random.randint(8_000, 15_000),
            "symbol": symbol,
        }

class DataFetcher:
    """Polls data provider and emits market.candle events."""
    def __init__(self, bus: EventBus, provider=None) -> None:
        self.bus = bus
        self.provider = provider or MockProvider()
        self._running = False

    async def start(self):
        self._running = True
        while self._running:
            for sym in settings.symbols:
                try:
                    candle = await self.provider.fetch_latest(sym)
                    await self.bus.publish("market.candle", {"symbol": sym, "candle": candle})
                except Exception:
                    pass
            await asyncio.sleep(settings.poll_interval_sec)

    def stop(self):
        self._running = False
