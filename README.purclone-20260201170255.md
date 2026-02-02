#!/usr/bin/env python3
# YGH

Lightweight research + financial scanning web app with:
- AI search (LLM backed)
- Stock scanner & narrative setup generator (FIN-C)
- Learning tab (candlestick / pattern reference)
- News discovery for tickers
- Agents: create specialized research agents that can learn topics from the web and answer questions using their accumulated knowledge.
- Stats dashboard for agent & run metrics
- Incremental stock learning with interactive candlestick charts
- New Stock Predictions tab: add (or paste multiple) tickers, train RandomForest high/low predictors, view latest predicted range with interactive chart, export CSV, run simple backtests.

## New Agent Feature

### Concepts
- Agent: Named container of knowledge entries.
- Knowledge Entry: Result of a learn action on a topic (summary + sources).

### Endpoints
| Method | Path | Description |
|--------|------|-------------|
| POST | /api/agents | Create an agent `{ name, description? }` |
| GET | /api/agents | List agents (with knowledge arrays) |
| POST | /api/agents/{id}/learn | Ingest a topic `{ topic, max_sources? }` |
| POST | /api/agents/{id}/query | Ask a question `{ question, top_k? }` using stored knowledge |

### Learn Flow
1. User supplies a topic.
2. Backend performs web source discovery (best effort) or mock fallback.
3. LLM summarizes into bullet points.
4. Knowledge entry is appended to the agent.

### Query Flow
1. User asks a question selecting an agent.
2. Most recent knowledge entries (top_k) are concatenated as context.
3. LLM produces an answer constrained to that context.

### Frontend Tabs
- Agents: create agent, trigger learn, view knowledge table.
- Agent Run: select agent and ask questions; shows answer + which entries were used.
- Stats: aggregated metrics (agents, knowledge, runs, tokens) + per-agent breakdown.
- FIN-C / News / Learning / Docs / About as described above.

## Stats Endpoint
Endpoint: `GET /api/stats/agents`

Returns aggregate + per-agent JSON:
```
{
	"total_agents": 2,
	"total_knowledge_entries": 14,
	"total_runs": 5,
	"runs_by_status": { "succeeded": 3, "failed": 1, "cancelled": 1 },
	"total_tokens": 1290,
	"avg_tokens_per_entry": 92.14,
	"agents": [
		 {
			 "id": "...",
			 "name": "ResearchBot",
			 "knowledge_count": 7,
	Current Features:
	1. Add/remove tickers (paste multiple separated by space/comma/newline in the input and click Add).
	2. Start asynchronous training (downloads recent daily data, computes indicators, trains RandomForest high/low models per ticker).
	3. View last close and predicted next-bar high/low values in a table.
	4. Interactive candlestick chart (lazy loads `lightweight-charts`).
	5. CSV export of latest predictions via `Export` button.
	6. Per-ticker simple rolling backtest with equity metrics (CAGR, Sharpe, Max Drawdown, Trades, HitRate) via `Backtest` button.
	7. Model persistence: trained models are saved to `backend/stock_models/` (pickle + `index.json`) and auto-loaded on restart.
}
```
Use the UI Stats tab for a formatted table.

## Incremental Stock Learning
Teach an agent a ticker by entering a ticker symbol (e.g. `AAPL`) in the **Learn Topic** field.

Behavior:
1. **Initial fetch**: ~1 year of daily OHLC data (via `yfinance`; fallback mock if unavailable).
2. **Incremental fetch**: Subsequent learns request recent window (30 days) and keep only candles strictly after last stored timestamp.
3. Each batch creates a knowledge entry with topic `STOCK:TICKER` and summary noting `initial fetch` or `incremental +N`.
4. Learn response includes `candles` array: `[ { t: ISO8601, o, h, l, c, v }, ... ]` enabling frontend chart rendering.
5. Frontend loads `lightweight-charts` on demand for an interactive candlestick time chart.

Sample initial response:
```
{
	"agent_id":"...",
	"entry": { "topic":"STOCK:AAPL", "summary":"AAPL initial fetch: 252 candles captured.", ... },
	"candles":[ {"t":"2024-10-04T00:00:00","o":170.12,"h":172.0,"l":169.3,"c":171.55,"v":53400123}, ... ]
}
```

Incremental follow-up:
```
{
	"entry": { "topic":"STOCK:AAPL", "summary":"AAPL incremental +2 candles captured.", ... },
	"candles": [ {"t":"2025-10-03T00:00:00",...}, {"t":"2025-10-04T00:00:00",...} ]
}
```

Potential extensions (not yet implemented): interval selection (e.g. `1h`), consolidated historical endpoint, technical indicator enrichment, multi-ticker batch learning.

## Running (Development)
Install backend deps:
```
pip install -r backend/requirements.txt
```
Run backend (example):
```
uvicorn backend.server:app --reload
```
Open in browser: http://127.0.0.1:8000

### Rate limit mitigation
Yahoo Finance throttles aggressively when the same symbols are requested in short bursts. If you frequently see `YFRateLimitError` or slow responses:

- Set a longer per-symbol failure cooldown so the backend stops hammering yfinance after a 429:
	```powershell
	$env:YF_DL_FAIL_COOLDOWN_SEC = "420"
	```
- Force deterministic synthetic candles instead of live data during development:
	```powershell
	$env:STOCK_SYNTHETIC = "1"
	```
- Reduce UI polling (Stock tab auto-refresh) by widening the refresh interval in `backend/static/app.js` if you're running locally on a free connection.

Both env vars can be placed in `.env` for uvicorn to read on startup.

### Stock Predictions Tab
The legacy Tkinter GUI has been ported to the web interface under the new "Stock" tab. Features:
- Add/remove tickers
	If Mongo is unreachable, agents & sessions persist only in memory for the process lifetime (warning logged once). Stock model files and indices still persist because they use the filesystem, independent of Mongo.
- Load a lightweight candlestick chart (lazy loads `lightweight-charts` CDN)

API endpoints backing the tab:
- `POST /api/stock/add { symbol }`
- `POST /api/stock/remove { symbol }`
- `GET /api/stock/list` -> `{ items: [{ticker,last_close,pred_high,pred_low}], training: bool }`
- `POST /api/stock/train` -> starts background training thread
- `GET /api/stock/chart/{symbol}` -> `{ candles: [{ time, open, high, low, close }] }`
- `POST /api/stock/fetch { symbol, force_live?:bool }` -> one-off on-demand fetch (bypasses synthetic when `force_live=true`) storing raw enriched data for that ticker without model retrain.

Modeling notes:
- Indicators: SMA20, EMA20, RSI14, ATR14
- Targets: next bar High and Low (shifted by -1)
- Models: RandomForestRegressor (n_estimators=60) for each target
- Features: all non-price columns with no missing values

Limitations / Next Steps:
- No persistence yet for trained models across restarts (in-memory only)
- No CSV export or alerting in web tab presently
- Rate limiting from Yahoo Finance can delay training; consider adding per-ticker backoff
 - Synthetic fallback currently all-or-nothing (env var control)

## Configuration
Environment variables (key set):

Core:
- `OPENAI_API_KEY` : Enable real OpenAI LLM calls when present.
- `MONGO_URL` : MongoDB connection string. If absent/unreachable, falls back to in-memory + JSON file persistence.

Agent / LLM Controls:
- `FORCE_MOCK_LLM=1` : Force the mock LLM globally (ignores OpenAI key) to avoid network usage in dev/tests.
- `OPENAI_FALLBACK_TO_MOCK=1` (default) : On quota / 429 errors during autonomous runs, automatically switch to mock provider and continue.
- Per-Agent overrides via PATCH `/api/agents/{id}/settings` body fields: `llm_provider` (`openai|mock`), `llm_model`, `system_prompt`.

Autonomous Run (Auto-Research) Feature:
- `AUTO_ENABLE=0|1` (default 1) : Master switch for enabling the autonomous run endpoints.
- `AUTO_MAX_STEPS_DEFAULT` (default 3) : Default step count when client omits max_steps.
- `AUTO_JACCARD_STOP` (default 0.7) : Early-stop threshold based on Jaccard similarity of successive step token sets.

Other:
- `AGENTS_BACKUP_COUNT` : How many rotated `agents.json.bakN` backups to keep (default 3).
- `MONGO_TIMEOUT_MS` : Millisecond timeout for initial Mongo connection attempt.
- `STOCK_SYNTHETIC=1` : Force all stock data to use internal deterministic synthetic OHLCV generator; UI shows badges.

Testing Hints:
- Set `FORCE_MOCK_LLM=1` and stub `web_search.search_sources` for deterministic tests.
- Lower `AUTO_JACCARD_STOP` (e.g. 0.05) to force early termination in similarity tests.

## Notes
If Mongo is unreachable, agents & sessions persist only in memory for the process lifetime.
Stock learning metadata (last fetch timestamps) is stored per-agent in an internal `meta` dictionary.

Autonomous Run Logging Highlighting:
- Rows with quota fallback or error messages are highlighted in the Agent Run UI for quick triage.

Retry / Backoff:
- Non-quota transient LLM chat errors in autonomous runs are retried with exponential backoff before failing or falling back (if eligible).

### Synthetic Mode Details
When `STOCK_SYNTHETIC=1`:
1. Historical prices come from a deterministic stochastic process per ticker (anchor 5–250 + mild drift/vol).
2. `/api/stock/list` rows include: `rsi14`, `atr14`, `synthetic`, `source`.
3. Frontend shows a badge next to each synthetic ticker plus a legend and header note when all rows synthetic.
4. Diagnostic endpoint: `GET /api/stock/source_map` returns `{ TICKER: { source, synthetic, last_close, rsi14, atr14 } }`.
Unset the variable to return to live yfinance data.

## Recent Enhancements (Backfill & History)

### UI Additions & Watchlist Enhancements
	- Add: sends `POST /api/stock/add` then appends to watchlist (also `POST /api/stock/watchlist/add`).
	- Del: sends `POST /api/stock/remove` (using entered symbol or current active) and removes from watchlist (also `POST /api/stock/watchlist/remove`).
	- Star Toggle: Each ticker row now has a star (☆ / ★). Clicking toggles membership in the watchlist and calls the appropriate server watchlist endpoint.
	- Drag & Drop Reorder: Watchlist items are draggable. Reordering updates localStorage immediately and pushes the full ordered list to `POST /api/stock/watchlist/set`.
	- Bulk Import: Paste comma, space, semicolon, or newline separated symbols into the Bulk Import textarea and click Import. Symbols are deduplicated, added (server + watchlist) sequentially, then tickers list refreshes.
	- Client/Server Sync: On load the client fetches `/api/stock/watchlist`, merges any server-only symbols into the local set (preserving local order first), persists locally, and if divergent pushes merged order back to server for consistency.
	- Per-User Persistence: Watchlists are now per user via a cookie (`WLUID`) mapping to individual JSON files under `watchlists/`. Legacy `watchlist.json` is imported into a synthetic `legacy` user once.
	- Optimistic Batched Reorder: Drag/drop operations mark the watchlist dirty and a debounced (500ms) flush posts the new order, reducing chatty writes.
	- Visual Drag Placeholder: A thin blue bar indicates the insertion position while dragging.
	- Quick Filter: A filter input above the watchlist narrows visible symbols (drag disabled while filtering to avoid index confusion).
	- Visual Feedback: Star icons turn gold (★) for symbols in the watchlist; gray (☆) otherwise.
		- Export / Import: Export current watchlist via ⤓ button (`GET /api/stock/watchlist/export`). Bulk import / import endpoint (`POST /api/stock/watchlist/import`) supports `mode=merge|replace`.
		- Legacy Merge: ⇄ button invokes `POST /api/stock/watchlist/legacy_merge` to merge old `watchlist.json` then deletes it.
		- Metrics Endpoint: `/api/stock/watchlist/metrics` summarizes user count, total symbols, and top frequency symbols.

	### Authentication (Lightweight JWT)
	- Endpoints:
		- `POST /api/auth/register` {username,password} -> {access_token}
		- `POST /api/auth/login` {username,password} -> {access_token}
	- Add `Authorization: Bearer <token>` header to associate watchlist with `user:<username>` rather than cookie id.
	- Cookie fallback (`WLUID`) remains for anonymous users; upgrading to an account starts using the auth namespace without migrating old anon list (future improvement: merge anon to auth on first login).

	### New Watchlist API Summary
	| Endpoint | Method | Purpose |
	|----------|--------|---------|
	| /api/stock/watchlist | GET | Get current user's watchlist |
	| /api/stock/watchlist/add | POST | Add single symbol |
	| /api/stock/watchlist/remove | POST | Remove single symbol |
	| /api/stock/watchlist/set | POST | Replace full ordered list |
	| /api/stock/watchlist/export | GET | Download JSON {user,symbols} |
	| /api/stock/watchlist/import | POST | Import symbols (merge/replace) |
	| /api/stock/watchlist/legacy_merge | POST | Merge legacy file then delete |
	| /api/stock/watchlist/metrics | GET | Aggregate stats |

## License
Internal / TBD

## Authentication & Security Enhancements (Latest)

### Access & Refresh Tokens

### Endpoints
| Method | Path | Description |
|--------|------|-------------|
| POST | /api/auth/register | Create user or idempotent return if existing (valid password). Returns access+refresh. |
| POST | /api/auth/login | Authenticate; migrates legacy hash; merges anonymous watchlist. Returns access+refresh & migration metadata. |
| POST | /api/auth/refresh | Rotate refresh: input `{refresh_token}` -> new pair `{access_token, refresh_token, rotated:true}`. Old refresh revoked. |
| POST | /api/auth/revoke | Revoke a specific refresh token or all (`{refresh_token}` or `{all:true}`) using access token auth. |

### Login Watchlist Migration
If an anonymous cookie watchlist exists when you log in and your user list is empty, it is migrated; otherwise merged (dedup preserving user order). Response fields:
`watchlist_migrated`, `watchlist_merged`, `watchlist_added`, `watchlist_count`.

### Password Hashing

### Rate Limiting (In-Memory / Optional Redis)
Per-IP sliding window limits:
| Endpoint | Limit |
|----------|-------|
| /auth/register | 10 / min |
| /auth/login | 30 / min |
| /auth/refresh | 60 / min |
| /auth/revoke | 20 / min |

If `REDIS_URL` is set (pending enhancement), limiter will use Redis keys for distributed deployments; otherwise in-process only (resets on restart).

### WebSocket Prediction Events
`/api/stock/alerts/ws` now multiplexes both alert triggers and early model prediction events:

### Realtime Performance & Reduced Polling (New)
The alerts websocket also broadcasts periodic training/performance snapshots to eliminate the need for rapid REST polling.

Additional event types:
| Event | Description |
|-------|-------------|
| perf.update | Every ~5s: `{ type:'perf.update', training:{ active, done, total }, ts }` replacing `/api/stock/perf` polling. |

Client Guidance:
1. Open a single websocket connection on UI load.
2. Update in-memory state for training progress & alerts from events.
3. If websocket fails after retries, fallback to low-frequency (>=5s) polling.

Server Changes:

Rate Limit Resilience:

Environment Additions:
| Variable | Purpose | Default |
|----------|---------|---------|
| YF_DL_COOLDOWN_SEC | Min seconds between live fetch attempts per symbol | 60 |

Example WebSocket Client:
```javascript
const ws = new WebSocket(((location.protocol==='https:')?'wss':'ws')+'://'+location.host+'/api/stock/alerts/ws');
ws.onmessage = ev => {
	const msg = JSON.parse(ev.data);
	switch(msg.type){
		case 'perf.update': renderTraining(msg.training); break;
		case 'alerts.init': renderAlerts(msg.active); break;
		case 'alerts.triggered': appendTriggered(msg.alerts); break;
		case 'prediction.new': handlePrediction(msg); break;
	}
};
```

### Refresh Token Revocation Scripts
Planned CLI utility (`python -m backend.auth_prune`) will prune expired refresh token JTIs from `users.json` (see roadmap). For now, tokens naturally expire via JWT `exp` and are removed on rotation or manual revoke.

### Environment Variables (Additions)
| Variable | Purpose | Default |
|----------|---------|---------|
| PBKDF2_ITERATIONS | Hash strengthening iterations | 480000 |
| JWT_SECRET | Symmetric signing key | dev-secret-change |
| REDIS_URL | (Future) Enable Redis rate limiting | (unset) |

### Security Considerations / Roadmap

### Example Auth Flow
1. Register: `POST /api/auth/register {"username":"alice","password":"secret"}` -> receive tokens.
2. Authenticated request: `Authorization: Bearer <access_token>`.
3. When access expires: `POST /api/auth/refresh {"refresh_token":"..."}` -> new pair.
4. Compromise suspicion: `POST /api/auth/revoke {"all":true}` with access token to revoke all refresh tokens.

### Recent UI Adjustments (Stock Board)
The standalone stock board (`/static/stock_board.html`) now uses dropdown menus for Indicators and Alerts instead of embedding these panels inline:
- Indicators ▾: Toggle SMA20, EMA20, RSI14, ATR14, MACD, Bollinger Bands; placeholder custom expression inputs retained.
- Tools ▾: Manage alerts (create / reload / view triggers) with WebSocket-driven updates.
Both dropdowns close automatically when clicking outside or pressing their ✕ button.

### Bulk Training Endpoint
Added alias endpoint for clarity when initiating a full retrain from the UI:
```
POST /api/stock/train/all
=> { "started": true|false, "tickers": [...], "count": <int>, "training": true|false }
```
This wraps the same service call as `POST /api/stock/train` but returns the targeted tickers list and count for immediate frontend progress initialization.

### Chart Timestamp Fix
The stock board previously divided epoch seconds by 1000 again during candle mapping, compressing the time scale. Client logic now uses backend-provided seconds directly.


