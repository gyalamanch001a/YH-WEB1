from __future__ import annotations
from collections import defaultdict
from typing import Any, Callable, Dict, List
import asyncio

class EventBus:
    """Lightweight async pub/sub bus for internal agent events."""
    def __init__(self) -> None:
        self._subs: Dict[str, List[Callable[[Any], Any]]] = defaultdict(list)
        try:
            self._loop = asyncio.get_event_loop()
        except RuntimeError:
            self._loop = asyncio.new_event_loop()

    def subscribe(self, topic: str, handler: Callable[[Any], Any]) -> None:
        self._subs[topic].append(handler)

    async def publish(self, topic: str, payload: Any) -> None:
        handlers = list(self._subs.get(topic, []))
        tasks = []
        for h in handlers:
            try:
                res = h(payload)
                if asyncio.iscoroutine(res):
                    tasks.append(res)
            except Exception:
                # swallow handler errors to avoid cascading failures
                pass
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
