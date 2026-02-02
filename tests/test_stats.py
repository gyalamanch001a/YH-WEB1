import asyncio, os
from fastapi.testclient import TestClient
from backend.server import app, Agent, _store_agent, AGENTS_MEM, AGENT_RUNS_MEM, AgentRun, KnowledgeEntry, Source

client = TestClient(app)

def setup_agents_with_data():
    AGENTS_MEM.clear(); AGENT_RUNS_MEM.clear()
    a1 = Agent(name="Alpha"); a2 = Agent(name="Beta")
    asyncio.run(_store_agent(a1)); asyncio.run(_store_agent(a2))
    # Simulate knowledge entries (tokens mocked)
    a1.knowledge.append(KnowledgeEntry(topic="T1", summary="S1", sources=[Source(title="t", url="u")], tokens=["a","b"]))
    a1.knowledge.append(KnowledgeEntry(topic="T2", summary="S2", sources=[Source(title="t2", url="u2")], tokens=["a","c","d"]))
    a2.knowledge.append(KnowledgeEntry(topic="X1", summary="X", sources=[Source(title="x", url="u3")], tokens=["x"]))
    # Simulate runs
    r1 = AgentRun(agent_id=a1.id, goal="g1", max_steps=2, status='succeeded')
    r2 = AgentRun(agent_id=a1.id, goal="g2", max_steps=2, status='failed')
    r3 = AgentRun(agent_id=a2.id, goal="g3", max_steps=2, status='cancelled')
    AGENT_RUNS_MEM[r1.id]=r1; AGENT_RUNS_MEM[r2.id]=r2; AGENT_RUNS_MEM[r3.id]=r3
    return a1, a2

def test_stats_agents():
    setup_agents_with_data()
    r = client.get('/api/stats/agents')
    assert r.status_code == 200
    j = r.json()
    assert j['total_agents'] == 2
    assert j['total_runs'] == 3
    assert j['runs_by_status']['succeeded'] == 1
    assert j['runs_by_status']['failed'] == 1
    assert j['runs_by_status']['cancelled'] == 1
    # Per agent presence
    names = {a['name'] for a in j['agents']}
    assert {'Alpha','Beta'} <= names
    alpha = next(a for a in j['agents'] if a['name']=='Alpha')
    assert alpha['runs']['succeeded'] == 1
