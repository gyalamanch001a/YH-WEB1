import os
os.environ['FORCE_MOCK_LLM'] = '1'

import asyncio, time
from fastapi.testclient import TestClient
from backend.server import app, Agent, _store_agent, AGENTS_MEM
from backend import web_search

# Stub web search for deterministic fast tests (no network)
async def _fake_search_sources(query: str, top_n: int = 6):
    return [
        {"title": f"Result for {query}", "url": "https://example.com/r"},
        {"title": "Another Result", "url": "https://example.com/r2"},
    ]
web_search.search_sources = _fake_search_sources  # type: ignore

client = TestClient(app)

def test_auto_run_single_step():
    AGENTS_MEM.clear()
    agent = Agent(name="AutoBot")
    asyncio.run(_store_agent(agent))
    r = client.post(f"/api/agents/{agent.id}/auto-run", json={"goal":"Test emerging topic", "max_steps": 1})
    assert r.status_code == 200
    run_id = r.json()['id']
    # Poll until finished or timeout
    for _ in range(30):
        time.sleep(0.2)
        status = client.get(f"/api/agent-runs/{run_id}")
        assert status.status_code == 200
        js = status.json()
        if js['status'] != 'running':
            break
    final = client.get(f"/api/agent-runs/{run_id}").json()
    assert final['status'] in ('succeeded','failed','cancelled')
    # Ensure at least 0 or more logs, and knowledge may have been appended if succeeded
    # If succeeded, agent should now have >=1 knowledge entries
    updated_agent = client.get('/api/agents').json()['agents'][0]
    if final['status']=='succeeded':
        assert len(updated_agent['knowledge']) >= 1
