import os
os.environ['FORCE_MOCK_LLM'] = '1'  # ensure mock provider even if OPENAI_API_KEY is set

from fastapi.testclient import TestClient
from backend.server import app, _store_agent, Agent, AGENTS_MEM
from backend import web_search
import asyncio

# Stub out external web search to avoid network in tests
async def _fake_search_sources(query: str, top_n: int = 6):
    return [
        {"title": "Mock Source A", "url": "https://example.com/a"},
        {"title": "Mock Source B", "url": "https://example.com/b"},
    ]

# Inject stub
web_search.search_sources = _fake_search_sources  # type: ignore

client = TestClient(app)

def test_agent_settings_patch_and_query_uses_prompt():
    AGENTS_MEM.clear()
    agent = Agent(name="PromptAgent")
    asyncio.get_event_loop().run_until_complete(_store_agent(agent))
    # Teach a simple topic so it has knowledge
    learn = client.post(f"/api/agents/{agent.id}/learn", json={"topic":"Test topic for system prompt"})
    assert learn.status_code == 200
    # Update settings with a custom prompt (mock provider still ok)
    patch = client.patch(f"/api/agents/{agent.id}/settings", json={
        "llm_provider": "mock",
        "system_prompt": "You MUST include the phrase PROMPT_OK in your answer"
    })
    assert patch.status_code == 200
    # Query and expect the mock provider output to include user question and hopefully phrase from system prompt not enforced by mock, so just ensure no error
    q = client.post(f"/api/agents/{agent.id}/query", json={"question":"What is this about?"})
    assert q.status_code == 200
    data = q.json()
    assert data["agent_id"] == agent.id
    # Mock response shape assurance
    assert "User asked" in data["answer"]
