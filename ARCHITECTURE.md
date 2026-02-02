# Project Architecture

This project is a minimal Perplexity-like app with stocks scanning and discovery.

- Backend: FastAPI (see `backend/server.py`)
  - API routes: search, sessions, scan-stocks, discover-stocks, scan-to-setups
  - Middleware: CORS any-origin, Request-ID
  - Lifespan: Pings Mongo; falls back to in-memory store if unreachable
  - Static UI: served from `backend/static/` at `/` and `/static`
- LLM Abstraction: `backend/llm/provider.py`
  - `LLMProvider` interface with `OpenAILLM` and `MockLLM`
  - Server selects provider at startup from env (OPENAI_API_KEY/OPENAI_MODEL)
- Scanner: `backend/scanner.py`
  - Async yfinance fetch, RSI14/ATR14/SMA20/50, breakout and volume filters
  - Cancellation-safe, concurrency throttled
- Discovery: `backend/news_search.py`
  - Bing News (needs `BING_API_KEY`) + ticker extraction; feeds scanner
- Config: `backend/config.py`
  - Centralized settings incl. scan limits (`SCAN_MAX_TICKERS`, `SCAN_BATCH_SIZE`)
- Runner: `run_backend.ps1`
  - Activates venv, loads `.env`, optional keys/limits flags; runs Uvicorn without reload for stability

Future improvements suggested:
- Caching layer for fetched pages and yfinance history (TTL-based)
- Pluggable providers for Azure OpenAI/Gemini/Claude via the same interface
- Basic metrics endpoint (latencies, cache hit rate)
- Feature flags via env for experimental endpoints