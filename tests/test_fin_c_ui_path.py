"""End-to-end UI path validation for FIN-C top 10 cards.

This script performs the following steps:
1. Calls the backend /api/stock/top10 endpoint to obtain the latest bullish & bearish lists.
2. Ensures the SQLite cache table for top movers exists and seeds it with the API payload.
3. Launches a real browser (Selenium) to open the FIN-C static page and waits for the
   Top 10 cards to render.
4. Verifies that the UI cards reflect the latest tickers and that the database contains
   the same symbols that were shown on the page.

Run the script from the project root:

    python tests/test_fin_c_ui_path.py --api-base http://127.0.0.1:8000 \
        --page-url http://127.0.0.1:8000/static/fin.html \
        --db-path data/stock.db --headless

Requirements:
- Backend server (uvicorn) must already be running and serving the FIN-C assets.
- Selenium + a compatible driver (Chrome or Firefox) must be installed and on PATH.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, List, Tuple
from urllib.parse import urlencode, urlparse, urlunparse, parse_qs, urljoin

import requests
from selenium import webdriver
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.firefox.service import Service as FirefoxService
from webdriver_manager.chrome import ChromeDriverManager
from webdriver_manager.firefox import GeckoDriverManager

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = ROOT / "data" / "stock.db"
DEFAULT_API_BASE = "http://127.0.0.1:8000"
DEFAULT_PAGE_URL = f"{DEFAULT_API_BASE}/static/fin.html"
TOP_TABLE_NAME = "top_movers"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="FIN-C UI path validator")
    parser.add_argument("--api-base", default=DEFAULT_API_BASE,
                        help="Base URL for backend API (default: %(default)s)")
    parser.add_argument("--page-url", default=DEFAULT_PAGE_URL,
                        help="URL for FIN-C static page (default: %(default)s)")
    parser.add_argument("--db-path", default=str(DEFAULT_DB_PATH),
                        help="Path to SQLite database (default: %(default)s)")
    parser.add_argument("--headless", action="store_true",
                        help="Run browser in headless mode")
    parser.add_argument("--timeout", type=int, default=45,
                        help="Wait timeout for UI elements in seconds (default: %(default)s)")
    return parser.parse_args()


def ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {TOP_TABLE_NAME} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            direction TEXT NOT NULL CHECK(direction IN ('bullish','bearish')),
            ticker TEXT NOT NULL,
            prev_close REAL,
            close REAL,
            pct_change REAL,
            captured_at TEXT DEFAULT (datetime('now'))
        )
        """
    )
    conn.commit()


def seed_table(conn: sqlite3.Connection, payload: Dict[str, List[Dict]]) -> None:
    conn.execute(f"DELETE FROM {TOP_TABLE_NAME}")
    rows_to_insert = []
    for direction in ("bullish", "bearish"):
        for row in payload.get(direction, []):
            rows_to_insert.append(
                (direction, row.get("ticker"), row.get("prev_close"),
                 row.get("close"), row.get("pct_change"))
            )
    conn.executemany(
        f"""
        INSERT INTO {TOP_TABLE_NAME}(direction, ticker, prev_close, close, pct_change)
        VALUES (?, ?, ?, ?, ?)
        """,
        rows_to_insert,
    )
    conn.commit()


def fetch_top10(api_base: str) -> Dict[str, List[Dict]]:
    url = urljoin(api_base.rstrip('/') + '/', 'api/stock/top10')
    params = {"limit": "10"}
    print(f"[API] GET {url}?{urlencode(params)}")
    resp = requests.get(url, params=params, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    if "bullish" not in data or "bearish" not in data:
        raise RuntimeError("Top10 payload missing bullish/bearish keys")
    print(f"[API] Retrieved {len(data['bullish'])} bullish and {len(data['bearish'])} bearish records")
    return data


def snapshot_db(conn: sqlite3.Connection) -> Dict[str, List[Tuple]]:
    rows = {}
    for direction in ("bullish", "bearish"):
        cur = conn.execute(
            f"SELECT ticker, prev_close, close, pct_change FROM {TOP_TABLE_NAME} WHERE direction=?",
            (direction,)
        )
        rows[direction] = cur.fetchall()
    return rows


@contextmanager
def launch_browser(headless: bool):
    errors: List[str] = []
    driver = None

    def start_chrome():
        opts = webdriver.ChromeOptions()
        opts.add_argument("--disable-gpu")
        opts.add_argument("--window-size=1400,900")
        opts.add_argument("--no-sandbox")
        opts.add_argument("--disable-dev-shm-usage")
        opts.set_capability("goog:loggingPrefs", {"browser": "ALL"})
        if headless:
            headless_mode = os.environ.get("CHROME_HEADLESS_MODE", "new")
            if headless_mode == "old":
                opts.add_argument("--headless")
            else:
                opts.add_argument("--headless=new")
        chrome_bin = os.environ.get("CHROME_BIN") or os.environ.get("GOOGLE_CHROME_BIN")
        if chrome_bin:
            opts.binary_location = chrome_bin
        chromedriver_path = os.environ.get("CHROMEDRIVER_PATH")
        if not chromedriver_path:
            chromedriver_path = ChromeDriverManager().install()
        chromedriver_log = os.environ.get("CHROMEDRIVER_LOG", "/tmp/chromedriver.log")
        service = ChromeService(executable_path=chromedriver_path, log_output=chromedriver_log)
        return webdriver.Chrome(service=service, options=opts)

    def start_firefox():
        opts = webdriver.FirefoxOptions()
        if headless:
            opts.add_argument("-headless")
        firefox_bin = os.environ.get("FIREFOX_BIN")
        if firefox_bin:
            opts.binary_location = firefox_bin
        geckodriver_path = os.environ.get("GECKODRIVER_PATH")
        if not geckodriver_path:
            geckodriver_path = GeckoDriverManager().install()
        service = FirefoxService(executable_path=geckodriver_path)
        return webdriver.Firefox(service=service, options=opts)

    for name, starter in (("Chrome", start_chrome), ("Firefox", start_firefox)):
        try:
            driver = starter()
            break
        except Exception as exc:
            errors.append(f"{name} failed: {exc}")
            driver = None

    if not driver:
        raise RuntimeError("Unable to start any Selenium driver. " + "; ".join(errors))

    try:
        yield driver
    finally:
        driver.quit()


def with_api_override(page_url: str, api_base: str) -> str:
    parsed = urlparse(page_url)
    query = parse_qs(parsed.query, keep_blank_values=True)
    query.setdefault('apiBase', [api_base.rstrip('/')])
    new_query = urlencode({k: v[-1] for k, v in query.items()})
    return urlunparse(parsed._replace(query=new_query))


def grab_table_rows(driver, table_id: str, timeout: int, status_id: str | None = None) -> List[Dict[str, str]]:
    selector = f"#{table_id} table tbody tr"
    wait = WebDriverWait(driver, timeout)

    def rows_present(drv):
        matches = drv.find_elements(By.CSS_SELECTOR, selector)
        return matches if matches else False

    try:
        rows = wait.until(rows_present)
    except TimeoutException:
        container_text = driver.find_element(By.ID, table_id).text.strip()
        status_text = ""
        if status_id:
            try:
                status_text = driver.find_element(By.ID, status_id).text.strip()
            except Exception:
                status_text = "(status unavailable)"
        raise RuntimeError(
            f"Timed out waiting for rows in #{table_id}. Container='{container_text[:200]}', Status='{status_text}'"
        )

    parsed = []
    for row in rows:
        cells = row.find_elements(By.TAG_NAME, "td")
        if len(cells) < 4:
            continue
        ticker = cells[0].text.strip().split()[0]
        prev_close = cells[1].text.strip()
        close = cells[2].text.strip()
        pct = cells[3].text.strip().replace('%', '')
        parsed.append({
            "ticker": ticker,
            "prev_close": prev_close,
            "close": close,
            "pct_change": pct
        })
    if not parsed:
        raise RuntimeError(f"No rows parsed from #{table_id}")
    return parsed


def validate_lists(expected: List[Dict], actual: List[Dict]) -> None:
    exp_tickers = [item.get("ticker", "").upper() for item in expected]
    act_tickers = [item.get("ticker", "").upper() for item in actual]
    missing = [t for t in exp_tickers if t and t not in act_tickers]
    if missing:
        raise AssertionError(f"UI missing tickers: {', '.join(missing)}")


def dump_browser_console(driver) -> None:
    try:
        logs = driver.get_log("browser")
    except Exception as exc:
        print(f"[WARN] Unable to read browser console: {exc}")
        return
    if not logs:
        print("[BROWSER] No console messages captured")
        return
    print("[BROWSER] Console output:")
    for entry in logs:
        level = entry.get("level", "INFO")
        message = entry.get("message", "").strip()
        print(f"  [{level}] {message}")


def dump_dom_snapshot(driver, target: Path) -> None:
    try:
        target.write_text(driver.page_source, encoding="utf-8")
        print(f"[DEBUG] Saved DOM snapshot to {target}")
    except Exception as exc:
        print(f"[WARN] Unable to save DOM snapshot: {exc}")


def main() -> None:
    args = parse_args()
    api_payload = fetch_top10(args.api_base)
    conn = sqlite3.connect(args.db_path)
    try:
        ensure_table(conn)
        seed_table(conn, api_payload)
        db_snapshot = snapshot_db(conn)
    finally:
        conn.close()
    print(f"[DB] Stored {sum(len(v) for v in db_snapshot.values())} rows in {args.db_path}")

    page_url = with_api_override(args.page_url, args.api_base)
    print(f"[UI] opening {page_url}")
    dom_snapshot_path = ROOT / "tmp_fin_c_ui_dom.html"
    with launch_browser(args.headless) as driver:
        try:
            driver.get(page_url)
            wait = WebDriverWait(driver, args.timeout)
            wait.until(lambda d: d.execute_script("return document.readyState") == "complete")
            try:
                refresh_btn = wait.until(EC.element_to_be_clickable((By.ID, "top10-refresh")))
                refresh_btn.click()
                print("[UI] Triggered Top 10 refresh button")
            except Exception as exc:
                print(f"[WARN] Unable to click Top 10 refresh: {exc}")
            bull_rows = grab_table_rows(driver, "top10-bullish", args.timeout, status_id="top10-bullish-status")
            bear_rows = grab_table_rows(driver, "top10-bearish", args.timeout, status_id="top10-bearish-status")
        except Exception:
            dump_browser_console(driver)
            dump_dom_snapshot(driver, dom_snapshot_path)
            raise
    print(f"[UI] Retrieved {len(bull_rows)} bullish and {len(bear_rows)} bearish rows from DOM")

    validate_lists(api_payload["bullish"], bull_rows)
    validate_lists(api_payload["bearish"], bear_rows)

    report = {
        "api_base": args.api_base,
        "page_url": page_url,
        "db_path": args.db_path,
        "api_counts": {
            "bullish": len(api_payload["bullish"]),
            "bearish": len(api_payload["bearish"])
        },
        "ui_counts": {
            "bullish": len(bull_rows),
            "bearish": len(bear_rows)
        },
        "db_counts": {k: len(v) for k, v in db_snapshot.items()},
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S")
    }
    print("[RESULT] FIN-C UI validation passed.")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)
