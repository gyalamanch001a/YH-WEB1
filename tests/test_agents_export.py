from fastapi.testclient import TestClient
from backend.server import app, _store_agent, Agent, KnowledgeEntry, Source, AGENTS_MEM
import asyncio

client = TestClient(app)

def test_export_agents_returns_list():
    AGENTS_MEM.clear()
    agent = Agent(name="ExportBot")
    entry = KnowledgeEntry(topic="Export Topic", summary="Export summary", sources=[Source(title="S", url="https://ex")])
    agent.knowledge.append(entry)
    asyncio.get_event_loop().run_until_complete(_store_agent(agent))
    r = client.get('/api/agents/export')
    assert r.status_code == 200
    data = r.json()
    assert isinstance(data, list)
    assert any(a['name']=="ExportBot" for a in data)
