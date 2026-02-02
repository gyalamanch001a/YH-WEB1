import json
import requests

BASE = "http://127.0.0.1:8000"
TICKERS = ["QBTS", "MARA"]

for t in TICKERS:
    r = requests.post(f"{BASE}/api/stock/forecast", json={"ticker": t, "period": "1mo", "interval": "1d"})
    print(t, r.status_code)
    try:
        print(json.dumps(r.json(), indent=2)[:800])
    except Exception:
        print(r.text[:800])
