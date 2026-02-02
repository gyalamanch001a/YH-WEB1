from __future__ import annotations
import asyncio
from typing import Sequence
from .event_bus import EventBus

class TradingAgent:
    """Top-level coordinator that owns components and wires lifecycle."""
    def __init__(self, bus: EventBus, components: Sequence[object]):
        self.bus = bus
        self.components = components

    async def start(self) -> None:
        coros = []
        for c in self.components:
            if hasattr(c, "start"):
                res = c.start()
                if asyncio.iscoroutine(res):
                    coros.append(res)
        if coros:
            await asyncio.gather(*coros)

    def stop(self) -> None:
        for c in self.components:
            if hasattr(c, "stop"):
                try:
                    c.stop()
                except Exception:
                    pass
