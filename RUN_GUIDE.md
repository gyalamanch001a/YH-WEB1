# Run Guide

Concise steps to set up and run the backend API in the future.

## 1. Prerequisites
- Windows 10/11 PowerShell
- Python 3.11 installed (in PATH)
- Virtual environment already created at .venv (if not: `python -m venv .venv`)
- One of:
  - Local MongoDB service (default port 27017), OR
  - Docker Desktop (to run a Mongo container), OR
  - MongoDB Atlas connection string
- (Optional) OpenAI API key for real LLM responses (`OPENAI_API_KEY`)
- (Optional) Bing API key for web discovery (`BING_API_KEY`)

## 2. Activate Virtual Environment
PowerShell (from project root):
```
.venv\Scripts\Activate.ps1
```
Prompt should show: `(.venv)`

## 3. Install/Update Dependencies (only if needed)
```
pip install -r requirements.txt
```

## 4. Configure Environment Variables
# Run Guide (Windows / PowerShell)
Set them each session (PowerShell):
```
$env:MONGO_URL="mongodb://localhost:27017"
$env:DB_NAME="test_database"
# Optional for OpenAI
# $env:OPENAI_API_KEY="sk-..."
# $env:OPENAI_MODEL="gpt-4o-mini"
# Optional for Bing
# $env:BING_API_KEY="<your-bing-key>"
```
(You can put these in a `.env` file in `backend/` too.)

### Example backend/.env
```
MONGO_URL=mongodb://localhost:27017
DB_NAME=test_database
# OPENAI_API_KEY=sk-...
OPENAI_MODEL=gpt-4o-mini
BING_API_KEY=<your-bing-key>
```

## 5. Start MongoDB
Choose ONE method:

A) Local service (if installed):
```
net start MongoDB
```

B) Docker (after Docker Desktop running):
```
docker run -d -p 27017:27017 --name mongo mongo:7
```
If container already exists but stopped:
```
docker start mongo
```

C) Atlas:
- Get connection string and set `MONGO_URL` accordingly (e.g. `mongodb+srv://...`).

## 6. Launch the API Server
Recommended runner (installs deps if needed, waits for health, optional browser open):
```
powershell -ExecutionPolicy Bypass -File .\run_backend.ps1 -Open -Install -Host 127.0.0.1 -Port 8000
```
LAN binding example:
```
powershell -ExecutionPolicy Bypass -File .\run_backend.ps1 -Open -Install -Host 192.168.5.143 -Port 8000
```
Manual start (when env already set):
```
python -m uvicorn backend.server:app --host 127.0.0.1 --port 8000 --reload
```

- App: http://127.0.0.1:8000/
- Docs: http://127.0.0.1:8000/docs

## 7. Test the API
```
http://127.0.0.1:8000/api/
```
Docs:
```
http://127.0.0.1:8000/docs
```
```
curl -X POST http://127.0.0.1:8000/api/search -H "Content-Type: application/json" -d '{"query":"test question"}'
```

## 8. OpenAI Integration and LLM controls
- If `OPENAI_API_KEY` is set and `openai` package installed, real LLM answers are returned. Otherwise, falls back to MockLLM.
- Runtime switch (admin):
  - PowerShell example:
    ```
    Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/admin/llm' -Method Post -Body (@{ provider='mock' } | ConvertTo-Json) -ContentType 'application/json'
    ```
    ```
    Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/admin/llm' -Method Post -Body (@{ provider='openai'; model='gpt-4o-mini' } | ConvertTo-Json) -ContentType 'application/json'
    ```
- Per-request override for `/api/search` JSON body:
  ```json
  { "query": "your question", "llm_provider": "openai|mock", "model": "gpt-4o-mini" }
  ```

## 9. Web discovery (optional)
To discover tickers from recent news and scan them:
- Set your Bing key in this shell before running:
  - PowerShell:
    - `$env:BING_API_KEY="<your-bing-key>"`
- Start the backend and open the UI. Use the "Discover from web" box, or call the API:

Example API call:

If the key is missing, the endpoint returns an error with a hint.

```
```

## 11. Common Issues
| Problem | Cause | Fix |
|---------|-------|-----|
| ModuleNotFoundError | Venv not active | Activate venv again |
| Cannot connect to Mongo | Mongo not running / wrong URL | Start Mongo / verify `MONGO_URL` |
| Docker pipe error | Docker Desktop not running / no admin | Start Docker Desktop |
| Deprecation warning | FastAPI events | Already migrated to lifespan |
| Mock answers only | No OpenAI key | Set `OPENAI_API_KEY` |

## 12. Stopping Services
```
Ctrl+C (backend)
docker stop mongo   # if using container
docker rm mongo     # optional cleanup
```

## 13. Quick One-Line (after first setup)
```
. .venv\Scripts\Activate.ps1; $env:MONGO_URL="mongodb://localhost:27017"; $env:DB_NAME="test_database"; python -m uvicorn backend.server:app --reload
```
With OpenAI:
```
. .venv\Scripts\Activate.ps1; $env:OPENAI_API_KEY="sk-..."; python -m uvicorn backend.server:app --reload
```

## 14. Verify Environment Vars
```
echo $env:MONGO_URL; echo $env:DB_NAME; echo $env:OPENAI_API_KEY
```

## 15. Updating Dependencies
```
pip install --upgrade <package>
```
Optionally freeze:
```
pip freeze > requirements.txt
```

## 16. Frontend Local Override
Create `frontend/.env.local`:
```
REACT_APP_BACKEND_URL=http://127.0.0.1:8000
```
Restart frontend dev server if already running.

## 17. Next Steps
- Add persistence layer for in-memory mode
- Add auth / rate limiting
- Add streaming responses for LLM

Done. Use this file as your quick reference.
