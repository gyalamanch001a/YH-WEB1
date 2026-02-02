from __future__ import annotations
import pickle, hashlib, json
from pathlib import Path
from typing import Any

STORE_DIR = Path(__file__).parent
META_FILE = STORE_DIR / "models_meta.json"

class ModelStore:
    def __init__(self, directory: Path | None = None):
        self.dir = directory or STORE_DIR
        self.dir.mkdir(parents=True, exist_ok=True)
        self.meta = self._load_meta()

    def _load_meta(self):
        if META_FILE.exists():
            try:
                return json.loads(META_FILE.read_text(encoding='utf-8'))
            except Exception:
                return {}
        return {}

    def _persist_meta(self):
        META_FILE.write_text(json.dumps(self.meta, indent=2), encoding='utf-8')

    def _hash(self, ticker: str, feature_cols: list[str]):
        m = hashlib.sha256()
        m.update(ticker.upper().encode())
        m.update("|".join(feature_cols).encode())
        return m.hexdigest()[:16]

    def save(self, ticker: str, model_obj: Any, feature_cols: list[str]):
        h = self._hash(ticker, feature_cols)
        p = self.dir / f"{ticker.upper()}_{h}.pkl"
        with open(p, 'wb') as f:
            pickle.dump(model_obj, f)
        self.meta[ticker.upper()] = {"file": p.name, "features": feature_cols}
        self._persist_meta()
        return p

    def load(self, ticker: str):
        rec = self.meta.get(ticker.upper())
        if not rec:
            return None
        p = self.dir / rec['file']
        if not p.exists():
            return None
        with open(p, 'rb') as f:
            return pickle.load(f)

STORE = ModelStore()

__all__ = ["ModelStore", "STORE"]
