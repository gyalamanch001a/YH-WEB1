import asyncio, os, time
from fastapi.testclient import TestClient
from backend.server import app, Agent, _store_agent, AGENTS_MEM

client = TestClient(app)

def test_stock_incremental_learning():
    AGENTS_MEM.clear()
    agent = Agent(name="StockBot")
    loop = asyncio.get_event_loop()
    loop.run_until_complete(_store_agent(agent))
    # First learn (initial fetch)
    r1 = client.post(f"/api/agents/{agent.id}/learn", json={"topic":"AAPL"})
    assert r1.status_code == 200, r1.text
    j1 = r1.json()
    assert 'candles' in j1 and len(j1['candles']) > 0
    first_count = len(j1['candles'])
    # Simulate short wait (would normally be time passing)
    time.sleep(0.5)
    # Second learn (incremental) - expect zero or smaller set (depending on new day)
    r2 = client.post(f"/api/agents/{agent.id}/learn", json={"topic":"AAPL"})
    assert r2.status_code == 200, r2.text
    j2 = r2.json()
    assert 'candles' in j2
    second_count = len(j2['candles'])
    # Should not refetch the entire history again; expect fewer or equal new candles
    assert second_count <= first_count
    # Knowledge entries should have grown by 2
    r_agent = client.get('/api/agents')
    assert r_agent.status_code == 200
    agents = r_agent.json()['agents']
    found = [a for a in agents if a['id']==agent.id][0]
    assert len(found['knowledge']) == 2
