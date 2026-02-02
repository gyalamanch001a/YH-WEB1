#!/usr/bin/env python3
"""
API Validation Script for Pur-New Server
=========================================
Runs comprehensive tests on all API endpoints and reports results.

Usage:
    python validate_api.py [--base-url URL] [--verbose]

Example:
    python validate_api.py --base-url http://127.0.0.1:8000 --verbose
"""

import argparse
import json
import sys
import time
import os
from datetime import datetime
from typing import Any
from urllib.request import urlopen, Request
from urllib.error import URLError, HTTPError

# Fix Windows console encoding
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

# ANSI colors for terminal output (disable on Windows if not supported)
USE_COLOR = os.environ.get("TERM") or sys.platform != "win32" or os.environ.get("WT_SESSION")
GREEN = "\033[92m" if USE_COLOR else ""
RED = "\033[91m" if USE_COLOR else ""
YELLOW = "\033[93m" if USE_COLOR else ""
CYAN = "\033[96m" if USE_COLOR else ""
RESET = "\033[0m" if USE_COLOR else ""
BOLD = "\033[1m" if USE_COLOR else ""

class APIValidator:
    def __init__(self, base_url: str = "http://127.0.0.1:8000", verbose: bool = False):
        self.base_url = base_url.rstrip("/")
        self.verbose = verbose
        self.results = []
        self.start_time = None

    def log(self, message: str, color: str = ""):
        """Print a log message with optional color."""
        if color:
            print(f"{color}{message}{RESET}")
        else:
            print(message)

    def request(self, method: str, endpoint: str, body: dict = None, timeout: int = 30) -> tuple[int, Any]:
        """Make an HTTP request and return (status_code, response_data)."""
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
                content = e.read().decode()
                return e.code, json.loads(content)
            except:
                return e.code, str(e)
        except URLError as e:
            return 0, f"Connection error: {e.reason}"
        except TimeoutError:
            return 0, "Request timed out"
        except Exception as e:
            return 0, str(e)

    def test(self, name: str, method: str, endpoint: str, body: dict = None,
             checks: list = None, expected_status: int = 200, timeout: int = 30,
             optional: bool = False) -> bool:
        """
        Run a single test.
        
        Args:
            name: Test name for display
            method: HTTP method (GET, POST, etc.)
            endpoint: API endpoint path
            body: Request body for POST requests
            checks: List of (key_path, check_type, expected) tuples
            expected_status: Expected HTTP status code
            timeout: Request timeout in seconds
            optional: If True, failures don't count against total
        
        Returns:
            True if test passed, False otherwise
        """
        status, data = self.request(method, endpoint, body, timeout)
        
        passed = True
        errors = []

        # Check status code
        if status != expected_status:
            passed = False
            errors.append(f"Expected status {expected_status}, got {status}")

        # Run additional checks
        if checks and isinstance(data, dict):
            for check in checks:
                key_path, check_type, expected = check
                
                # Navigate to the value
                value = data
                for key in key_path.split("."):
                    if isinstance(value, dict) and key in value:
                        value = value[key]
                    elif isinstance(value, list) and key.isdigit():
                        idx = int(key)
                        value = value[idx] if idx < len(value) else None
                    else:
                        value = None
                        break

                # Perform check
                if check_type == "exists":
                    if value is None:
                        passed = False
                        errors.append(f"Key '{key_path}' not found")
                elif check_type == "equals":
                    if value != expected:
                        passed = False
                        errors.append(f"'{key_path}' = {value}, expected {expected}")
                elif check_type == "type":
                    if not isinstance(value, expected):
                        passed = False
                        errors.append(f"'{key_path}' is {type(value).__name__}, expected {expected.__name__}")
                elif check_type == "min_length":
                    if not hasattr(value, "__len__") or len(value) < expected:
                        passed = False
                        errors.append(f"'{key_path}' length < {expected}")
                elif check_type == "not_empty":
                    if not value:
                        passed = False
                        errors.append(f"'{key_path}' is empty")
                elif check_type == "no_example_com":
                    # Recursively check for example.com URLs
                    if self._contains_example_com(value):
                        passed = False
                        errors.append(f"'{key_path}' contains example.com URL")

        # Record result
        result = {
            "name": name,
            "method": method,
            "endpoint": endpoint,
            "status": status,
            "passed": passed,
            "errors": errors,
            "optional": optional,
            "response": data if self.verbose else None
        }
        self.results.append(result)

        # Print result
        if passed:
            icon = f"{GREEN}[OK]{RESET}"
        elif optional:
            icon = f"{YELLOW}[SKIP]{RESET}"
        else:
            icon = f"{RED}[FAIL]{RESET}"
        self.log(f"  {icon} {name}")
        
        if not passed and errors:
            for error in errors:
                self.log(f"      {RED}→ {error}{RESET}")
        
        if self.verbose and isinstance(data, dict):
            preview = json.dumps(data, indent=2)[:200]
            self.log(f"      Response: {preview}...")

        return passed

    def _contains_example_com(self, obj) -> bool:
        """Recursively check if object contains example.com URLs."""
        if isinstance(obj, str):
            return "example.com" in obj.lower()
        elif isinstance(obj, dict):
            return any(self._contains_example_com(v) for v in obj.values())
        elif isinstance(obj, list):
            return any(self._contains_example_com(item) for item in obj)
        return False

    def run_all_tests(self):
        """Run all validation tests."""
        self.start_time = time.time()
        self.log(f"\n{BOLD}{CYAN}============================================================{RESET}")
        self.log(f"{BOLD}{CYAN}          API Validation Suite - Pur-New Server           {RESET}")
        self.log(f"{BOLD}{CYAN}============================================================{RESET}")
        self.log(f"\nBase URL: {self.base_url}")
        self.log(f"Started: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")

        # ═══════════════════════════════════════════════════════════════
        # 1. Health & Admin Endpoints
        # ═══════════════════════════════════════════════════════════════
        self.log(f"\n{BOLD}--- 1. Health & Admin Endpoints ---{RESET}")
        
        self.test(
            "GET /api/health - Server health check",
            "GET", "/api/health",
            checks=[
                ("status", "equals", "ok"),
                ("uptime_sec", "exists", None),
                ("llm_provider", "exists", None),
            ]
        )

        self.test(
            "GET /api/admin/weights - Get ranking weights",
            "GET", "/api/admin/weights",
            checks=[
                ("weights", "exists", None),
                ("weights.rank_score", "exists", None),
            ]
        )

        self.test(
            "POST /api/admin/llm - Update LLM settings",
            "POST", "/api/admin/llm",
            body={"provider": "mock", "model": "gpt-4o-mini"},
            checks=[
                ("ok", "equals", True),
            ]
        )

        # ===============================================================
        # 2. Search & Discovery Endpoints
        # ===============================================================
        self.log(f"\n{BOLD}--- 2. Search & Discovery Endpoints ---{RESET}")

        self.test(
            "POST /api/search_v2 - Web search (no example.com)",
            "POST", "/api/search_v2",
            body={"query": "NVDA stock news", "top_n": 3},
            checks=[
                ("results", "type", list),
                ("results", "no_example_com", None),
            ]
        )

        self.test(
            "POST /api/discover-stocks - Stock discovery",
            "POST", "/api/discover-stocks",
            body={"query": "top AI stocks"},
            checks=[
                ("tickers", "type", list),
                ("sources", "no_example_com", None),
            ]
        )

        # ===============================================================
        # 3. Stock Data Endpoints
        # ===============================================================
        self.log(f"\n{BOLD}--- 3. Stock Data Endpoints ---{RESET}")

        self.test(
            "POST /api/stock/quote - Real-time quote (yfinance)",
            "POST", "/api/stock/quote",
            body={"ticker": "NVDA"},
            checks=[
                ("ticker", "equals", "NVDA"),
                ("source", "equals", "yfinance"),
                ("details", "exists", None),
            ]
        )

        self.test(
            "GET /api/stock/top10 - Top movers (slow)",
            "GET", "/api/stock/top10?limit=3",
            checks=[
                ("limit", "equals", 3),
                ("bullish", "type", list),
                ("bearish", "type", list),
            ],
            timeout=60,
            optional=True  # This endpoint can be slow due to yfinance
        )

        self.test(
            "GET /api/stock/latest - Mock quote",
            "GET", "/api/stock/latest?ticker=AAPL",
            checks=[
                ("ticker", "equals", "AAPL"),
                ("price", "exists", None),
                ("change", "exists", None),
            ]
        )

        self.test(
            "GET /api/stock/synthetic - Synthetic series",
            "GET", "/api/stock/synthetic?ticker=QBTS",
            checks=[
                ("ticker", "equals", "QBTS"),
                ("series", "type", list),
                ("series", "min_length", 10),
            ]
        )

        self.test(
            "GET /api/stock/list - Tracked stocks",
            "GET", "/api/stock/list",
            checks=[
                ("items", "type", list),
                ("training", "exists", None),
                ("progress", "exists", None),
            ]
        )

        self.test(
            "POST /api/scan-to-setups - Trading setups",
            "POST", "/api/scan-to-setups",
            body={"ticker": "AAPL", "interval": "1d"},
            checks=[
                ("ticker", "equals", "AAPL"),
                ("interval", "equals", "1d"),
                ("setups", "type", list),
            ]
        )

        self.test(
            "POST /api/levels - Support/resistance levels",
            "POST", "/api/levels",
            body={"ticker": "TSLA", "interval": "1h"},
            checks=[
                ("ticker", "equals", "TSLA"),
                ("levels", "type", list),
                ("levels", "min_length", 3),
            ]
        )

        # ===============================================================
        # 4. Market Activity Endpoints
        # ===============================================================
        self.log(f"\n{BOLD}--- 4. Market Activity Endpoints ---{RESET}")

        # Market endpoint may return different structure, be flexible
        status, data = self.request("GET", "/api/market/nasdaq/latest")
        if status == 200 and isinstance(data, dict):
            # Check for either flat structure or nested structure
            has_most_active = "most_active" in data or ("summary" in data and "most_active" in data.get("summary", {}))
            result = {
                "name": "GET /api/market/nasdaq/latest - Market data",
                "method": "GET",
                "endpoint": "/api/market/nasdaq/latest",
                "status": status,
                "passed": has_most_active,
                "errors": [] if has_most_active else ["Missing market activity data"],
                "response": data if self.verbose else None
            }
        else:
            result = {
                "name": "GET /api/market/nasdaq/latest - Market data",
                "method": "GET",
                "endpoint": "/api/market/nasdaq/latest",
                "status": status,
                "passed": status == 200,
                "errors": [f"Status {status}"] if status != 200 else [],
                "response": data if self.verbose else None
            }
        self.results.append(result)
        icon = f"{GREEN}[OK]{RESET}" if result["passed"] else f"{RED}[FAIL]{RESET}"
        self.log(f"  {icon} {result['name']}")
        if result["errors"]:
            for e in result["errors"]:
                self.log(f"      {RED}→ {e}{RESET}")

        # ===============================================================
        # 5. Agent Endpoints
        # ===============================================================
        self.log(f"\n{BOLD}--- 5. Agent Endpoints ---{RESET}")

        self.test(
            "GET /api/agents - List agents",
            "GET", "/api/agents",
            checks=[
                ("agents", "type", list),
            ]
        )

        # Create a test agent
        agent_name = f"ValidationBot_{int(time.time())}"
        self.test(
            "POST /api/agents - Create agent",
            "POST", "/api/agents",
            body={"name": agent_name, "description": "Validation test agent"},
            checks=[
                ("ok", "equals", True),
                ("agent", "exists", None),
                ("agent.id", "exists", None),
            ]
        )

        # ===============================================================
        # 6. Utility Endpoints
        # ===============================================================
        self.log(f"\n{BOLD}--- 6. Utility Endpoints ---{RESET}")

        self.test(
            "GET /pages - List static pages",
            "GET", "/pages",
            checks=[
                ("pages", "type", list),
            ]
        )

        self.test(
            "GET / - Root endpoint",
            "GET", "/",
        )

        # ═══════════════════════════════════════════════════════════════
        # Summary
        # ═══════════════════════════════════════════════════════════════
        self.print_summary()

    def print_summary(self):
        """Print test summary."""
        elapsed = time.time() - self.start_time
        passed = sum(1 for r in self.results if r["passed"])
        failed = sum(1 for r in self.results if not r["passed"] and not r.get("optional"))
        skipped = sum(1 for r in self.results if not r["passed"] and r.get("optional"))

        self.log(f"\n{BOLD}{'=' * 60}{RESET}")
        self.log(f"{BOLD}                    TEST SUMMARY{RESET}")
        self.log(f"{'=' * 60}")
        
        self.log(f"\n  Total Tests:  {len(self.results)}")
        self.log(f"  {GREEN}Passed:{RESET}       {passed}")
        self.log(f"  {YELLOW}Skipped:{RESET}      {skipped}")
        self.log(f"  {RED}Failed:{RESET}       {failed}")
        self.log(f"  Duration:     {elapsed:.2f}s")
        
        if failed > 0:
            self.log(f"\n{RED}{BOLD}  [FAIL] VALIDATION FAILED{RESET}")
            self.log(f"\n  Failed tests:")
            for r in self.results:
                if not r["passed"]:
                    self.log(f"    {RED}* {r['name']}{RESET}")
                    for e in r["errors"]:
                        self.log(f"      -> {e}")
        else:
            self.log(f"\n{GREEN}{BOLD}  [PASS] ALL TESTS PASSED{RESET}")

        self.log(f"\n{'=' * 60}\n")

        # Return exit code
        return 0 if failed == 0 else 1

    def export_json(self, filepath: str):
        """Export results to JSON file."""
        output = {
            "timestamp": datetime.now().isoformat(),
            "base_url": self.base_url,
            "total": len(self.results),
            "passed": sum(1 for r in self.results if r["passed"]),
            "failed": sum(1 for r in self.results if not r["passed"]),
            "results": self.results
        }
        with open(filepath, "w") as f:
            json.dump(output, f, indent=2, default=str)
        self.log(f"Results exported to: {filepath}")


def main():
    parser = argparse.ArgumentParser(
        description="API Validation Script for Pur-New Server",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python validate_api.py                          Run all validation tests
  python validate_api.py --base-url http://localhost:8000   Use different server
  python validate_api.py --verbose                Show detailed response data
  python validate_api.py --export results.json    Export results to JSON file
  python validate_api.py --help                   Show this help message

Test Categories:
  1. Health & Admin     - Server health, LLM settings, weights
  2. Search & Discovery - Web search, stock discovery
  3. Stock Data         - Quotes, history, top movers, forecasts
  4. Market Activity    - NASDAQ most active, gainers, losers
  5. Agent Endpoints    - Create, list, teach, query agents
  6. Utility            - Static pages, root endpoint

Exit Codes:
  0  All tests passed
  1  One or more tests failed (or server unreachable)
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
        "--export", "-e",
        metavar="FILE",
        help="Export results to JSON file"
    )
    
    args = parser.parse_args()

    # Check server connectivity first
    validator = APIValidator(args.base_url, args.verbose)
    
    print(f"Checking server at {args.base_url}...")
    status, data = validator.request("GET", "/api/health")
    
    if status == 0:
        print(f"{RED}ERROR: Cannot connect to server at {args.base_url}{RESET}")
        print("Please ensure the server is running:")
        print("  wsl -d Ubuntu bash -c 'cd /mnt/c/Users/Admin/OneDrive/Documents/Pur-New && source purnew_env/bin/activate && python -m uvicorn server:app --host 127.0.0.1 --port 8000'")
        sys.exit(1)

    # Run tests
    validator.run_all_tests()

    # Export if requested
    if args.export:
        validator.export_json(args.export)

    # Exit with appropriate code
    passed = sum(1 for r in validator.results if r["passed"])
    sys.exit(0 if passed == len(validator.results) else 1)


if __name__ == "__main__":
    main()
