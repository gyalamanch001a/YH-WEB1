# Local Setup Guide

## 1. Prerequisites
- Python 3.11+
- Node.js 18+ (for frontend)
- MongoDB (local service) OR Docker Desktop OR MongoDB Atlas
- (Optional) OpenAI API key for real LLM answers

## 2. Environment Variables
Create / edit `backend/.env`:
```
MONGO_URL=mongodb://localhost:27017
DB_NAME=test_database
# OPENAI_API_KEY=sk-...
OPENAI_MODEL=gpt-4o-mini
```
Frontend override (`frontend/.env.local`):
```
REACT_APP_BACKEND_URL=http://127.0.0.1:8000
```

## 3. Virtual Environment & Dependencies
```
python -m venv .venv
. .venv/Scripts/Activate.ps1
pip install -r backend/requirements.txt
```

## 4. Start Backend (script)
```
# From project root
powershell -ExecutionPolicy Bypass -File .\run_backend.ps1 -AllowMongoMissing -OpenAIKey $env:OPENAI_API_KEY
```
Or directly:
```
python -m uvicorn backend.server:app --host 127.0.0.1 --port 8000 --reload
```

## 5. Start Frontend
```
cd frontend
npm install
npm start
```

## 6. Custom Local Domain (optional)
Add to hosts file:
```
127.0.0.1 brainy-search-2.preview.emergentagent.com
```
Then set `REACT_APP_BACKEND_URL=http://brainy-search-2.preview.emergentagent.com:8000`.

## 7. Testing
```
curl http://127.0.0.1:8000/api/
curl -X POST http://127.0.0.1:8000/api/search -H "Content-Type: application/json" -d '{"query":"test"}'
```

## 8. OpenAI Fallback
If no `OPENAI_API_KEY` is set, backend returns mock responses.

## 9. Troubleshooting
- Mongo down: use `-AllowMongoMissing` or start service.
- Port in use: run script with `-Port 8001`.
- Missing packages: `pip install -r backend/requirements.txt`.
- CORS issues: confirm frontend URL; CORS currently allows all.

## 10. Next Steps
- Add persistence for in-memory mode (optional JSON dump)
- Add authentication (JWT) if needed
