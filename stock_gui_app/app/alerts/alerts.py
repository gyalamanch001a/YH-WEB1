from __future__ import annotations
from dataclasses import dataclass
from typing import List, Callable

@dataclass
class Alert:
    symbol: str
    kind: str  # 'above' | 'below'
    price: float
    active: bool = True

class AlertManager:
    def __init__(self):
        self.alerts: List[Alert] = []
        self.on_trigger: Callable[[Alert, float], None] | None = None

    def add(self, symbol: str, kind: str, price: float):
        self.alerts.append(Alert(symbol.upper(), kind, price))

    def remove(self, idx: int):
        if 0 <= idx < len(self.alerts):
            self.alerts.pop(idx)

    def check(self, symbol: str, last_price: float):
        for al in self.alerts:
            if not al.active or al.symbol != symbol.upper():
                continue
            if al.kind == 'above' and last_price >= al.price:
                al.active = False
                if self.on_trigger:
                    self.on_trigger(al, last_price)
            elif al.kind == 'below' and last_price <= al.price:
                al.active = False
                if self.on_trigger:
                    self.on_trigger(al, last_price)

ALERTS = AlertManager()

__all__ = ["ALERTS", "AlertManager", "Alert"]
