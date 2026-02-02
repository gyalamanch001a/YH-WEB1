import json, asyncio
from fastapi.testclient import TestClient
from backend.server import app

client = TestClient(app)

# Basic test that websocket receives a prediction.new event after adding a symbol.
# Uses synthetic environment to ensure deterministic behavior.

def test_prediction_new_websocket():
    import os
    os.environ['STOCK_SYNTHETIC'] = '1'
    with client.websocket_connect('/api/stock/alerts/ws') as ws:
        # drain init message
        init = ws.receive_json()
        assert init['type'] == 'alerts.init'
        r = client.post('/api/stock/add', json={'symbol':'WSZZ'})
        assert r.status_code == 200
        # Receive events until prediction.new or timeout
        for _ in range(5):
            evt = ws.receive_json()
            if evt.get('type') == 'prediction.new' and evt.get('symbol') == 'WSZZ':
                assert 'high' in evt and 'low' in evt
                return
        assert False, 'prediction.new event not received'
