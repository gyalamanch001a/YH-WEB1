"""Exercise the FIN-C endpoints sequentially, Snake-style."""

from __future__ import annotations
import os
import sys
import time
from pathlib import Path
from typing import Callable, Tuple

import requests

USE_TESTCLIENT = os.environ.get("FINC_USE_TESTCLIENT", "0") == "1"
BASE = os.environ.get("FINC_BASE", "http://127.0.0.1:8000").rstrip("/")
TICKER = os.environ.get("FINC_TICKER", "NVDA").strip().upper() or "NVDA"
TIMEOUT = float(os.environ.get("FINC_TIMEOUT", "30"))

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SessionCall = Callable[["ClientAdapter"], Tuple[bool, str]]


class ClientAdapter:
    def __init__(self):
        if USE_TESTCLIENT:
            from fastapi.testclient import TestClient  # lazy import
            from server import app

            self._client = TestClient(app)
            self._mode = "internal"
        else:
            self._client = requests.Session()
            self._mode = BASE or "http://127.0.0.1:8000"

    @property
    def target(self) -> str:
        return self._mode

    def request(self, method: str, path: str, **kwargs):
        if USE_TESTCLIENT:
            return self._client.request(method=method, url=path, **kwargs)
        url = f"{BASE}{path}"
        return self._client.request(method=method, url=url, timeout=TIMEOUT, **kwargs)


def _call_json(client: ClientAdapter, method: str, path: str, **kwargs):
    resp = client.request(method=method, path=path, **kwargs)
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, dict) and data.get("error"):
        raise RuntimeError(data["error"])
    return data


def _test_quote(client: ClientAdapter) -> Tuple[bool, str]:
    data = _call_json(
        client,
        "post",
        "/api/stock/quote",
        json={"ticker": TICKER},
    )
    price = data.get("current")
    return True, f"current ${price}" if price is not None else "quote returned"


def _test_history(client: ClientAdapter) -> Tuple[bool, str]:
    base_body = {"ticker": TICKER, "period": "1mo", "interval": "1d"}
    live = _call_json(
        client,
        "post",
        "/api/stock/history",
        json=base_body,
    )
    cached = _call_json(
        client,
        "post",
        "/api/stock/history",
        json={**base_body, "source": "cache"},
    )
    live_cnt = len(live.get("candles", [])) if isinstance(live, dict) else 0
    cache_cnt = len(cached.get("candles", [])) if isinstance(cached, dict) else 0
    cache_src = cached.get("source") if isinstance(cached, dict) else "?"
    return True, f"{live_cnt} live • {cache_cnt} cache ({cache_src})"


def _test_holdings(client: ClientAdapter) -> Tuple[bool, str]:
    data = _call_json(
        client,
        "post",
        "/api/stock/holdings",
        json={"ticker": TICKER, "rows_per_page": 100},
    )
    rows = len(data.get("rows", [])) if isinstance(data, dict) else 0
    return True, f"{rows} holdings rows"


def _test_news(client: ClientAdapter) -> Tuple[bool, str]:
    data = _call_json(
        client,
        "get",
        f"/api/news?ticker={TICKER}&top_n=5",
    )
    rows = len(data.get("items", [])) if isinstance(data, dict) else 0
    return True, f"{rows} news items"


def _test_upsert(client: ClientAdapter) -> Tuple[bool, str]:
    data = _call_json(
        client,
        "post",
        "/api/stock/upsert",
        json={"ticker": TICKER, "period": "3mo", "interval": "1d"},
    )
    return True, str(data)[:80]


def _test_forecast(client: ClientAdapter) -> Tuple[bool, str]:
    data = _call_json(
        client,
        "post",
        "/api/stock/forecast",
        json={"ticker": TICKER, "period": "3mo", "interval": "1d"},
    )
    return True, (data.get("status") or str(data)[:80])


def _test_setups(client: ClientAdapter) -> Tuple[bool, str]:
    data = _call_json(
        client,
        "post",
        "/api/scan-to-setups",
        json={"ticker": TICKER, "interval": "1d"},
    )
    return True, str(data)[:80]


def _test_levels(client: ClientAdapter) -> Tuple[bool, str]:
    data = _call_json(
        client,
        "post",
        "/api/levels",
        json={"ticker": TICKER, "interval": "1d"},
    )
    levels = data.get("levels") if isinstance(data, dict) else None
    count = len(levels) if isinstance(levels, list) else 0
    return True, f"{count} levels"


def _test_finviz(client: ClientAdapter) -> Tuple[bool, str]:
    data = _call_json(client, "get", f"/api/finviz/snapshot?ticker={TICKER}")
    rows = len(data.get("rows", [])) if isinstance(data, dict) else 0
    return True, f"{rows} finviz rows"


def _test_top10(client: ClientAdapter) -> Tuple[bool, str]:
    data = _call_json(client, "get", "/api/stock/top10?limit=10")
    bull = len(data.get("bullish", [])) if isinstance(data, dict) else 0
    bear = len(data.get("bearish", [])) if isinstance(data, dict) else 0
    return True, f"bullish {bull} • bearish {bear}"


TESTS: list[tuple[str, SessionCall]] = [
    ("Live Quote", _test_quote),
    ("Chart History", _test_history),
    ("Institutional Holdings", _test_holdings),
    ("News", _test_news),
    ("Update DB", _test_upsert),
    ("Forecast", _test_forecast),
    ("Scan to Setups", _test_setups),
    ("Levels", _test_levels),
    ("Finviz Snapshot", _test_finviz),
    ("Top 10", _test_top10),
]


def main() -> int:
    client = ClientAdapter()
    score = 0
    print(f"🐍 FIN-C snake targeting {client.target} for ticker {TICKER}\n")
    for idx, (name, func) in enumerate(TESTS, 1):
        start = time.time()
        try:
            ok, detail = func(client)
            elapsed = time.time() - start
            if ok:
                score += 1
                print(f"  [{idx:02}] 🟢 {name:<20} {detail} ({elapsed:.2f}s)")
            else:
                print(f"  [{idx:02}] 🔴 {name:<20} {detail} ({elapsed:.2f}s)")
        except Exception as exc:
            elapsed = time.time() - start
            print(f"  [{idx:02}] 🔴 {name:<20} {exc} ({elapsed:.2f}s)")
    print(f"\nSnake score: {score}/{len(TESTS)} endpoints OK")
    return 0 if score == len(TESTS) else 1


if __name__ == "__main__":
    sys.exit(main())
