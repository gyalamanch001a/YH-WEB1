import json
import os
from pathlib import Path
from fastapi.testclient import TestClient

# Import the app
from backend.server import app, AGENTS_FILE

client = TestClient(app)


def test_agent_persistence_cycle(tmp_path):
    # Use a temp copy for agents file to avoid clobbering real data
    backup = None
    if AGENTS_FILE.exists():
        backup = AGENTS_FILE.read_text(encoding='utf-8')
    try:
        if AGENTS_FILE.exists():
            AGENTS_FILE.unlink()
        # 1. Create agent
        r = client.post('/api/agents', json={'name': 'PersistTest', 'description': 'Persistence validation'})
        assert r.status_code == 200, r.text
        agent = r.json()
        agent_id = agent['id']

        # 2. Teach knowledge (mock sources will be used if web fetch fails)
        learn = client.post(f'/api/agents/{agent_id}/learn', json={'topic': 'Edge AI inference acceleration', 'max_sources': 3})
        assert learn.status_code == 200, learn.text
        learned_entry = learn.json()['entry']
        assert learned_entry['topic']

        # 3. Query agent
        q = client.post(f'/api/agents/{agent_id}/query', json={'question': 'What differentiates edge AI accelerators?', 'top_k': 3})
        assert q.status_code == 200, q.text
        data = q.json()
        assert data['used_entries'], 'No used entries returned'
        # Citations can be empty if no sources but normally not
        assert 'citations' in data

        # 4. Confirm persistence file written
        assert AGENTS_FILE.exists(), 'agents.json not created'
        file_agents = json.loads(AGENTS_FILE.read_text(encoding='utf-8'))
        assert any(a['id'] == agent_id for a in file_agents), 'Agent not found in file'

    finally:
        # Restore original agents file if existed
        if backup is not None:
            AGENTS_FILE.write_text(backup, encoding='utf-8')
        elif AGENTS_FILE.exists():
            # Clean up temp file
            try:
                AGENTS_FILE.unlink()
            except OSError:
                pass
