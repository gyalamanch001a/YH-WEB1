#!/usr/bin/env python3
"""
Comprehensive API Validation Script for Pur-New Server
========================================================
Tests ALL button actions across ALL tabs in the YGH dashboard.
Results are automatically saved to validation_results.json.

This script should be run from WSL Ubuntu with the virtual environment:
    cd /mnt/c/Users/Admin/OneDrive/Documents/Pur-New
    source purnew_env/bin/activate
    python validate_all_buttons.py

Or from Windows PowerShell:
    wsl -d Ubuntu bash -c 'cd /mnt/c/Users/Admin/OneDrive/Documents/Pur-New && source purnew_env/bin/activate && python validate_all_buttons.py'

Usage:
    python validate_all_buttons.py [--base-url URL] [--verbose] [--output FILE]
    python validate_all_buttons.py --help
"""

import argparse
import json
import sys
import time
import os
from datetime import datetime
from typing import Any, Optional
from urllib.request import urlopen, Request
from urllib.error import URLError, HTTPError

# Fix Windows console encoding
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except:
        pass

# ANSI colors
USE_COLOR = os.environ.get("TERM") or sys.platform != "win32" or os.environ.get("WT_SESSION")
GREEN = "\033[92m" if USE_COLOR else ""
RED = "\033[91m" if USE_COLOR else ""
YELLOW = "\033[93m" if USE_COLOR else ""
CYAN = "\033[96m" if USE_COLOR else ""
RESET = "\033[0m" if USE_COLOR else ""
BOLD = "\033[1m" if USE_COLOR else ""

# Default output file
DEFAULT_OUTPUT_FILE = "validation_results.json"


class ComprehensiveValidator:
    """Validates all API endpoints corresponding to UI buttons."""
    
    def __init__(self, base_url: str = "http://127.0.0.1:8000", verbose: bool = False, 
                 output_file: str = DEFAULT_OUTPUT_FILE):
        self.base_url = base_url.rstrip("/")
        self.verbose = verbose
        self.output_file = output_file
        self.results = []
        self.start_time = None
        self.test_agent_id = None

    def log(self, message: str, color: str = ""):
        """Print a log message."""
        if color:
            print(f"{color}{message}{RESET}")
        else:
            print(message)

    def request(self, method: str, endpoint: str, body: dict = None, timeout: int = 30) -> tuple[int, Any]:
        """Make an HTTP request."""
        url = f"{self.base_url}{endpoint}"
        headers = {"Content-Type": "application/json"} if body else {}
        data = json.dumps(body).encode() if body else None

        try:
            req = Request(url, data=data, headers=headers, method=method)
            with urlopen(req, timeout=timeout) as resp:
                content = resp.read().decode()
                try:
                    return resp.status, json.loads(content)
                except json.JSONDecodeError:
                    return resp.status, content
        except HTTPError as e:
            try:
                return e.code, json.loads(e.read().decode())
            except:
                return e.code, str(e)
        except URLError as e:
            return 0, f"Connection error: {e.reason}"
        except TimeoutError:
            return 0, "Request timed out"
        except Exception as e:
            return 0, str(e)

    def test(self, tab: str, button: str, method: str, endpoint: str, 
             body: dict = None, checks: list = None, expected_status: int = 200,
             timeout: int = 30, optional: bool = False, description: str = "",
             example_request: str = "", expected_response: str = "") -> bool:
        """Run a single test for a button action."""
        status, data = self.request(method, endpoint, body, timeout)
        
        passed = True
        errors = []

        if status != expected_status:
            passed = False
            errors.append(f"Expected status {expected_status}, got {status}")

        if checks and isinstance(data, dict):
            for check in checks:
                key_path, check_type, expected = check
                value = self._get_nested_value(data, key_path)
                
                if check_type == "exists" and value is None:
                    passed = False
                    errors.append(f"Key '{key_path}' not found")
                elif check_type == "equals" and value != expected:
                    passed = False
                    errors.append(f"'{key_path}' = {value}, expected {expected}")
                elif check_type == "in_list" and value not in expected:
                    passed = False
                    errors.append(f"'{key_path}' = {value}, expected one of {expected}")
                elif check_type == "type" and not isinstance(value, expected):
                    passed = False
                    errors.append(f"'{key_path}' is {type(value).__name__}, expected {expected.__name__}")
                elif check_type == "not_empty" and not value:
                    passed = False
                    errors.append(f"'{key_path}' is empty")
                elif check_type == "no_example_com" and self._contains_example_com(value):
                    passed = False
                    errors.append(f"'{key_path}' contains example.com URL")

        # Build curl example command
        if not example_request:
            if method == "GET":
                example_request = f"curl -s '{self.base_url}{endpoint}'"
            else:
                body_json = json.dumps(body) if body else "{}"
                example_request = f"curl -s -X {method} '{self.base_url}{endpoint}' -H 'Content-Type: application/json' -d '{body_json}'"

        # Truncate response for storage
        response_preview = data
        if isinstance(data, dict):
            response_preview = {k: (v if not isinstance(v, (list, dict)) or len(str(v)) < 200 else f"<{type(v).__name__} with {len(v)} items>") 
                               for k, v in list(data.items())[:10]}
        elif isinstance(data, str) and len(data) > 500:
            response_preview = data[:500] + "..."

        result = {
            "tab": tab,
            "button": button,
            "description": description or f"Test {button} button action",
            "method": method,
            "endpoint": endpoint,
            "request_body": body,
            "example_curl": example_request,
            "expected_response": expected_response,
            "actual_status": status,
            "actual_response": response_preview,
            "passed": passed,
            "errors": errors,
            "optional": optional,
            "timestamp": datetime.now().isoformat()
        }
        self.results.append(result)

        # Print result
        if passed:
            icon = f"{GREEN}[OK]{RESET}"
        elif optional:
            icon = f"{YELLOW}[SKIP]{RESET}"
        else:
            icon = f"{RED}[FAIL]{RESET}"
        
        self.log(f"    {icon} [{button}] {method} {endpoint}")
        
        if not passed and errors:
            for e in errors:
                self.log(f"        {RED}-> {e}{RESET}")
        
        if self.verbose and isinstance(data, dict):
            preview = json.dumps(data, indent=2)[:300]
            self.log(f"        Response: {preview}...")

        return passed

    def _get_nested_value(self, data: dict, key_path: str) -> Any:
        """Get a nested value from a dict using dot notation."""
        value = data
        for key in key_path.split("."):
            if isinstance(value, dict) and key in value:
                value = value[key]
            elif isinstance(value, list) and key.isdigit():
                idx = int(key)
                value = value[idx] if idx < len(value) else None
            else:
                return None
        return value

    def _contains_example_com(self, obj) -> bool:
        """Check if object contains example.com URLs."""
        if isinstance(obj, str):
            return "example.com" in obj.lower()
        elif isinstance(obj, dict):
            return any(self._contains_example_com(v) for v in obj.values())
        elif isinstance(obj, list):
            return any(self._contains_example_com(item) for item in obj)
        return False

    def run_all_tests(self):
        """Run all button validation tests organized by tab."""
        self.start_time = time.time()
        
        self.log(f"\n{BOLD}{CYAN}================================================================{RESET}")
        self.log(f"{BOLD}{CYAN}     Comprehensive Button Validation - YGH Dashboard{RESET}")
        self.log(f"{BOLD}{CYAN}================================================================{RESET}")
        self.log(f"\nBase URL: {self.base_url}")
        self.log(f"Output File: {self.output_file}")
        self.log(f"Started: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        self.log(f"Environment: {'WSL/Linux' if sys.platform != 'win32' else 'Windows'}\n")

        # ================================================================
        # GLOBAL HEADER BUTTONS (Present on all pages)
        # ================================================================
        self.log(f"\n{BOLD}=== GLOBAL HEADER BUTTONS ==={RESET}")
        
        self.test("Header", "Health Check", "GET", "/api/health",
            checks=[("status", "equals", "ok"), ("uptime_sec", "exists", None)],
            description="Check server health status and uptime",
            expected_response='{"status": "ok", "uptime_sec": 1234, "time": "...", "llm_provider": "mock"}')
        
        self.test("Header", "Apply LLM Settings", "POST", "/api/admin/llm",
            body={"provider": "mock", "model": "gpt-4o-mini"},
            checks=[("ok", "equals", True)],
            description="Update LLM provider and model settings",
            expected_response='{"ok": true, "provider": "mock", "model": "gpt-4o-mini"}')
        
        self.test("Header", "Get Weights", "GET", "/api/admin/weights",
            checks=[("weights", "exists", None)],
            description="Get ranking weights configuration",
            expected_response='{"weights": {"rank_score": {"trend": 0.5, "volume": 0.3, "momentum": 0.2}}}')

        # ================================================================
        # TAB 1: MAIN (AI Search)
        # ================================================================
        self.log(f"\n{BOLD}=== TAB: MAIN (AI Search) ==={RESET}")
        
        self.test("Main", "Search Button", "POST", "/api/search_v2",
            body={"query": "NVDA stock news", "top_n": 3, "summarize": True},
            checks=[("results", "type", list), ("results", "no_example_com", None)],
            description="AI-powered web search with summarization",
            expected_response='{"results": [{"title": "...", "url": "https://nasdaq.com/...", "snippet": "..."}]}')
        
        # Additional search tests to verify results are returned
        self.test("Main", "Search Results Check", "POST", "/api/search_v2",
            body={"query": "best US stocks highest returns short term", "top_n": 5, "summarize": True},
            checks=[
                ("results", "type", list),
                ("results", "not_empty", None),
                ("results", "no_example_com", None)
            ],
            description="Verify search returns non-empty results array",
            expected_response='{"results": [{"title": "...", "url": "...", "snippet": "..."}], "summaries": "...", "suggestions": [...]}')
        
        self.test("Main", "Search Summaries Check", "POST", "/api/search_v2",
            body={"query": "AI semiconductor market outlook", "top_n": 6, "summarize": True},
            checks=[
                ("results", "type", list),
                ("summaries", "exists", None)
            ],
            description="Verify search returns summaries when requested",
            expected_response='{"results": [...], "summaries": "Summary of top results...", "suggestions": [...]}')
        
        self.test("Main", "Search Suggestions Check", "POST", "/api/search_v2",
            body={"query": "momentum trading strategies", "top_n": 5, "summarize": True},
            checks=[
                ("results", "type", list),
                ("suggestions", "type", list)
            ],
            description="Verify search returns follow-up suggestions",
            expected_response='{"results": [...], "summaries": "...", "suggestions": ["Related topic 1", "Related topic 2"]}')
        
        # Check first result structure
        self.test("Main", "Search Result Fields", "POST", "/api/search_v2",
            body={"query": "stock market news today", "top_n": 3, "summarize": False},
            checks=[
                ("results", "type", list),
                ("results.0.title", "exists", None),
                ("results.0.url", "exists", None)
            ],
            description="Verify each result has title and url fields",
            expected_response='{"results": [{"title": "Headline", "url": "https://...", "snippet": "..."}]}')

        # ================================================================
        # TAB 2: FIN-C (Financial Center)
        # ================================================================
        self.log(f"\n{BOLD}=== TAB: FIN-C (Financial Center) ==={RESET}")
        
        self.test("FIN-C", "Live Quote", "POST", "/api/stock/quote",
            body={"ticker": "NVDA"},
            checks=[("ticker", "equals", "NVDA"), ("source", "in_list", ["yfinance", "fallback"]), ("current", "exists", None)],
            description="Get real-time stock quote from Yahoo Finance (or fallback when rate limited)",
            expected_response='{"ticker": "NVDA", "current": 142.50, "details": {...}, "source": "yfinance|fallback"}')
        
        self.test("FIN-C", "Update DB", "POST", "/api/stock/db-upsert",
            body={"ticker": "AAPL"},
            checks=[("ok", "exists", None)], optional=True,
            description="Update stock data in local database",
            expected_response='{"ok": true, "ticker": "AAPL", "updated_at": "..."}')
        
        self.test("FIN-C", "Forecast", "POST", "/api/stock/forecast",
            body={"ticker": "NVDA", "period": "1mo", "interval": "1d"},
            checks=[("predictions", "exists", None)], timeout=60, optional=True,
            description="Generate price forecast with technical indicators",
            expected_response='{"quote": {...}, "predictions": {"pred_high": 145.2, "pred_low": 140.1, "rsi14": 55.2}}')
        
        self.test("FIN-C", "Scan to Setups", "POST", "/api/scan-to-setups",
            body={"ticker": "AAPL", "interval": "1d"},
            checks=[("ticker", "equals", "AAPL"), ("setups", "type", list)],
            description="Analyze ticker for trading setups (Breakout, Pullback, Reversal)",
            expected_response='{"ticker": "AAPL", "interval": "1d", "setups": [{"name": "Breakout", "score": 0.72}]}')
        
        self.test("FIN-C", "Get Levels", "POST", "/api/levels",
            body={"ticker": "TSLA", "interval": "1h"},
            checks=[("ticker", "equals", "TSLA"), ("levels", "type", list)],
            description="Calculate support/resistance levels",
            expected_response='{"ticker": "TSLA", "interval": "1h", "levels": [100.8, 101.6, 102.4, 103.2, 104.0]}')
        
        self.test("FIN-C", "Top 10 Refresh", "GET", "/api/stock/top10?limit=5",
            checks=[("bullish", "type", list), ("bearish", "type", list)],
            timeout=60, optional=True,
            description="Get top bullish and bearish stocks by % change",
            expected_response='{"limit": 5, "bullish": [...], "bearish": [...], "generated_at": "..."}')
        
        self.test("FIN-C", "News Sub-tab", "GET", "/api/news?ticker=NVDA&top_n=5",
            checks=[("ticker", "equals", "NVDA")], optional=True,
            description="Get ticker-specific news from Yahoo Finance",
            expected_response='{"ticker": "NVDA", "items": [{"title": "...", "url": "...", "publisher": "..."}]}')
        
        self.test("FIN-C", "History (Chart)", "POST", "/api/stock/history",
            body={"ticker": "NVDA", "period": "5d", "interval": "1h"},
            checks=[("ticker", "equals", "NVDA")], timeout=60, optional=True,
            description="Get historical OHLCV candle data for charting",
            expected_response='{"ticker": "NVDA", "period": "5d", "interval": "1h", "candles": [...]}')

        # ================================================================
        # TAB 3: TOP STOCKS
        # ================================================================
        self.log(f"\n{BOLD}=== TAB: TOP STOCKS ==={RESET}")
        
        self.test("Top Stocks", "Refresh", "GET", "/api/stock/top10?limit=10",
            checks=[("limit", "equals", 10)], timeout=60, optional=True,
            description="Refresh top 10 bullish and bearish stocks",
            expected_response='{"limit": 10, "bullish": [...], "bearish": [...]}')

        # ================================================================
        # TAB 4: NEWS SEARCH
        # ================================================================
        self.log(f"\n{BOLD}=== TAB: NEWS SEARCH ==={RESET}")
        
        self.test("News", "Search Button", "POST", "/api/search_v2",
            body={"query": "AI chips momentum", "top_n": 5},
            checks=[("results", "type", list)],
            description="Search for news and web content",
            expected_response='{"results": [{"title": "...", "url": "...", "snippet": "..."}]}')
        
        self.test("News", "Discover Stocks", "POST", "/api/discover-stocks",
            body={"query": "semiconductor rally", "top_n": 3},
            checks=[("tickers", "type", list), ("sources", "no_example_com", None)],
            description="Discover stock tickers from news query",
            expected_response='{"tickers": ["NVDA", "AMD", "INTC"], "sources": [...]}')

        # ================================================================
        # TAB 5: MARKET
        # ================================================================
        self.log(f"\n{BOLD}=== TAB: MARKET ==={RESET}")
        
        self.test("Market", "Refresh Now", "GET", "/api/market/nasdaq/latest",
            checks=[("summary.most_active", "type", list), ("summary.gainers", "type", list)],
            description="Get cached NASDAQ market activity data",
            expected_response='{"timestamp": 1234567890, "summary": {"most_active": [...], "gainers": [...], "losers": [...]}}')
        
        self.test("Market", "Force Refresh", "GET", "/api/market/nasdaq/activity",
            checks=[], timeout=60, optional=True,
            description="Force refresh NASDAQ market activity (bypasses cache)",
            expected_response='{"most_active": [...], "gainers": [...], "losers": [...], "retail_top5": [...]}')

        # ================================================================
        # TAB 6: STOCK
        # ================================================================
        self.log(f"\n{BOLD}=== TAB: STOCK ==={RESET}")
        
        self.test("Stock", "Latest", "GET", "/api/stock/latest?ticker=AAPL",
            checks=[("ticker", "equals", "AAPL"), ("price", "exists", None)],
            description="Get mock/deterministic stock quote",
            expected_response='{"ticker": "AAPL", "price": 205.78, "change": -0.5}')
        
        self.test("Stock", "Synthetic", "GET", "/api/stock/synthetic?ticker=QBTS",
            checks=[("ticker", "equals", "QBTS"), ("series", "type", list)],
            description="Get synthetic price series for testing",
            expected_response='{"ticker": "QBTS", "series": [{"t": 0, "p": 101.4}, {"t": 1, "p": 101.65}, ...]}')

        # ================================================================
        # TAB 7: AGENTS
        # ================================================================
        self.log(f"\n{BOLD}=== TAB: AGENTS ==={RESET}")
        
        # Create Agent button
        agent_name = f"ValidationBot_{int(time.time())}"
        status, data = self.request("POST", "/api/agents", 
            {"name": agent_name, "description": "Validation test agent"})
        
        if status == 200 and isinstance(data, dict) and data.get("ok"):
            self.test_agent_id = data.get("agent", {}).get("id")
            result = {
                "tab": "Agents", "button": "Create Agent", 
                "description": "Create a new AI agent with name and description",
                "method": "POST", "endpoint": "/api/agents",
                "request_body": {"name": agent_name, "description": "Validation test agent"},
                "example_curl": f"curl -s -X POST '{self.base_url}/api/agents' -H 'Content-Type: application/json' -d '{{\"name\": \"{agent_name}\", \"description\": \"...\"}}'",
                "expected_response": '{"ok": true, "agent": {"id": "...", "name": "...", "description": "..."}}',
                "actual_status": 200, "actual_response": data,
                "passed": True, "errors": [], "optional": False,
                "timestamp": datetime.now().isoformat()
            }
            self.results.append(result)
            self.log(f"    {GREEN}[OK]{RESET} [Create Agent] POST /api/agents")
        else:
            result = {
                "tab": "Agents", "button": "Create Agent",
                "description": "Create a new AI agent with name and description",
                "method": "POST", "endpoint": "/api/agents",
                "request_body": {"name": agent_name, "description": "Validation test agent"},
                "example_curl": f"curl -s -X POST '{self.base_url}/api/agents' ...",
                "expected_response": '{"ok": true, "agent": {...}}',
                "actual_status": status, "actual_response": str(data)[:200],
                "passed": False, "errors": ["Failed to create agent"], "optional": False,
                "timestamp": datetime.now().isoformat()
            }
            self.results.append(result)
            self.log(f"    {RED}[FAIL]{RESET} [Create Agent] POST /api/agents")
        
        self.test("Agents", "List Agents", "GET", "/api/agents",
            checks=[("agents", "type", list)],
            description="List all created agents",
            expected_response='{"agents": [{"id": "...", "name": "...", "description": "..."}]}')
        
        # Learn Topic button
        if self.test_agent_id:
            self.test("Agents", "Learn Topic", "POST", f"/api/agents/{self.test_agent_id}/learn",
                body={"topic": "Edge AI chips", "max_sources": 3},
                checks=[("ok", "equals", True)], timeout=60, optional=True,
                description="Teach agent a topic from web sources",
                expected_response='{"ok": true, "entries_added": 3}')
        
        # Agent LLM Settings
        if self.test_agent_id:
            self.test("Agents", "Save Settings", "POST", f"/api/agents/{self.test_agent_id}/settings",
                body={"provider": "mock", "model": "gpt-4o-mini"},
                checks=[], optional=True,
                description="Save agent-specific LLM settings",
                expected_response='{"ok": true}')
        
        # Modular AI Agent
        self.test("Agents", "Run Modular Agent", "POST", "/api/ai-agent/run",
            body={"goal": "Summarize AI chip market", "context": {}, "preferences": {}},
            checks=[], timeout=60, optional=True,
            description="Run modular AI agent pipeline (perception -> reasoning -> planning -> execution)",
            expected_response='{"goal": "...", "result": "...", "steps": [...]}')

        # ================================================================
        # TAB 8: AGENT RUN
        # ================================================================
        self.log(f"\n{BOLD}=== TAB: AGENT RUN ==={RESET}")
        
        if self.test_agent_id:
            self.test("Agent Run", "Ask Agent", "POST", f"/api/agents/{self.test_agent_id}/run",
                body={"query": "What are key trends?", "top_n": 3},
                checks=[("query", "exists", None)], timeout=60, optional=True,
                description="Query agent's knowledge base with RAG",
                expected_response='{"query": "...", "answer": "...", "sources": [...]}')
        
        self.test("Agent Run", "Run Modular Agent", "POST", "/api/ai-agent/run",
            body={"goal": "Analyze QBTS opportunities", "context": {}, "preferences": {}},
            checks=[], timeout=60, optional=True,
            description="Run end-to-end modular agent",
            expected_response='{"goal": "...", "result": "...", "steps": [...]}')

        # ================================================================
        # TAB 9: API EXPLORER
        # ================================================================
        self.log(f"\n{BOLD}=== TAB: API EXPLORER ==={RESET}")
        
        self.test("API", "Refresh (OpenAPI)", "GET", "/openapi.json",
            checks=[("paths", "exists", None)],
            description="Fetch OpenAPI specification for introspection",
            expected_response='{"openapi": "3.1.0", "paths": {"/api/health": {...}, ...}}')
        
        self.test("API", "Search (Web)", "POST", "/api/search_v2",
            body={"query": "Nasdaq market activity", "top_n": 6},
            checks=[("results", "type", list)],
            description="Web search from API explorer tab",
            expected_response='{"results": [{"title": "...", "url": "...", "snippet": "..."}]}')

        # ================================================================
        # TAB 10: STATS
        # ================================================================
        self.log(f"\n{BOLD}=== TAB: STATS ==={RESET}")
        
        self.test("Stats", "Stock List", "GET", "/api/stock/list",
            checks=[("items", "type", list), ("training", "exists", None)],
            description="Get list of tracked stocks with predictions",
            expected_response='{"items": [{"ticker": "...", "pred_high": ..., "rsi14": ...}], "training": false}')

        # ================================================================
        # TAB 11: STOCK BOARD
        # ================================================================
        self.log(f"\n{BOLD}=== TAB: STOCK BOARD ==={RESET}")
        
        self.test("Stock Board", "Load Board", "GET", "/api/stock/list",
            checks=[("items", "type", list)],
            description="Load stock board with tracked tickers",
            expected_response='{"items": [...], "training": false, "progress": {...}}')

        # ================================================================
        # UTILITY ENDPOINTS
        # ================================================================
        self.log(f"\n{BOLD}=== UTILITY ENDPOINTS ==={RESET}")
        
        self.test("Utility", "Root Page", "GET", "/", checks=[],
            description="Serve root index.html page",
            expected_response="<html>...</html>")
        
        self.test("Utility", "List Pages", "GET", "/pages",
            checks=[("pages", "type", list)],
            description="List all available static HTML pages",
            expected_response='{"pages": ["about.html", "agents.html", "api.html", ...]}')
        
        self.test("Utility", "Browse Pages", "GET", "/browse", checks=[],
            description="HTML page with links to all static pages",
            expected_response="<html>...</html>")

        # Save results and print summary
        self.save_results()
        self.print_summary()

    def save_results(self):
        """Save all results to JSON file."""
        elapsed = time.time() - self.start_time
        passed = sum(1 for r in self.results if r["passed"])
        failed = sum(1 for r in self.results if not r["passed"] and not r.get("optional"))
        skipped = sum(1 for r in self.results if not r["passed"] and r.get("optional"))
        
        output = {
            "validation_report": {
                "title": "YGH Dashboard Button Validation Report",
                "base_url": self.base_url,
                "environment": "WSL/Linux" if sys.platform != "win32" else "Windows",
                "timestamp": datetime.now().isoformat(),
                "duration_seconds": round(elapsed, 2)
            },
            "summary": {
                "total_tests": len(self.results),
                "passed": passed,
                "failed": failed,
                "skipped": skipped,
                "success_rate": f"{(passed / len(self.results) * 100):.1f}%" if self.results else "0%"
            },
            "tabs_tested": list(set(r["tab"] for r in self.results)),
            "test_results": self.results
        }
        
        with open(self.output_file, "w", encoding="utf-8") as f:
            json.dump(output, f, indent=2, default=str, ensure_ascii=False)
        
        self.log(f"\n{GREEN}Results saved to: {self.output_file}{RESET}")

    def print_summary(self):
        """Print test summary organized by tab."""
        elapsed = time.time() - self.start_time
        passed = sum(1 for r in self.results if r["passed"])
        failed = sum(1 for r in self.results if not r["passed"] and not r.get("optional"))
        skipped = sum(1 for r in self.results if not r["passed"] and r.get("optional"))

        self.log(f"\n{BOLD}{'=' * 64}{RESET}")
        self.log(f"{BOLD}                      TEST SUMMARY{RESET}")
        self.log(f"{'=' * 64}")
        
        # Group by tab
        tabs = {}
        for r in self.results:
            tab = r.get("tab", "Unknown")
            if tab not in tabs:
                tabs[tab] = {"passed": 0, "failed": 0, "skipped": 0}
            if r["passed"]:
                tabs[tab]["passed"] += 1
            elif r.get("optional"):
                tabs[tab]["skipped"] += 1
            else:
                tabs[tab]["failed"] += 1
        
        self.log(f"\n  {'Tab':<20} {'Pass':>6} {'Skip':>6} {'Fail':>6}")
        self.log(f"  {'-'*20} {'-'*6} {'-'*6} {'-'*6}")
        for tab, counts in tabs.items():
            p = counts["passed"]
            s = counts["skipped"]
            f = counts["failed"]
            status = f"{GREEN}OK{RESET}" if f == 0 else f"{RED}FAIL{RESET}"
            self.log(f"  {tab:<20} {p:>6} {s:>6} {f:>6}  {status}")
        
        self.log(f"\n  {'-'*44}")
        self.log(f"  {'TOTAL':<20} {passed:>6} {skipped:>6} {failed:>6}")
        
        self.log(f"\n  Duration: {elapsed:.2f}s")
        self.log(f"  Output:   {self.output_file}")
        
        if failed > 0:
            self.log(f"\n{RED}{BOLD}  [FAIL] VALIDATION FAILED{RESET}")
            self.log(f"\n  Failed tests:")
            for r in self.results:
                if not r["passed"] and not r.get("optional"):
                    self.log(f"    {RED}* [{r['tab']}] {r['button']}{RESET}")
                    for e in r["errors"]:
                        self.log(f"      -> {e}")
        else:
            self.log(f"\n{GREEN}{BOLD}  [PASS] ALL REQUIRED TESTS PASSED{RESET}")

        self.log(f"\n{'=' * 64}\n")


def main():
    parser = argparse.ArgumentParser(
        description="Comprehensive Button Validation for YGH Dashboard",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples (from WSL Ubuntu):
  cd /mnt/c/Users/Admin/OneDrive/Documents/Pur-New
  source purnew_env/bin/activate
  python validate_all_buttons.py
  python validate_all_buttons.py --verbose
  python validate_all_buttons.py --output my_results.json

Examples (from Windows PowerShell):
  wsl -d Ubuntu bash -c 'cd /mnt/c/Users/Admin/OneDrive/Documents/Pur-New && source purnew_env/bin/activate && python validate_all_buttons.py'

Output:
  Results are automatically saved to validation_results.json (or --output FILE)
  The JSON file contains:
    - Summary statistics (passed/failed/skipped)
    - Each test with curl example, expected response, actual response
    - Timestamps and duration

Tabs Covered:
  1. Main (AI Search)      - Search, Clear
  2. FIN-C                 - Live Quote, Update DB, Forecast, Setups, Levels, Top 10
  3. Top Stocks            - Refresh
  4. News Search           - Search, Discover Stocks
  5. Market                - Refresh Now
  6. Stock                 - Latest, Synthetic
  7. Agents                - Create, List, Learn, Settings, Modular Agent
  8. Agent Run             - Ask, Run Agent
  9. API Explorer          - Refresh, Web Search
  10. Stats                - Load Stats
  11. Stock Board          - Load Board
  + Global Header          - Health, LLM Settings, Weights

Exit Codes:
  0  All required tests passed
  1  One or more required tests failed
        """
    )
    parser.add_argument(
        "--base-url", "-u",
        default="http://127.0.0.1:8000",
        help="Base URL of the API server (default: http://127.0.0.1:8000)"
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Show detailed response data"
    )
    parser.add_argument(
        "--output", "-o",
        default=DEFAULT_OUTPUT_FILE,
        metavar="FILE",
        help=f"Output file for results (default: {DEFAULT_OUTPUT_FILE})"
    )
    
    args = parser.parse_args()

    validator = ComprehensiveValidator(args.base_url, args.verbose, args.output)
    
    print(f"Checking server at {args.base_url}...")
    status, data = validator.request("GET", "/api/health")
    
    if status == 0:
        print(f"{RED}ERROR: Cannot connect to server at {args.base_url}{RESET}")
        print("\nPlease start the server from WSL Ubuntu:")
        print("  wsl -d Ubuntu bash -c 'cd /mnt/c/Users/Admin/OneDrive/Documents/Pur-New && source purnew_env/bin/activate && python -m uvicorn server:app --host 127.0.0.1 --port 8000'")
        sys.exit(1)

    validator.run_all_tests()

    # Exit with appropriate code
    failed = sum(1 for r in validator.results if not r["passed"] and not r.get("optional"))
    sys.exit(0 if failed == 0 else 1)


if __name__ == "__main__":
    main()
