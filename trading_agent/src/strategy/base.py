from __future__ import annotations
from abc import ABC, abstractmethod
from typing import Optional, Dict, Any

class Strategy(ABC):
    id: str = "base"

    @abstractmethod
    def on_features(self, symbol: str, feats: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Return a signal dict or None."""
        raise NotImplementedError
