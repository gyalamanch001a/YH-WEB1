#!/usr/bin/env python3
import json
from fastapi.testclient import TestClient
from backend.server import app, ALERTS, STOCK_SERVICE

client = TestClient(app)

def test_health():
    r = client.get('/api/health')
    assert r.status_code == 200
    data = r.json()
    assert data['status'] == 'ok'
    assert 'llm_provider' in data


def test_alerts_crud():
    # Clear existing alerts
    ALERTS.clear()
    body = {"symbol":"TEST","type":"price_cross","params":{"price":123.45}}
    r = client.post('/api/alerts', json=body)
    assert r.status_code == 200
    created = r.json()
    assert created['symbol'] == 'TEST'
    alert_id = created['id']
    r = client.get('/api/alerts')
    assert r.status_code == 200
    all_alerts = r.json()
    assert any(a['id']==alert_id for a in all_alerts)
    # delete
    r = client.delete(f'/api/alerts/{alert_id}')
    assert r.status_code == 200
    r = client.get('/api/alerts')
    assert all(a['id']!=alert_id for a in r.json())


def seed_stock_service_for_testing():
    # Inject synthetic price frame to avoid network dependency
    import pandas as pd
    import numpy as np
    from datetime import datetime, timedelta
    sym = 'SYN'
    STOCK_SERVICE.tickers = [sym]
    now = datetime.utcnow()
    dates = [now - timedelta(days=i) for i in range(40)][::-1]
    close = [100 + i*0.2 for i in range(40)]
    high = [c + 1.0 for c in close]
    low = [c - 1.0 for c in close]
    openp = [c + 0.1 for c in close]
    vol = [100000 + i*100 for i in range(40)]
    df = pd.DataFrame({
        'Open': openp,
        'High': high,
        'Low': low,
        'Close': close,
        'Adj Close': close,
        'Volume': vol
    }, index=pd.to_datetime(dates))
    # Enrich & fake a model bundle
    from backend.stock_service import enrich, ModelBundle
    edf = enrich(df)
    from sklearn.ensemble import RandomForestRegressor
    # Build trivial model using last 30 rows
    feats = [c for c in edf.columns if c not in ('High','Low','Open','Adj Close','Volume') and edf[c].notna().all()]
    train = edf.tail(30).copy()
    train['TargetHigh'] = train['High']
    train['TargetLow'] = train['Low']
    X = train[feats]
    yH = train['TargetHigh']
    yL = train['TargetLow']
    mh = RandomForestRegressor(n_estimators=5, random_state=1)
    ml = RandomForestRegressor(n_estimators=5, random_state=1)
    mh.fit(X, yH)
    ml.fit(X, yL)
    STOCK_SERVICE.data[sym] = edf
    STOCK_SERVICE.models[sym] = ModelBundle(high=mh, low=ml, features=feats)


def test_stock_list_fields():
    seed_stock_service_for_testing()
    r = client.get('/api/stock/list')
    assert r.status_code == 200
    data = r.json()
    assert 'progress' in data
    assert 'items' in data and len(data['items']) == 1
    row = data['items'][0]
    for field in ('ticker','prev_close','last_close','pred_high','pred_low','entry','exit','stop_loss'):
        assert field in row


def test_stock_train_progress_no_tickers():
    # Reset service
    STOCK_SERVICE.tickers = []
    r = client.post('/api/stock/train')
    assert r.status_code == 200
    # With no tickers should immediately set training False
    r2 = client.get('/api/stock/list')
    assert r2.status_code == 200
    prog = r2.json()['progress']
    assert prog['total'] == 0


def test_fake_training_predictions():
    # Use synthetic training to avoid network
    STOCK_SERVICE.tickers = ['FAKE1','FAKE2']
    STOCK_SERVICE.start_training_fake()
    r = client.get('/api/stock/list')
    assert r.status_code == 200
    items = r.json()['items']
    assert len(items) >= 2
    for row in items:
        assert row['last_close'] is not None
        # predicted values may be present; ensure keys exist
        assert 'pred_high' in row and 'pred_low' in row
        assert 'entry' in row and 'exit' in row and 'stop_loss' in row

