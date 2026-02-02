import json, os, re
from fastapi.testclient import TestClient
from backend.server import app, WATCHLIST_DIR, USERS_FILE

client = TestClient(app)


def test_per_user_isolation_and_add_remove():
    # user A
    r = client.post('/api/auth/register', json={'username':'alice','password':'pw123'})
    token_a = r.json()['access_token']
    headers_a={'Authorization': f'Bearer {token_a}'}
    client.post('/api/stock/watchlist/add', json={'symbol':'AAPL'}, headers=headers_a)
    client.post('/api/stock/watchlist/add', json={'symbol':'MSFT'}, headers=headers_a)
    wa = client.get('/api/stock/watchlist', headers=headers_a).json()['watchlist']
    assert wa == ['AAPL','MSFT']

    # user B separate
    r = client.post('/api/auth/register', json={'username':'bob','password':'pw123'})
    token_b = r.json()['access_token']
    headers_b={'Authorization': f'Bearer {token_b}'}
    wb = client.get('/api/stock/watchlist', headers=headers_b).json()['watchlist']
    assert wb == []
    client.post('/api/stock/watchlist/add', json={'symbol':'TSLA'}, headers=headers_b)
    wb2 = client.get('/api/stock/watchlist', headers=headers_b).json()['watchlist']
    assert wb2 == ['TSLA']

    # Ensure user A unchanged
    wa2 = client.get('/api/stock/watchlist', headers=headers_a).json()['watchlist']
    assert wa2 == ['AAPL','MSFT']


def test_export_import_replace_merge():
    # new user
    r = client.post('/api/auth/register', json={'username':'carol','password':'pw123'})
    token = r.json()['access_token']
    h={'Authorization': f'Bearer {token}'}
    client.post('/api/stock/watchlist/add', json={'symbol':'AAPL'}, headers=h)
    client.post('/api/stock/watchlist/add', json={'symbol':'MSFT'}, headers=h)
    exp = client.get('/api/stock/watchlist/export', headers=h)
    assert exp.status_code==200
    data=json.loads(exp.content)
    assert data['symbols']==['AAPL','MSFT']

    # merge import adds new unique
    client.post('/api/stock/watchlist/import', json={'symbols':['GOOG','AAPL'],'mode':'merge'}, headers=h)
    wl = client.get('/api/stock/watchlist', headers=h).json()['watchlist']
    assert wl == ['AAPL','MSFT','GOOG']

    # replace import overwrites
    client.post('/api/stock/watchlist/import', json={'symbols':['NVDA'],'mode':'replace'}, headers=h)
    wl2 = client.get('/api/stock/watchlist', headers=h).json()['watchlist']
    assert wl2 == ['NVDA']


def test_metrics_top_symbols_counts():
    r = client.get('/api/stock/watchlist/metrics')
    assert r.status_code==200
    body=r.json()
    assert 'users' in body and 'total_symbols' in body


def test_legacy_merge_endpoint(tmp_path, monkeypatch):
    # Create legacy file and point root watchlists there via monkeypatch if needed
    from backend import server as srv
    legacy_file = srv.LEGACY_FILE
    # write a legacy file
    legacy_file.write_text(json.dumps(['LEG1','LEG2']))
    r = client.post('/api/auth/register', json={'username':'dave','password':'pw123'})
    token = r.json()['access_token']
    h={'Authorization': f'Bearer {token}'}
    # merge legacy
    mr = client.post('/api/stock/watchlist/legacy_merge', headers=h)
    assert mr.status_code==200
    wl = mr.json()['watchlist']
    assert set(wl) >= {'LEG1','LEG2'}
    # file should be removed
    assert not legacy_file.exists()

