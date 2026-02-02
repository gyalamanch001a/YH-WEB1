import os, asyncio
from fastapi.testclient import TestClient
from backend.server import app, Agent, KnowledgeEntry, Source, _store_agent, AGENTS_MEM

client = TestClient(app)

def test_embedding_fallback_or_success():
    AGENTS_MEM.clear()
    # Force embedding code path ON
    os.environ['ENABLE_AGENT_EMBEDDINGS'] = '1'
    agent = Agent(name='EmbedBot')
    dummy_src = [Source(title='Ref', url='https://ex/ref')]
    k1 = KnowledgeEntry(topic='Neural network pruning', summary='Pruning reduces parameters for latency.', sources=dummy_src)
    k2 = KnowledgeEntry(topic='Classical music theory', summary='Chord progressions and harmony rules.', sources=dummy_src)
    agent.knowledge = [k1, k2]
    asyncio.get_event_loop().run_until_complete(_store_agent(agent))
    r = client.post(f"/api/agents/{agent.id}/query", json={"question":"How do pruning methods cut model size?","top_k":2})
    assert r.status_code == 200, r.text
    data = r.json()
    # Regardless of embedding availability, first topic should be pruning (semantic or token overlap)
    first_topic = data['used_entries'][0]['topic']
    assert 'pruning' in first_topic.lower()
