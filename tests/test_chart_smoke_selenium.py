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


def test_chart_page_pine_sma_smoke():
    assert wait_health(BASE_URL, 20.0), "Backend health not OK on 8000"

    opts = Options()
    opts.add_argument("--headless=new")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--window-size=1280,900")

    with webdriver.Chrome(options=opts) as driver:
        driver.set_page_load_timeout(30)
        driver.get(f"{BASE_URL}/static/chart.html?symbol=ZZQA")
        wait = WebDriverWait(driver, 30)

        # Page skeleton
        wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "#chart-canvas")))
        sym_inp = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "#chart-symbol")))
        load_btn = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "#chart-load-btn")))
        ind_sel = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "#ind-select")))
        apply_btn = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "#ind-apply-btn")))
        pine_btn = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "#pine-gen-btn")))
        pine_txt = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "#pine-code")))

        # Ensure symbol set and data requested
        try:
            sym_inp.clear()
            sym_inp.send_keys("ZZQA")
            load_btn.click()
        except Exception:
            pass
        # Allow a brief moment for chart data load (synthetic is fast)
        time.sleep(1.0)

        # Select SMA and apply
        driver.execute_script("arguments[0].value='sma'; arguments[0].dispatchEvent(new Event('change', {bubbles:true}));", ind_sel)
        apply_btn.click()

        # Generate Pine and validate
        pine_btn.click()
        code = pine_txt.get_attribute("value") or pine_txt.text
        assert code and "ta.sma(" in code, f"Unexpected Pine code: {code!r}"
