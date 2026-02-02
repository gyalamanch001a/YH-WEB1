import os
import sys
import time
import subprocess
from typing import Optional

import pytest
import requests
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright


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
    # If already up, don't start a new one
    base_url = f"http://127.0.0.1:{port}"
    if _wait_for_health(base_url, 2.0):
        return None
    env = os.environ.copy()
    env.setdefault("STOCK_SYNTHETIC", "1")
    env.setdefault("PYTHONUNBUFFERED", "1")
    env.setdefault("SCANNER_FORCE_MOCK", "1")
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
        # try once more against computed base_url
        if _wait_for_health(base_url, 10.0):
            return proc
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
def test_fin_quick_scan_form_picks_and_renders():
    """
    UI flow:
    - Open FIN-C page
    - Fill tickers input and check intraday
    - Capture /api/scan-stocks request body via init script
    - Submit and wait for UI results
    """
    tickers = ["QBTS", "AAPL", "MSFT"]
    # If APP_BASE_URL is provided, don't try to start a server; just use it.
    base_url = BASE_URL
    server_proc: Optional[subprocess.Popen] = None
    # Ensure server is reachable; if not, try to start one locally on the same port
    if not _wait_for_health(base_url, 3.0):
        try:
            parsed = urlparse(base_url)
            port = parsed.port or DEFAULT_PORT
        except Exception:
            port = DEFAULT_PORT
        base_url = f"http://127.0.0.1:{port}"
        server_proc = _ensure_server_running(port)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            context = browser.new_context()
            page = context.new_page()
            page.set_default_timeout(60000)
            page.on("console", lambda m: print(f"[browser] {m.type}: {m.text}"))
            # Capture outbound payload via request interception for reliability
            captured = {}
            def _cap(route, request):
                try:
                    captured['scan'] = request.post_data_json()
                except Exception:
                    try:
                        captured['scan'] = request.post_data()
                    except Exception:
                        captured['scan'] = None
                route.continue_()
            page.route("**/api/scan-stocks", _cap)
            page.goto(f"{base_url}/static/fin.html", wait_until="domcontentloaded")
            page.wait_for_selector("#fin-scan-form", timeout=15000)
            page.fill("#fin-scan-tickers", " ".join(tickers))
            if not page.is_checked("#fin-scan-intraday"):
                page.check("#fin-scan-intraday")
            page.click("#fin-scan-form button[type=submit]")
            # Wait for test hook the frontend sets on completion
            page.wait_for_function(
                "() => window.__lastFinScan && window.__lastFinScan.picks >= 0",
                timeout=60000,
            )
            payload = captured.get('scan') if isinstance(captured, dict) else None
            # If JSON wasn't available (edge), try reading a test hook from window
            if not payload:
                try:
                    payload = page.evaluate("() => window.__lastFinScanRequest || null")
                except Exception:
                    payload = None
            assert payload, f"No captured scan payload: {payload}"
            if isinstance(payload, str):
                try:
                    import json
                    payload = json.loads(payload)
                except Exception:
                    payload = {}
            assert isinstance(payload, dict), f"Unexpected payload type: {type(payload)}"
            assert [t.upper() for t in payload.get("tickers", [])] == [t.upper() for t in tickers]
            assert payload.get("use_intraday") is True
            # Wait until either links or markdown content is present
            page.wait_for_function(
                "() => (document.querySelector('#fin-scan-links') && document.querySelector('#fin-scan-links').value.trim().length > 0) || (document.querySelector('#fin-scan-md') && document.querySelector('#fin-scan-md').innerText.trim().length > 0)",
                timeout=30000,
            )
            links_text = page.input_value("#fin-scan-links")
            md_text = page.inner_text("#fin-scan-md")
            assert (links_text and links_text.strip()) or (md_text and md_text.strip())
            assert any(t in (md_text or "") for t in tickers) or ("Yahoo Finance:" in (links_text or ""))
            browser.close()
    finally:
        _stop_server(server_proc)
        
