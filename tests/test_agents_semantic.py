from fastapi.testclient import TestClient
from backend.server import app, AGENTS_FILE, AGENTS_MEM, Agent, KnowledgeEntry, Source, _store_agent
import json, uuid, os

client = TestClient(app)

def setup_function(_):
    # isolate: clear in-memory and file
    AGENTS_MEM.clear()
    if AGENTS_FILE.exists():
        AGENTS_FILE.unlink()

def test_semantic_retrieval_prefers_more_relevant():
    # Create agent directly (faster than POST + learn endpoints for controlled summaries)
    agent = Agent(name="SemanticBot", description="Test semantic ranking")
    # Entry A: about quantum computing
    entry_a = KnowledgeEntry(
        topic="Quantum Computing Qubits",
        summary="Qubits leverage superposition and entanglement for parallel amplitude space.",
        sources=[Source(title="QC Intro", url="https://example.com/qc")]
    )
    # Entry B: about edge AI accelerators
    entry_b = KnowledgeEntry(
        topic="Edge AI Accelerators",
        summary=("Edge AI accelerators optimize inference latency using specialized tensor cores, "
                 "low-power DSP blocks, and efficient memory bandwidth techniques for on-device models."),
        sources=[Source(title="Edge AI", url="https://example.com/edge-ai")]
    )
    agent.knowledge = [entry_a, entry_b]
    # Persist (stores tokens and file)
    import asyncio
    asyncio.get_event_loop().run_until_complete(_store_agent(agent))

    # Query about edge AI inference latency
    q = {
        "question": "How do edge AI accelerators reduce inference latency?",
        "top_k": 2
    }
    resp = client.post(f"/api/agents/{agent.id}/query", json=q)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    used = data["used_entries"]
    # Expect first used entry to be edge AI (entry_b)
    assert used, "No entries returned"
    first_topics = [e["topic"] for e in used]
    assert first_topics[0].startswith("Edge AI"), f"Ranking failed, got order: {first_topics}"
    # Citations should include the edge AI source URL
    assert any("edge-ai" in c for c in (data.get("citations") or [])), "Missing expected citation"
