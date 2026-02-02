import os
import sys
import time
import subprocess
import shlex
from pathlib import Path
from typing import Optional, List

import requests


ROOT = Path(__file__).resolve().parents[1]
VENVPY = ROOT / ".venv" / "Scripts" / "python.exe"


def wait_health(base_url: str, timeout: float = 20.0) -> bool:
    url = f"{base_url}/api/health"
    deadline = time.time() + timeout
    last_err = None
    while time.time() < deadline:
        try:
            r = requests.get(url, timeout=1.5)
            if r.ok:
                return True
        except Exception as e:
            last_err = e
        time.sleep(0.5)
    if last_err:
        print(f"[health] last error: {last_err}")
    return False


def ensure_backend(port: int = 8000, synthetic: bool = True) -> Optional[subprocess.Popen]:
    base_url = f"http://127.0.0.1:{port}"
    if wait_health(base_url, 2.0):
        print(f"[server] already healthy at {base_url}")
        return None

    env = os.environ.copy()
    env.setdefault("PYTHONUNBUFFERED", "1")
    env.setdefault("DEV_NO_CACHE", "1")
    env.setdefault("NASDAQ_SCRAPE_DISABLE", "1")
    if synthetic:
        env.setdefault("STOCK_SYNTHETIC", "1")

    cmd = [sys.executable, "-m", "uvicorn", "backend.server:app", "--host", "127.0.0.1", "--port", str(port)]
    print("[server] starting:", " ".join(shlex.quote(c) for c in cmd))
    proc = subprocess.Popen(cmd, cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if not wait_health(base_url, 25.0):
        try:
            out = proc.stdout.read(4000).decode("utf-8", errors="ignore") if proc.stdout else ""
            print(out)
        except Exception:
            pass
        try:
            proc.terminate()
        except Exception:
            pass
        raise RuntimeError("Server failed to start or health check failed")
    print("[server] health OK")
    return proc


def run_pytest(test_paths: List[str]) -> int:
    py = str(VENVPY if VENVPY.exists() else sys.executable)
    cmd = [py, "-m", "pytest", "-q", *test_paths]
    print("[pytest]", " ".join(shlex.quote(c) for c in cmd))
    env = os.environ.copy()
    env.setdefault("NASDAQ_SCRAPE_DISABLE", "1")
    env.setdefault("STOCK_SYNTHETIC", "1")
    p = subprocess.Popen(cmd, cwd=str(ROOT), env=env)
    p.wait()
    return p.returncode or 0


def main():
    port = int(os.environ.get("APP_PORT", "8000"))
    synthetic = os.environ.get("STOCK_SYNTHETIC", "1") != "0"
    tests = os.environ.get("SMOKE", "chart").split(",")
    want = []
    if any(t.strip().lower() == "chart" for t in tests):
        want.append("tests/test_chart_smoke_selenium.py")
        # Include strategy smoke test as part of chart suite
        want.append("tests/test_chart_strategy_selenium.py")
    if any(t.strip().lower() == "news" for t in tests):
        want.append("tests/test_market_activity_selenium.py")
    if not want:
        print("[warn] no tests selected; defaulting to chart")
        want = ["tests/test_chart_smoke_selenium.py"]

    proc = None
    try:
        proc = ensure_backend(port=port, synthetic=synthetic)
        rc = run_pytest(want)
    finally:
        if proc:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                pass
    sys.exit(rc)


if __name__ == "__main__":
    main()
