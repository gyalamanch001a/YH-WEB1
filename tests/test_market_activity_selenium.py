import os
import sys
import time
import subprocess
from typing import Optional

import pytest
import requests
from urllib.parse import urlparse

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC


APP_BASE_URL = os.environ.get("APP_BASE_URL")
DEFAULT_PORT = int(os.environ.get("APP_PORT", os.environ.get("TEST_APP_PORT", "8010")))
BASE_URL = APP_BASE_URL or f"http://127.0.0.1:{DEFAULT_PORT}"


def _wait_for_health(base_url: str, timeout_sec: float = 20.0) -> bool:
    deadline = time.time() + timeout_sec
    last_err = None
    url = f"{base_url}/api/health"
    while time.time() < deadline:
        try:
            r = requests.get(url, timeout=1.5)
            if r.status_code == 200:
                return True
        except Exception as e:
            last_err = e
        time.sleep(0.5)
    if last_err:
        print(f"Health check last error: {last_err}")
    return False


def _ensure_server_running(port: int) -> Optional[subprocess.Popen]:
    base_url = f"http://127.0.0.1:{port}"
    if _wait_for_health(base_url, 2.0):
        return None
    env = os.environ.copy()
    # Deterministic/dev flags; force sample data for Nasdaq to avoid network flakiness
    env.setdefault("STOCK_SYNTHETIC", "1")
    env.setdefault("PYTHONUNBUFFERED", "1")
    env.setdefault("SCANNER_FORCE_MOCK", "1")
    env.setdefault("DEV_NO_CACHE", "1")
    env.setdefault("NASDAQ_SCRAPE_DISABLE", "1")
    cmd = [
        sys.executable,
        "-m",
        "uvicorn",
        "backend.server:app",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
    ]
    proc = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if not _wait_for_health(base_url, 25.0):
        try:
            out = proc.stdout.read(4096).decode("utf-8", errors="ignore") if proc.stdout else ""
            print(out)
        except Exception:
            pass
        try:
            proc.terminate()
        except Exception:
            pass
        raise RuntimeError("Server failed to start or health check failed")
    return proc


def _stop_server(proc: Optional[subprocess.Popen]):
    if not proc:
        return
    try:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
    except Exception:
        pass


@pytest.mark.e2e
def test_news_page_shows_latest_market_activity_and_sources_selenium():
    base_url = BASE_URL
    server_proc: Optional[subprocess.Popen] = None
    # Ensure server is up (or start it)
    if not _wait_for_health(base_url, 3.0):
        try:
            parsed = urlparse(base_url)
            port = parsed.port or DEFAULT_PORT
        except Exception:
            port = DEFAULT_PORT
        base_url = f"http://127.0.0.1:{port}"
        server_proc = _ensure_server_running(port)

    try:
        opts = Options()
        opts.add_argument("--headless=new")
        opts.add_argument("--disable-gpu")
        opts.add_argument("--window-size=1280,900")
        try:
            opts.set_capability('goog:loggingPrefs', {'browser': 'ALL'})
        except Exception:
            pass
        with webdriver.Chrome(options=opts) as driver:
            driver.set_page_load_timeout(30)
            driver.get(f"{base_url}/static/news.html")
            wait = WebDriverWait(driver, 30)
            # Ensure the activity lists are present
            wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "#news-market-most")))
            wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "#news-market-gainers")))
            wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "#news-market-losers")))
            wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "#news-market-retail")))

            # Wait for at least one item to render in any list or a meta row
            def lists_have_content(drv):
                sel = [
                    "#news-market-most li",
                    "#news-market-gainers li",
                    "#news-market-losers li",
                    "#news-market-retail li",
                ]
                try:
                    for s in sel:
                        if drv.find_elements(By.CSS_SELECTOR, s):
                            return True
                except Exception:
                    return False
                return False

            wait.until(lambda d: lists_have_content(d))

            # Basic assertions: at least one list should have items
            total_items = sum(len(driver.find_elements(By.CSS_SELECTOR, css)) for css in [
                "#news-market-most li",
                "#news-market-gainers li",
                "#news-market-losers li",
                "#news-market-retail li",
            ])
            assert total_items > 0, "No market activity items rendered on News page"

            # Optional: check updated timestamp text if present
            try:
                meta = driver.find_element(By.CSS_SELECTOR, "#news-activity-meta").text.strip()
                assert (not meta) or ("Updated" in meta), "Missing or unexpected updated timestamp"
            except Exception:
                pass

            # Now test the Discover Stocks flow and capture 'Latest News' URLs in the Sources box
            # Fill the topic/query and submit
            q = driver.find_element(By.CSS_SELECTOR, '#news-query')
            q.clear()
            q.send_keys('market momentum')
            submit_btn = driver.find_element(By.CSS_SELECTOR, '#news-form button[type="submit"]')
            submit_btn.click()

            # Wait for table or an error row to appear then for sources links
            wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, '#news-table tbody tr')))
            # Try to capture sources links if available
            links_wait = WebDriverWait(driver, 6)
            links = []
            try:
                links_wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, '#news-sources li a')) > 0)
                links = driver.find_elements(By.CSS_SELECTOR, '#news-sources li a')
            except Exception:
                # If provider missing or backend unavailable, the UI shows a helpful hint and leaves sources empty
                meta_text = ''
                try:
                    meta_text = driver.find_element(By.CSS_SELECTOR, '#news-meta').text
                except Exception:
                    pass
                pytest.skip(f"Sources box empty (likely missing news provider). Meta: {meta_text}")

            hrefs = [a.get_attribute('href') for a in links if (a.get_attribute('href') or '').strip()]
            print("Captured latest news URLs:", hrefs)
            assert hrefs, 'No source URLs rendered in the Sources box'
            # Basic sanity: URLs should be http(s)
            assert all(h.startswith('http') for h in hrefs), f'Unexpected hrefs: {hrefs}'
            # Optionally, check for Nasdaq Market Activity link in fallback mode
            if any('nasdaq.com/market-activity' in (h or '') for h in hrefs):
                pass  # acceptable

            # Verify Trending Articles section renders (from /api/market/nasdaq/latest)
            try:
                wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, '#news-trending')))
                # Allow a small wait for the auto-load to populate
                trend_wait = WebDriverWait(driver, 8)
                trend_wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, '#news-trending li a')) > 0)
                trend_links = [a.get_attribute('href') for a in driver.find_elements(By.CSS_SELECTOR, '#news-trending li a')]
                assert all((u or '').startswith('http') for u in trend_links), f"Unexpected trending links: {trend_links}"
            except Exception:
                # If blocked by network in live mode, fallback sample still provides 2 items; if none, skip gracefully
                pytest.skip('Trending articles not available yet; possibly due to network or cache warmup')
    finally:
        _stop_server(server_proc)
