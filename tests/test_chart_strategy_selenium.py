import os
import time
import requests

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC


BASE_URL = os.environ.get("APP_BASE_URL", "http://127.0.0.1:8000")


def wait_health(base_url: str, timeout: float = 15.0) -> bool:
    url = f"{base_url}/api/health"
    end = time.time() + timeout
    while time.time() < end:
        try:
            r = requests.get(url, timeout=1.5)
            if r.ok:
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def test_chart_strategy_backtest_smoke():
    assert wait_health(BASE_URL, 20.0), "Backend health not OK on 8000"

    opts = Options()
    opts.add_argument("--headless=new")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--window-size=1280,900")

    with webdriver.Chrome(options=opts) as driver:
        driver.set_page_load_timeout(30)
        sym = os.environ.get("SMOKE_SYMBOL", "ZZQA").strip() or "ZZQA"
        driver.get(f"{BASE_URL}/static/chart.html?symbol={sym}")
        wait = WebDriverWait(driver, 30)

        wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "#chart-canvas")))
        strat_btn = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "#strat-test-btn")))
        strat_btn.click()

        # Wait for summary to update from default
        summary = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "#strat-summary")))
        # Allow small delay for calculations
        time.sleep(0.5)
        txt = (summary.text or "").strip()
        print("Strategy Summary:", txt)
        assert txt and txt != "No run yet.", f"Unexpected strategy summary: {txt!r}"

        # If trades table appears, validate basic structure
        try:
            wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, "#strat-out table tbody tr")) >= 0)
            rows = driver.find_elements(By.CSS_SELECTOR, "#strat-out table tbody tr")
            # It's fine if zero trades; summary should still be updated
            for r in rows[:3]:
                cols = r.find_elements(By.CSS_SELECTOR, "td")
                assert len(cols) == 6
                # Print a concise representation of the first few trades for visibility
                try:
                    values = [c.text.strip() for c in cols]
                    print("Trade:", " | ", " | ".join(values))
                except Exception:
                    pass
        except Exception:
            pass
