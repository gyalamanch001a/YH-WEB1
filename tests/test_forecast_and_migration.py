import os, json, pytest
from fastapi.testclient import TestClient
from backend.server import app, _USERS, _hash_pw_sha256, _persist_users

client = TestClient(app)

@pytest.fixture(scope='module', autouse=True)
def setup_env():
    # Ensure test isolation for watchlists
    os.environ['WATCHLIST_TEST_ISOLATION'] = '1'
    yield

def test_forecast_basic():
    # Add symbol first to ensure some data path (service may synthetic fill elsewhere)
    r = client.post('/api/stock/add', json={'symbol':'AAPL'})
    assert r.status_code == 200
    fr = client.get('/api/stock/forecast/AAPL?steps=3')
    assert fr.status_code == 200
    data = fr.json()
    assert data['symbol'] == 'AAPL'
    assert data['steps'] == 3
    assert 'forecast' in data and isinstance(data['forecast'], list)
    assert len(data['forecast']) == 3

def test_watchlist_migration_login():
    # Simulate anonymous adding symbols
    anon = client.post('/api/stock/watchlist/add', json={'symbol':'MSFT'})
    assert anon.status_code == 200
    # Register new user
    reg = client.post('/api/auth/register', json={'username':'tester','password':'secretpw'})
    assert reg.status_code == 200
    reg_j = reg.json()
    assert reg_j['user'] == 'tester'
    # Add another symbol anonymously (new cookie?)
    # For migration test we need a fresh anonymous cookie prior to login; reuse client's cookie jar
    client.post('/api/stock/watchlist/add', json={'symbol':'GOOG'})
    # Login (should migrate anonymous list into user:tester if user list empty)
    login = client.post('/api/auth/login', json={'username':'tester','password':'secretpw'})
    assert login.status_code == 200
    lj = login.json()
    assert 'access_token' in lj
    # Because test isolation empties persisted user watchlist, migration should have attempted
    assert lj.get('watchlist_migrated') or lj.get('watchlist_merged')
    # Fetch authenticated watchlist (send bearer token)
    wl = client.get('/api/stock/watchlist', headers={'Authorization': f"Bearer {lj['access_token']}"})
    assert wl.status_code == 200
    wj = wl.json()
    assert wj['user'].startswith('user:')
    symbols = wj['watchlist']
    # Ensure at least one of prior anon symbols present
    assert any(s in symbols for s in ('MSFT','GOOG'))
