# YGH Dashboard – Complete Tab & Button Reference

> **Version:** 2.0 | **Last Updated:** January 2026

This document provides a comprehensive overview of every tab, button, and feature in the YGH (Your Growth Hub) dashboard application.

---

## Table of Contents

1. [Application Overview](#application-overview)
2. [Global Header Controls](#global-header-controls)
3. [Tab Reference](#tab-reference)
   - [Main (AI Search)](#1-main-ai-search)
   - [FIN-C](#2-fin-c-financial-command-center)
   - [Top Stocks](#3-top-stocks)
   - [News Search](#4-news-search)
   - [Learning](#5-learning)
   - [Docs](#6-docs)
   - [About](#7-about)
   - [Agents](#8-agents)
   - [Agent Run](#9-agent-run)
   - [Stats](#10-stats)
   - [Stock Board](#11-stock-board)
   - [Stock](#12-stock)
   - [API Explorer](#13-api-explorer)
   - [Market](#14-market)
4. [API Endpoints Summary](#api-endpoints-summary)
5. [Environment Variables](#environment-variables)

---

## Application Overview

YGH is a full-stack financial research and AI agent platform featuring:

- **Real-time stock data** via Yahoo Finance (yfinance)
- **AI-powered search** with source summarization
- **Autonomous agents** that learn from web content
- **Technical analysis** with levels, setups, and forecasts
- **News aggregation** from Yahoo Finance, Nasdaq, and MarketWatch
- **Market activity tracking** with Top 10 bullish/bearish rankings

**Tech Stack:**
- Backend: FastAPI + Uvicorn (Python 3.12)
- Frontend: Vanilla JS with modular static pages
- Data: SQLite for stock candles/predictions, JSON files for agents
- Charts: Chart.js with candlestick plugin

---

## Global Header Controls

These controls appear on every page in the top navigation bar:

| Control | Location | Purpose | Expected Outcome |
|---------|----------|---------|------------------|
| **🌓 Theme Toggle** | Top-right | Switch between light/dark mode | UI theme changes immediately; preference saved to localStorage |
| **LLM Provider Dropdown** | Header | Select AI provider (Mock/OpenAI) | Changes the LLM used for AI responses |
| **LLM Model Input** | Header | Specify model name (e.g., `gpt-4o-mini`) | Sets the model for OpenAI calls |
| **LLM Apply Button** | Header | Save LLM settings | Sends `POST /api/admin/llm` to update backend runtime config |
| **API Target Dropdown** | Header | Switch API backend (same-origin, 8000, 8001) | Redirects all API calls to selected backend |
| **API Apply Button** | Header | Apply API target change | Saves to localStorage and reloads page |
| **Health Badge** | Top-right | Shows server health status | Displays "OK" when server is running |

---

## Tab Reference

### 1. Main (AI Search)

**URL:** `/` or `/static/index.html`

**Purpose:** Perform AI-powered web searches with source summarization.

#### Buttons & Controls

| Element | Action | API Endpoint | Expected Outcome |
|---------|--------|--------------|------------------|
| **Query Textarea** | Enter search query | — | Text input for search terms |
| **Summarize Sources Checkbox** | Toggle source summarization | — | When checked, returns AI-generated summaries |
| **Search Button** | Execute search | `POST /api/search` | Returns sources with titles, URLs, snippets, and follow-up questions |
| **Repeat Last Button** | Re-run previous query | `POST /api/search` | Repeats the last search query |
| **Clear Results Button** | Clear output area | — | Clears the results panel |

#### Sample Output
```json
{
  "query": "AI chips momentum",
  "results": [
    {"title": "Nasdaq analysis: ai chips", "url": "https://www.nasdaq.com/articles/ai-chips-1", "snippet": "..."}
  ],
  "sources": [...],
  "follow_up_questions": ["Explore AI chips news", "Investment thesis for AI chips"]
}
```

---

### 2. FIN-C (Financial Command Center)

**URL:** `/static/fin.html`

**Purpose:** Comprehensive stock analysis hub with quotes, charts, news, and predictions.

#### Main Controls

| Element | Action | API Endpoint | Expected Outcome |
|---------|--------|--------------|------------------|
| **Ticker Input** | Enter stock symbol (e.g., NVDA) | — | Sets the ticker for all operations |
| **Interval Dropdown** | Select timeframe (1D/1H/5M) | — | Sets chart/data interval |
| **Live Quote Button** | Fetch real-time quote | `POST /api/stock/quote` | Returns current price, bid/ask, volume, market cap, PE ratio, etc. |
| **Update DB Button** | Store historical data | `POST /api/stock/upsert` | Downloads 3 months of candles and stores in SQLite; computes predictions |
| **Forecast Button** | Generate price forecast | `POST /api/stock/forecast` | Returns predicted high/low, entry/exit points, RSI, ATR |
| **Scan to Setups Button** | Analyze trading setups | `POST /api/scan-to-setups` | Returns setup names (Breakout, Pullback, Reversal) with scores |
| **Get Levels Button** | Calculate support/resistance | `POST /api/levels` | Returns 5 technical price levels |
| **Top 10 Button** | Refresh bullish/bearish lists | `GET /api/stock/top10` | Updates Top 10 Bullish and Bearish tables |

#### Sub-Tab Buttons

| Sub-Tab | Action | Data Source | Expected Outcome |
|---------|--------|-------------|------------------|
| **Details** | Show raw quote JSON | Local cache | Displays full quote response as JSON |
| **Summary** | Show formatted summary | Local cache | Displays key metrics in a grid (open, close, volume, PE, etc.) |
| **News** | Fetch ticker news | `GET /api/news?ticker=X` | Yahoo Finance news with Perplexity-style summary + curated sources |
| **Chart** | Render candlestick chart | `POST /api/stock/history` | Interactive candlestick chart with 1-month data |
| **Statistics** | Show key statistics | `/api/stock/details` | Beta, PE ratios, shares outstanding, etc. |
| **Profile** | Show company profile | `/api/stock/details` | Company name, sector, industry, employees, description |
| **Financials** | Show financial data | `/api/stock/details` | Revenue, margins, EBITDA, cash flow, debt |
| **Analysis** | Show trading setups | `POST /api/scan-to-setups` | Setup analysis with scores |

#### Sample Quote Output
```json
{
  "ticker": "NVDA",
  "currency": "USD",
  "current": 142.50,
  "details": {
    "previous_close": 140.25,
    "open": 141.00,
    "bid": 142.45,
    "ask": 142.55,
    "day_range": "140.50 - 143.20",
    "volume": 45000000,
    "market_cap": 3500000000000,
    "pe_ratio_ttm": 65.2
  }
}
```

---

### 3. Top Stocks

**URL:** `/static/top.html`

**Purpose:** View top performing and worst performing stocks by daily percent change.

#### Buttons & Controls

| Element | Action | API Endpoint | Expected Outcome |
|---------|--------|--------------|------------------|
| **Limit Input** | Set number of results (1-50) | — | Controls how many stocks to display |
| **Refresh Button** | Fetch latest rankings | `GET /api/stock/top10?limit=N` | Updates bullish and bearish tables |

#### Sample Output
```json
{
  "limit": 10,
  "bullish": [
    {"ticker": "SMCI", "prev_close": 45.20, "close": 52.30, "pct_change": 15.7}
  ],
  "bearish": [
    {"ticker": "INTC", "prev_close": 32.50, "close": 30.10, "pct_change": -7.4}
  ],
  "generated_at": "2026-01-18T12:00:00Z"
}
```

---

### 4. News Search

**URL:** `/static/news.html`

**Purpose:** Search for financial news and discover related stock tickers.

#### Section 1: AI News Search

| Element | Action | API Endpoint | Expected Outcome |
|---------|--------|--------------|------------------|
| **Query Input** | Enter search terms | — | Sets the news search query |
| **Summarize Sources Checkbox** | Toggle summaries | — | When checked, returns AI summaries |
| **Search Button** | Execute news search | `POST /api/search_v2` | Returns news articles with clickable source cards |

#### Section 2: Discover Stocks from News

| Element | Action | API Endpoint | Expected Outcome |
|---------|--------|--------------|------------------|
| **Query Input** | Enter topic (e.g., "semiconductor rally") | — | Sets discovery query |
| **Use Intraday Checkbox** | Reserved for future use | — | Currently unused |
| **Top N Input** | Number of tickers to discover | — | Limits discovered tickers (1-10) |
| **Discover Button** | Find related tickers | `POST /api/discover-stocks` | Returns discovered tickers + source cards |

#### Sample Discover Output
```json
{
  "query": "semiconductor rally",
  "tickers": ["NVDA", "AMD", "AVGO", "INTC", "QCOM"],
  "sources": [
    {"title": "Nasdaq activity for NVDA", "url": "https://www.nasdaq.com/market-activity/stocks/nvda"}
  ]
}
```

---

### 5. Learning

**URL:** `/static/learning.html`

**Purpose:** Educational resources and learning materials for trading.

| Element | Description |
|---------|-------------|
| Learning modules | Curated educational content about trading strategies |
| Resource links | External links to learning materials |

---

### 6. Docs

**URL:** `/static/docs.html`

**Purpose:** API documentation and configuration reference.

#### Buttons & Controls

| Element | Action | API Endpoint | Expected Outcome |
|---------|--------|--------------|------------------|
| **Refresh Button** | Reload weights | `GET /api/admin/weights` | Displays current ranking weights |
| **Save Button** | Update weights | `POST /api/admin/weights` | Saves new weight configuration to backend |

#### Weights Editor
Configure learning-to-rank weights used by FIN-C:
```json
{
  "rank_score": {
    "trend": 0.5,
    "volume": 0.3,
    "momentum": 0.2
  }
}
```

---

### 7. About

**URL:** `/static/about.html`

**Purpose:** Information about the YGH platform.

---

### 8. Agents

**URL:** `/static/agents.html`

**Purpose:** Create and manage AI research agents that learn from web content.

#### Section 1: Create Agent

| Element | Action | API Endpoint | Expected Outcome |
|---------|--------|--------------|------------------|
| **Name Input** | Enter agent name | — | Sets the agent's display name |
| **Description Input** | Enter agent description | — | Optional description of agent's focus |
| **Create Button** | Create new agent | `POST /api/agents` | Creates agent and refreshes list |

#### Section 2: Manage Agents

| Element | Action | API Endpoint | Expected Outcome |
|---------|--------|--------------|------------------|
| **View Button** | Show agent's knowledge | `GET /api/agents/{id}/knowledge` | Displays all knowledge entries |
| **Delete Button** | Remove agent | `DELETE /api/agents/{id}` | Shows confirmation, then deletes agent and knowledge |

#### Section 3: Learn Topic

| Element | Action | API Endpoint | Expected Outcome |
|---------|--------|--------------|------------------|
| **Agent Dropdown** | Select target agent | — | Sets which agent receives knowledge |
| **Topic Input** | Enter learning topic | — | Topic to search and learn from |
| **Max Sources Input** | Limit sources (1-12) | — | Controls how many URLs to fetch |
| **Learn Button** | Execute learning | `POST /api/search_v2` → `POST /api/agents/{id}/teach` | Searches, fetches content, and adds to agent knowledge |

#### Section 4: Modular AI Agent

| Element | Action | API Endpoint | Expected Outcome |
|---------|--------|--------------|------------------|
| **Goal Textarea** | Enter research goal | — | Primary research objective |
| **Context Input** | Optional JSON context | — | Watchlist, risk level, etc. |
| **Preferences Input** | Optional JSON preferences | — | Tone, audience settings |
| **Run Modular Agent Button** | Execute pipeline | `POST /api/search_v2` | Runs search → summary pipeline |
| **Clear Button** | Reset form | — | Clears all inputs |

#### Section 5: Autonomous Run

| Element | Action | API Endpoint | Expected Outcome |
|---------|--------|--------------|------------------|
| **Agent Dropdown** | Select agent | — | Agent that will perform autonomous learning |
| **Goal Input** | Enter research goal | — | What the agent should research |
| **Max Steps Input** | Iteration limit | — | Number of search-learn-run cycles |
| **Start Button** | Begin autonomous run | `POST /api/agents/{id}/autonomous_run` | Executes multi-step research with live logs |
| **Cancel Button** | Stop run | — | Sets cancel flag to stop iteration |

---

### 9. Agent Run

**URL:** `/static/agent-run.html`

**Purpose:** Query trained agents and view their responses.

#### Buttons & Controls

| Element | Action | API Endpoint | Expected Outcome |
|---------|--------|--------------|------------------|
| **Agent Dropdown** | Select agent to query | — | Sets target agent |
| **Question Input** | Enter your question | — | Question for the agent to answer |
| **Top K Input** | Number of knowledge entries | — | How many sources to retrieve |
| **Run Query Button** | Execute query | `POST /api/agents/{id}/run` | Returns answer based on agent's knowledge |

#### Sample Output
```json
{
  "query": "What are the key drivers for NVDA?",
  "answer": "Based on learned sources: AI chip demand, data center growth, gaming segment...",
  "sources": [
    {"id": "abc123", "source": "https://finance.yahoo.com/..."}
  ]
}
```

---

### 10. Stats

**URL:** `/static/stats.html`

**Purpose:** System statistics and performance metrics.

---

### 11. Stock Board

**URL:** `/static/stock_board.html`

**Purpose:** Dashboard view of tracked stocks with predictions.

---

### 12. Stock

**URL:** `/static/stock.html`

**Purpose:** Simple stock data viewer with synthetic data option.

#### Buttons & Controls

| Element | Action | API Endpoint | Expected Outcome |
|---------|--------|--------------|------------------|
| **Ticker Input** | Enter stock symbol | — | Sets target ticker |
| **Latest Button** | Get latest price | `GET /api/stock/latest?ticker=X` | Returns deterministic mock price based on ticker |
| **Synthetic Button** | Get synthetic series | `GET /api/stock/synthetic?ticker=X` | Returns 60-point synthetic price series for testing |

#### Sample Synthetic Output
```json
{
  "ticker": "NVDA",
  "series": [
    {"t": 0, "p": 100.25},
    {"t": 1, "p": 100.50},
    ...
  ]
}
```

---

### 13. API Explorer

**URL:** `/static/api.html`

**Purpose:** Live API introspection and testing.

#### Section 1: Endpoint Browser

| Element | Action | API Endpoint | Expected Outcome |
|---------|--------|--------------|------------------|
| **Refresh Button** | Reload OpenAPI spec | `GET /openapi.json` | Fetches and displays all available endpoints |
| **Filter Input** | Filter endpoints | — | Filters displayed routes by path or keyword |

#### Section 2: Web Search Tester

| Element | Action | API Endpoint | Expected Outcome |
|---------|--------|--------------|------------------|
| **Query Input** | Enter search query | — | Sets search query |
| **Top N Input** | Number of results | — | Limits result count |
| **Search Button** | Execute search | `GET /api/search?q=X&top_n=N` | Returns sources as clickable cards |

---

### 14. Market

**URL:** `/static/market.html`

**Purpose:** Nasdaq market activity overview.

#### Buttons & Controls

| Element | Action | API Endpoint | Expected Outcome |
|---------|--------|--------------|------------------|
| **Refresh Now Button** | Fetch latest activity | `GET /api/market/nasdaq/activity` | Returns fresh market data (forces cache refresh) |

#### Sample Output
```json
{
  "timestamp": 1737215000,
  "summary": {
    "most_active": ["NVDA", "AAPL", "TSLA", "AMD", "AMZN"],
    "gainers": ["SMCI", "AVGO", "ARM", "NFLX", "NOW"],
    "losers": ["INTC", "QCOM", "META", "IBM", "ORCL"],
    "retail_top5": ["NVDA", "TSLA", "AAPL", "AMZN", "MSFT"],
    "trending": ["NVDA", "ARM", "TSLA", "AAPL", "AMD"]
  }
}
```

---

## API Endpoints Summary

### Health & Admin
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/health` | Server health with uptime, LLM config, memory mode |
| POST | `/api/admin/llm` | Update LLM provider/model at runtime |
| GET/POST | `/api/admin/weights` | Get/update ranking weights |

### Search & Discovery
| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/search` | AI search with summaries |
| GET | `/api/search` | GET variant for API Explorer |
| POST | `/api/search_v2` | Enhanced search with Bing fallback |
| POST | `/api/discover-stocks` | Discover tickers from query |

### Stock Data
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/stock/latest` | Simple mock quote |
| GET | `/api/stock/synthetic` | Synthetic price series |
| POST | `/api/stock/quote` | Real-time Yahoo Finance quote |
| POST | `/api/stock/history` | Historical candles |
| POST | `/api/stock/upsert` | Store candles + compute predictions |
| POST | `/api/stock/forecast` | Price forecast with indicators |
| GET | `/api/stock/top10` | Top bullish/bearish by % change |
| GET | `/api/stock/list` | Tracked stocks with predictions |
| POST | `/api/stock/add` | Add ticker to tracked list |
| POST | `/api/stock/remove` | Remove ticker from tracked list |
| GET | `/api/stock/details` | Full profile, stats, financials |
| GET | `/api/stock/analysis` | Stored predictions from DB |

### Technical Analysis
| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/levels` | Support/resistance levels |
| POST | `/api/scan-to-setups` | Trading setup analysis |

### News
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/news` | Yahoo Finance news with fallbacks |

### Market Activity
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/market/nasdaq/latest` | Cached market activity (5-min TTL) |
| GET | `/api/market/nasdaq/activity` | Fresh market activity (force refresh) |

### Agents
| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/agents` | Create new agent |
| GET | `/api/agents` | List all agents |
| DELETE | `/api/agents/{id}` | Delete agent and knowledge |
| POST | `/api/agents/{id}/teach` | Teach agent from URL or text |
| GET | `/api/agents/{id}/knowledge` | Get agent's knowledge entries |
| POST | `/api/agents/{id}/run` | Query agent's knowledge |
| POST | `/api/agents/{id}/autonomous_run` | Start autonomous learning run |
| GET | `/api/autonomous_runs/{id}` | Get run status and logs |
| POST | `/api/autonomous_runs/{id}/cancel` | Cancel running autonomous run |
| POST | `/api/agents/{id}/learn/nasdaq-activity` | Teach market activity to agent |

---

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `STOCK_SYNTHETIC` | `0` | Use synthetic stock data (1=enabled) |
| `SCANNER_FORCE_MOCK` | `0` | Force mock scanning results (1=enabled) |
| `DEV_NO_CACHE` | `0` | Disable HTTP caching for development |
| `NASDAQ_SCRAPE_DISABLE` | `0` | Use static sample for market activity |
| `NASDAQ_REFRESH_SECS` | `300` | Cache TTL for market activity (seconds) |
| `BING_API_KEY` | — | Enable Bing for discover-stocks |
| `LLM_PROVIDER` | `mock` | Default LLM provider |
| `LLM_MODEL` | `gpt-4o-mini` | Default LLM model |
| `MONGO_URL` | — | MongoDB URL (enables persistent mode) |
| `PYTHONUNBUFFERED` | — | Set to `1` for live logs |

---

## Running the Server

### Using WSL Ubuntu

```bash
cd /mnt/c/Users/Admin/OneDrive/Documents/Pur-New
source purnew_env/bin/activate
python -m uvicorn server:app --host 127.0.0.1 --port 8000 --reload
```

### Access Points

- **Dashboard:** http://127.0.0.1:8000/
- **API Health:** http://127.0.0.1:8000/api/health
- **OpenAPI Docs:** http://127.0.0.1:8000/docs
- **OpenAPI JSON:** http://127.0.0.1:8000/openapi.json

---

## Troubleshooting

| Issue | Solution |
|-------|----------|
| "Server not responding" | Check if uvicorn is running on port 8000 |
| Empty news results | Server may be using mock data; check `BING_API_KEY` |
| "example.com" URLs | Server needs restart after code update |
| Chart not loading | Ensure Chart.js CDN is accessible |
| LLM not working | Verify OpenAI API key in environment |

---

*This document auto-generated based on source code analysis. For implementation details, see `server.py` and `static/app.js`.*
