**Tabs Overview**

- **Home:** Project entry page. Open [index.html](index.html) in the browser to land on the main UI and access the tabs.
- **About:** Project description, credits, and high-level goals. See [static/about.html](static/about.html).
- **Docs (Weights Editor):** Editor and viewer for tuning backend weights and configuration. See [static/docs.html](static/docs.html).
- **FIN‑C (Stocks):** Primary stock interface for fetching live quotes, upserting historical candles into the local DB, running simple forecasts, and scanning for setups. Use [static/fin.html](static/fin.html).
- **Market:** Quick market snapshots (most active, gainers/losers, trending). See [static/market.html](static/market.html).
- **Stock / Stock List:** Manage tracked tickers, view predictions, run training/backtests, and export predictions. See [static/stock.html](static/stock.html).
- **Stock Board:** Ticker board / live grid overview for multiple symbols. See [static/stock_board.html](static/stock_board.html).
- **Chart:** Lightweight candlestick viewer for a single symbol. See [static/chart.html](static/chart.html).
- **News:** Search, summarize sources, and run the ticker discovery workflow. Use [static/news.html](static/news.html).
- **Agents:** Create and manage retrieval agents (create/delete, view knowledge). See [static/agents.html](static/agents.html).
- **Agent Run:** Run an individual agent against a query, view its answer, citations, and followup orchestration. See [static/agent-run.html](static/agent-run.html).
- **Autonomous Runs:** Start/poll/cancel long-running agent runs (server-side orchestration). Invoked from the Agent Run UI.
- **Learning:** Visual learning resources and patterns. See [static/learning.html](static/learning.html) and [static/learning.json](static/learning.json).
- **Alerts:** Alerts UI and CSS helpers. See [static/alerts.html](static/alerts.html) and [static/alerts.css](static/alerts.css).
- **API:** Interactive API reference and quick endpoints for health, stock, agents, and search. See [static/api.html](static/api.html).
- **Demo / Misc:** Small demo pages and legacy static pages preserved under [static/](static/).

**How to run locally (WSL/Ubuntu)**

1. Open WSL and change to the project root:

```bash
cd /mnt/c/Users/Admin/OneDrive/Documents/Pur-New
```

2. Activate the project virtualenv (adjust path if different):

```bash
source ./purnew_env/bin/activate
```

3. Start the FastAPI server (development):

```bash
export DEV_NO_CACHE=1
export PYTHONUNBUFFERED=1
export PYTHONPATH=$(pwd)
python -m uvicorn server:app --host 127.0.0.1 --port 8000 --reload --log-level debug
```

4. Open a browser and navigate to `http://127.0.0.1:8000` (or open specific pages under `/static/`, e.g. `http://127.0.0.1:8000/static/fin.html`).

If a page's interactive features (sources, followups, agent workflows) are empty, confirm the backend is running and that the corresponding endpoints exist (for example `/api/search`, `/api/search_v2`, `/api/agents`, `/api/stock/quote`).

**Notes**
- The frontend expects the backend to provide `sources` and `follow_up_questions` for the search flow — the server includes compatibility keys in `/api/search` and `/api/search_v2`.
- DEV_NO_CACHE=1 prevents 304 caching during development; keep it set when iterating on static assets.
- Persistent data (agents, knowledge, autonomous runs, stock DB) is stored in the `data/` folder.

If you'd like, I can expand any tab's section with field-level details and example API calls.
