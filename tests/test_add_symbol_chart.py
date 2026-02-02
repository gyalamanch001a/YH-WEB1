#!/usr/bin/env python3
import sys
import os

# Add the project root directory to the Python path
project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, project_root)

from fastapi.testclient import TestClient
from backend.server import app, STOCK_SERVICE

client = TestClient(app)

def test_add_symbol_immediate_history():
    # Force synthetic to avoid external calls
    os.environ['STOCK_SYNTHETIC'] = '1'
    sym = 'ZZQA'
    r = client.post('/api/stock/add', json={'symbol': sym})
    assert r.status_code == 200
    j = r.json()
    assert j['added'] is True
    # Immediately request history (default interval/timeframe)
    h = client.get(f'/api/stock/history?symbol={sym}&interval=1d&timeframe=6mo')
    assert h.status_code == 200
    data = h.json()
    # Should have candles
    candles = data.get('candles') or data.get('data') or []
    assert len(candles) > 10, f"Expected >10 candles for {sym}, got {len(candles)}"
