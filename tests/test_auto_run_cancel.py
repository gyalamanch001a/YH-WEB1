import asyncio, time, os
from fastapi.testclient import TestClient
from backend.server import app, Agent, _store_agent, AGENTS_MEM
from backend import web_search

# Stub web search
aSYNC = True
async def _fake_search_sources(query: str, top_n: int = 6):
    # Provide multiple steps worth of content
    return [
        {"title": f"Result {query} A", "url": "https://example.com/a"},
        {"title": f"Result {query} B", "url": "https://example.com/b"},
    ]
web_search.search_sources = _fake_search_sources  # type: ignore

client = TestClient(app)

def test_auto_run_cancel():
    # Add artificial delay per step to widen cancellation window
    os.environ['AUTO_RUN_STEP_DELAY_MS'] = '50'
    AGENTS_MEM.clear()
    agent = Agent(name="CancelBot")
    asyncio.run(_store_agent(agent))
    r = client.post(f"/api/agents/{agent.id}/auto-run", json={"goal":"Long goal for cancel test","max_steps": 20})
    assert r.status_code == 200
    run_id = r.json()['id']
    # Short wait to ensure background task loop has started (longer to overlap with min success window)
    time.sleep(0.3)
    # Cancel
    c = client.post(f"/api/agent-runs/{run_id}/cancel")
    assert c.status_code == 200
    # Poll until not running
    for _ in range(40):
        time.sleep(0.1)
        st = client.get(f"/api/agent-runs/{run_id}")
        assert st.status_code == 200
        data = st.json()
        if data['status'] != 'running':
            assert data['status'] == 'cancelled'
            break
    else:
        raise AssertionError('Run did not cancel in time')
