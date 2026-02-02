# PurNew Project

## Overview
PurNew is a consolidated project that combines multiple functionalities into a single cohesive application. It includes:
- AI-powered research and financial scanning tools.
- Stock scanner with narrative setup generation.
- Learning resources for candlestick patterns.
- News discovery for financial tickers.
- Specialized research agents for knowledge accumulation and querying.
- Interactive dashboards for metrics and predictions.

## UI Interaction Map (tabs → buttons → endpoints)
- Core wiring: [static/app.js](static/app.js) (per-tab init functions), backend routes in [server.py](server.py).
- FIN-C (page [static/fin.html](static/fin.html), initFINC):
   - Live Quote → POST /api/stock/quote → renders summary/details and preloads chart + holdings.
   - Update DB → POST /api/stock/upsert.
   - Forecast → POST /api/stock/forecast.
   - Scan to Setups → POST /api/scan-to-setups.
   - Get Levels → POST /api/levels.
   - Finviz Snapshot → GET /api/finviz/snapshot?ticker=SYMBOL.
   - Top 10 Refresh/Apply filter → GET /api/stock/top10[?price_op&price].
   - Sub-tabs: Summary/Details (use last quote); News → GET /api/news?ticker=SYMBOL; Chart → POST /api/stock/history (Chart.js with optional live refresh); Holdings → POST /api/stock/holdings (also overlays blocks on chart); Analysis → POST /api/scan-to-setups; Profile/Financials/Statistics placeholders.
- Top Stocks (page [static/top.html](static/top.html), initTopStocks): Refresh → GET /api/stock/top10?limit=10.
- News Search (page [static/news.html](static/news.html), initNews): Search/Discover → POST /api/search_v2 (or /api/search) with query options.
- Market (page [static/market.html](static/market.html), initMarket): Market buttons call /api/market* endpoints as wired in initMarket.
- Stats (page [static/stats.html](static/stats.html), initStats): Loads summary via /api/stock/top10 and related stats helpers.
- Stock (page [static/stock.html](static/stock.html), initStock): Latest/Synthetic → GET /api/stock/latest or /api/stock/synthetic; analysis helpers per initStock.
- Agents (page [static/agents.html](static/agents.html), initAgents): Create/Delete/View/Learn/Auto-run forms → /api/agent/* routes.
- Agent Run (page [static/agent-run.html](static/agent-run.html), initAgentRun): Run/upload → /api/agent/run.
- API Explorer (page [static/api.html](static/api.html), initAPIExplorer/initAPISearch): Loads spec via GET /openapi.json, filters client-side.
- Docs (page [static/docs.html](static/docs.html), initDocs): Weights load/save → GET/POST /api/admin/weights.
- Header controls (all pages):
   - Health pill → GET /api/health.
   - LLM apply → POST /api/admin/llm.
   - API target selector stores base URL locally; safeFetch prepends it for subsequent calls.

### FIN-C: Live Quote flow (button → actions → endpoints)
- UI: button `#fetch-quote` (“Live Quote”) on [static/fin.html](static/fin.html).
- JS handler: in `initFINC` (see [static/app.js](static/app.js)) → safeFetch POST `/api/stock/quote` with ticker (default NVDA).
- On success: sets Summary sub-tab active and renders summary/details from the quote response.
- Background preload (same click):
   - Chart data via POST `/api/stock/history` → renders Chart.js candlesticks/lines.
   - Institutional/holdings via POST `/api/stock/holdings` → renders holdings cards and overlays blocks on chart.
   - Sub-tabs remain active: News (GET `/api/news`), Analysis (POST `/api/scan-to-setups`), Holdings (POST `/api/stock/holdings`), etc.

## Plain-language button guide (what happens when you click)
- FIN-C page ([static/fin.html](static/fin.html))
   - Live Quote: sends the ticker to /api/stock/quote; shows price/summary, then auto-loads chart (/api/stock/history) and holdings (/api/stock/holdings) so other tabs have data.
   - Top 10 cards: auto-refresh on page load and when the window regains focus; manual buttons call /api/stock/top10 with optional price filters; if the endpoint is down, a fallback list still renders so cards never stay blank.
   - Forecast: asks /api/stock/forecast for a model-based outlook and displays it.
   - Update DB: pushes the ticker to /api/stock/upsert to refresh stored fundamentals/prices.
   - Scan to Setups: runs /api/scan-to-setups and shows any trade setups returned.
   - Get Levels: calls /api/levels to fetch support/resistance levels.
   - Finviz Snapshot: opens /api/finviz/snapshot?ticker=... to show the scraped Finviz grid.
   - Sub-tabs: News (/api/news), Chart (/api/stock/history), Holdings (/api/stock/holdings), Analysis (/api/scan-to-setups) all reuse the last ticker you fetched.
- Top Stocks page ([static/top.html](static/top.html))
   - Refresh: grabs the latest leaderboard from /api/stock/top10 and repaints the table.
- News Search page ([static/news.html](static/news.html))
   - Search/Discover: posts your query to /api/search_v2 (fallback /api/search) and lists the articles found.
- Market page ([static/market.html](static/market.html))
   - Each market button hits its matching /api/market* route (e.g., indices, movers) and fills the cards with the response.
- Stats page ([static/stats.html](static/stats.html))
   - Loads headline stats using /api/stock/top10 plus helper calls wired in initStats to populate summary cards.
- Stock page ([static/stock.html](static/stock.html))
   - Latest: GET /api/stock/latest to show the newest tracked price snapshot.
   - Synthetic: GET /api/stock/synthetic to display a generated sample series for demos.
- Agents page ([static/agents.html](static/agents.html))
   - Create/Delete/View/Learn/Auto-run buttons call the corresponding /api/agent/* endpoints to manage an agent and its knowledge.
- Agent Run page ([static/agent-run.html](static/agent-run.html))
   - Run/Upload: sends the job to /api/agent/run and streams back the run status/output.
- API Explorer page ([static/api.html](static/api.html))
   - Load Spec: fetches /openapi.json, then lets you filter and try endpoints client-side.
- Docs page ([static/docs.html](static/docs.html))
   - Load/Save Weights: GET/POST /api/admin/weights to view or update weights stored on the backend.
- Header controls (all pages)
   - Health pill: pings /api/health to show if the backend is alive.
   - Apply LLM: POST /api/admin/llm to change the model provider/setting in memory.
   - API target selector: remembers the base URL locally so all requests are routed to your chosen backend.

### UI flow diagrams (quick visual)
```
FIN-C page [static/fin.html]
   Live Quote -> POST /api/stock/quote -> summary/details
                      -> POST /api/stock/history -> chart
                      -> POST /api/stock/holdings -> holdings + chart overlays
   Top 10 Refresh/Filter -> GET /api/stock/top10 -> top-10 table
   Forecast -> POST /api/stock/forecast -> forecast card
   Update DB -> POST /api/stock/upsert -> refresh stored fundamentals/prices
   Scan to Setups -> POST /api/scan-to-setups -> trade setups list
   Get Levels -> POST /api/levels -> support/resistance list
   Finviz Snapshot -> GET /api/finviz/snapshot?ticker=SYMBOL -> Finviz grid

Top Stocks page [static/top.html]
   Refresh -> GET /api/stock/top10 -> leaderboard table

News Search page [static/news.html]
   Search/Discover -> POST /api/search_v2 (or /api/search fallback) -> news results

Market page [static/market.html]
   Each market button -> GET matching /api/market* endpoint -> market cards

Stats page [static/stats.html]
   Load stats -> GET /api/stock/top10 (+ helpers) -> summary cards

Stock page [static/stock.html]
   Latest -> GET /api/stock/latest -> latest snapshot
   Synthetic -> GET /api/stock/synthetic -> demo series

Agents page [static/agents.html]
   Create/Delete/View/Learn/Auto-run -> /api/agent/* -> agent list/detail updates

Agent Run page [static/agent-run.html]
   Run/Upload job -> POST /api/agent/run -> streamed run status/output

API Explorer page [static/api.html]
   Load spec -> GET /openapi.json -> interactive try-it UI

Docs page [static/docs.html]
   Load/Save weights -> GET/POST /api/admin/weights -> weights table

Header controls (all pages)
   Health pill -> GET /api/health -> status badge
   Apply LLM -> POST /api/admin/llm -> in-memory model setting
   API target selector -> stores base URL locally -> safeFetch prepends it
```

### UI path cheat sheet (tab → page → key buttons)
- Main: /static/index.html → Search form → /api/search_v2 (fallback /api/search)
- FIN-C: /static/fin.html → Live Quote (/api/stock/quote) → auto Chart (/api/stock/history) + Holdings (/api/stock/holdings); Top 10 cards (/api/stock/top10); Forecast (/api/stock/forecast); Update DB (/api/stock/upsert); Scan to Setups (/api/scan-to-setups); Levels (/api/levels); Finviz (/api/finviz/snapshot)
- Top Stocks: /static/top.html → Refresh (/api/stock/top10)
- News Search: /static/news.html → Search/Discover (/api/search_v2 or /api/search)
- Market: /static/market.html → Market buttons (/api/market*)
- Stats: /static/stats.html → Load stats (/api/stock/top10 + helpers)
- Stock: /static/stock.html → Latest (/api/stock/latest); Synthetic (/api/stock/synthetic)
- Agents: /static/agents.html → Create/Delete/View/Learn/Auto-run (/api/agent/*)
- Agent Run: /static/agent-run.html → Run/Upload (/api/agent/run)
- API Explorer: /static/api.html → Load spec (/openapi.json)
- Docs: /static/docs.html → Load/Save weights (/api/admin/weights)
- Learning: /static/learning.html → Knowledge snapshots (/api/learning/snapshots), revert/apply (/api/learning/revert), view knowledge (/api/learning/knowledge)
- About/Tickers/Other static pages: served from /static/*.html; header controls work the same (Health /api/health, LLM /api/admin/llm, API target selector stored locally)

## Features
- **Agents**: Create and manage knowledge agents for research.
- **Stock Predictions**: Train and view stock predictions with RandomForest models.
- **News Discovery**: Discover relevant news for financial tickers.
- **Interactive Charts**: Visualize stock data with enriched indicators.

## Setup
1. Clone the repository.
2. Install dependencies using `pip install -r requirements.txt`.
3. Run the server: `python server.py`.
4. Access the application at `https://127.0.0.1:8000`.

## Endpoints
| Method | Path | Description |
|--------|------|-------------|
| POST   | /api/agents | Create an agent. |
| GET    | /api/agents | List all agents. |
| POST   | /api/agents/{id}/learn | Learn a topic. |
| POST   | /api/agents/{id}/query | Query an agent. |

## Documentation
For detailed documentation, refer to the `docs/` folder.

## Updated Dependencies

The following dependencies are required for the `Pur-New` project:

- fastapi
- uvicorn
- pygame
- pandas
- yfinance
- scikit-learn
- httpx
- python-dotenv
- starlette
- motor
- statsmodels
- pyjwt
- redis
- sentence-transformers
- psutil
- vaderSentiment
- tensorflow
- pytest
- playwright

## Running the Server

1. Activate the virtual environment:
   ```bash
   source purnew_env/bin/activate
   ```

2. Run the server:
   - WSL (auto SSL if certs exist):
     ```bash
     wsl -d ubuntu sh run_in_wsl.sh
     ```
   - Plain HTTP on alternate port (for quick tests):
     ```bash
     wsl -d ubuntu sh -lc "cd /mnt/c/Users/Admin/OneDrive/Documents/Pur-New; ./purnew_env/bin/python -m uvicorn server:app --host 127.0.0.1 --port 8001"
     ```

3. Access the application at:
    - HTTPS (if using SSL): https://127.0.0.1:8000
    - HTTP (alternate port): http://127.0.0.1:8001

## Quick Test Endpoints

- Health:
   ```bash
   curl -k https://127.0.0.1:8000/health || curl http://127.0.0.1:8001/health
   ```
- Snake game (headless test, returns score):
   ```bash
   curl -k https://127.0.0.1:8000/snake/start || curl http://127.0.0.1:8001/snake/start
   ```
- Static pages:
   - Main index: https://127.0.0.1:8000/ or http://127.0.0.1:8001/
   - Legacy backend pages (if present under `pur clone/backend/static`):
      - http://127.0.0.1:8001/backend-static/index.html
      - http://127.0.0.1:8001/app/agents.html (replace with any of: `api.html`, `chart.html`, `stock_board.html`, `news.html`, etc.)

## Nav helper: add_trading_nav.py

- Purpose: one-off utility to inject a `Trading Agent` menu item across all `static/*.html` nav bars, placing it just before the existing `Self-Learning` link.
- Usage: run from repo root (WSL or Windows) after adding a new static page or when navs need the Trading Agent link.
   - WSL: `python3 add_trading_nav.py`
   - Windows: `py add_trading_nav.py`
- Behavior: skips files that already contain `data-tab="trading-agent"`; otherwise inserts the link or, if no `Self-Learning` anchor is found, appends before the closing `</nav>`.
- Safety: script is idempotent; rerunning will not duplicate links once present. Review git diff after running and revert any unintended pages if needed.# YH-WEB1
