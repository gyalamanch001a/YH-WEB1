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
DEFAULT_PORT = int(os.environ.get("APP_PORT", os.environ.get("TEST_APP_PORT", "8000")))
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
    env.setdefault("STOCK_SYNTHETIC", "1")
    env.setdefault("PYTHONUNBUFFERED", "1")
    env.setdefault("SCANNER_FORCE_MOCK", "1")
    env.setdefault("DEV_NO_CACHE", "1")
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
def test_search_tab_renders_results_selenium():
    query = "AI Agent Monitoring"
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
        # Configure headless Chrome; Selenium Manager will fetch chromedriver automatically
        opts = Options()
        opts.add_argument("--headless=new")
        opts.add_argument("--disable-gpu")
        opts.add_argument("--window-size=1280,900")
        opts.add_argument("--no-sandbox")
        # Capture browser console logs for debugging
        try:
            opts.set_capability('goog:loggingPrefs', {'browser': 'ALL'})
        except Exception:
            pass
        with webdriver.Chrome(options=opts) as driver:
            driver.set_page_load_timeout(30)
            driver.get(f"{base_url}/")
            # Wait for the search form
            wait = WebDriverWait(driver, 30)
            form = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "#search-form")))
            # Fill and submit
            textarea = driver.find_element(By.CSS_SELECTOR, "#search-query")
            textarea.clear()
            textarea.send_keys(query)
            submit = driver.find_element(By.CSS_SELECTOR, "#search-form button[type=submit]")
            submit.click()
            # Wait for either answer text, a source item, follow-up chip, or an error notice
            def has_any_results(drv):
                try:
                    ans = drv.find_element(By.CSS_SELECTOR, "#search-answer").text.strip()
                    srcs = drv.find_elements(By.CSS_SELECTOR, "#search-sources li")
                    fu = drv.find_elements(By.CSS_SELECTOR, "#search-followups li")
                    notices = drv.find_elements(By.CSS_SELECTOR, "#search-out .notice")
                except Exception:
                    return False
                return bool(ans) or len(srcs) > 0 or len(fu) > 0 or len(notices) > 0
            try:
                wait.until(lambda d: has_any_results(d))
            except Exception:
                # Dump console logs and DOM snippets for diagnosis
                try:
                    logs = driver.get_log('browser')
                    print("[browser logs]")
                    for entry in logs:
                        print(entry.get('level'), entry.get('message'))
                except Exception:
                    pass
                try:
                    print('[search-answer]', driver.find_element(By.CSS_SELECTOR, "#search-answer").text)
                    print('[links-len]', len(driver.find_elements(By.CSS_SELECTOR, "#search-sources li")))
                    print('[followups-len]', len(driver.find_elements(By.CSS_SELECTOR, "#search-followups li")))
                    notices = driver.find_elements(By.CSS_SELECTOR, "#search-out .notice")
                    if notices:
                        print('[notice]', notices[0].text)
                except Exception:
                    pass
                raise
            # Basic assertions
            answer_text = driver.find_element(By.CSS_SELECTOR, "#search-answer").text
            sources = driver.find_elements(By.CSS_SELECTOR, "#search-sources li")
            followups = driver.find_elements(By.CSS_SELECTOR, "#search-followups li")
            assert (answer_text and answer_text.strip()) or sources or followups, "No results rendered in Search tab"
    finally:
        _stop_server(server_proc)
