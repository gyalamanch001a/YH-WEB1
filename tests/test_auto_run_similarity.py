import asyncio, time, os
from fastapi.testclient import TestClient
from backend.server import app, Agent, _store_agent, AGENTS_MEM
from backend import web_search

# Force mock LLM and very low similarity threshold
os.environ['FORCE_MOCK_LLM'] = '1'
os.environ['AUTO_JACCARD_STOP'] = '0.05'

# Stub search to yield deterministic overlapping tokens
async def _fake_search_sources(query: str, top_n: int = 6):
    return [
        {"title": f"Overlap {query} Info", "url": "https://example.com/i1"},
        {"title": f"Overlap {query} Details", "url": "https://example.com/i2"},
    ]
web_search.search_sources = _fake_search_sources  # type: ignore

client = TestClient(app)

def test_auto_run_early_stop_similarity():
    AGENTS_MEM.clear()
    agent = Agent(name="SimilarityBot")
    asyncio.run(_store_agent(agent))
    r = client.post(f"/api/agents/{agent.id}/auto-run", json={"goal":"Similarity goal","max_steps": 5})
    assert r.status_code == 200
    run_id = r.json()['id']
    # Poll until finished
    for _ in range(40):
        time.sleep(0.15)
        st = client.get(f"/api/agent-runs/{run_id}")
        assert st.status_code == 200
        data = st.json()
        if data['status'] != 'running':
            assert data['status'] == 'succeeded'
            # Expect it stopped before hitting max_steps due to similarity
            assert data['current_step'] < 5
            # Verify a log message referencing similarity threshold
            assert any('similarity' in (log.get('message') or '').lower() for log in data.get('logs', []))
            break
    else:
        raise AssertionError('Run did not finish in time')
