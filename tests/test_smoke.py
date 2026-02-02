import os
from fastapi.testclient import TestClient
from backend.server import app, STOCK_SERVICE

# Force synthetic mode to avoid external rate limits
def setup_module(module):
    os.environ['STOCK_SYNTHETIC'] = '1'

client = TestClient(app)

def test_health_ok():
    r = client.get('/api/health')
    assert r.status_code == 200
    assert r.json()['status'] == 'ok'

def test_training_synthetic_and_persistence():
    # Add some symbols
    STOCK_SERVICE.tickers = ['AAA','BBB']
    # Kick synthetic training
    STOCK_SERVICE.start_training_fake()
    r = client.get('/api/stock/list')
    assert r.status_code == 200
    items = r.json()['items']
    assert len(items) == 2
    # Ensure prediction & plan fields present
    for row in items:
        for f in ('last_close','pred_high','pred_low','entry','exit','stop_loss'):
            assert f in row
    # Force DB reload (should keep data consistent)
    r2 = client.post('/api/stock/db/reload')
    assert r2.status_code == 200
    assert r2.json()['reloaded'] >= 2
