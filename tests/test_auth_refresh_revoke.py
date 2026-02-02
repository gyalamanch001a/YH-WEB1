import pytest
from fastapi.testclient import TestClient
from backend.server import app

client = TestClient(app)

USERNAME = 'rotuser'
PASSWORD = 'rot-secret'

def _register():
    r = client.post('/api/auth/register', json={'username':USERNAME,'password':PASSWORD})
    assert r.status_code == 200
    return r.json()

def _login():
    r = client.post('/api/auth/login', json={'username':USERNAME,'password':PASSWORD})
    assert r.status_code == 200
    return r.json()

@pytest.fixture(scope='module', autouse=True)
def ensure_user():
    _register()
    yield

def test_refresh_rotation_and_revoke():
    login = _login()
    rt1 = login['refresh_token']
    # First refresh -> rotates
    r1 = client.post('/api/auth/refresh', json={'refresh_token': rt1})
    assert r1.status_code == 200
    j1 = r1.json()
    assert j1.get('rotated') is True
    at1 = j1['access_token']
    rt2 = j1['refresh_token']
    assert rt2 != rt1
    # Old refresh should now be invalid
    bad = client.post('/api/auth/refresh', json={'refresh_token': rt1})
    assert bad.status_code == 401
    # Revoke new token
    revoke = client.post('/api/auth/revoke', json={'refresh_token': rt2}, headers={'Authorization': f'Bearer {at1}'})
    assert revoke.status_code == 200
    assert revoke.json()['revoked'] is True
    # Using revoked token should fail
    r_bad2 = client.post('/api/auth/refresh', json={'refresh_token': rt2})
    assert r_bad2.status_code == 401
    # Issue fresh login and revoke all
    login2 = _login()
    at2 = login2['access_token']
    rt3 = login2['refresh_token']
    rev_all = client.post('/api/auth/revoke', json={'all': True}, headers={'Authorization': f'Bearer {at2}'})
    assert rev_all.status_code == 200
    assert rev_all.json()['revoked'] is True
    r_bad3 = client.post('/api/auth/refresh', json={'refresh_token': rt3})
    assert r_bad3.status_code == 401
