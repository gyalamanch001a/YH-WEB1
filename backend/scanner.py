import asyncio
import os
from dataclasses import dataclass
from typing import List, Dict, Any, Optional, Tuple

import pandas as pd
import httpx
from datetime import datetime, timedelta, timezone
import io

try:
    import yfinance as yf  # type: ignore
except Exception:  # pragma: no cover
    yf = None


@dataclass
class ScanParams:
    price_min: float = 10.0
    price_max: float = 100.0
    rsi_min: float = 50.0
    rsi_max: float = 70.0
    vol_factor_min: float = 1.2  # today volume >= avg20 * factor
    breakout_lookback: int = 20
    min_avg_volume: int = 500_000
    period: str = "3mo"
    interval: str = "1d"
    top_n: int = 3
    min_range_pct: float = 0.05  # daily (High-Low)/Close >= 5%
    require_breakout: bool = True
    require_vol_surge: bool = True
    use_intraday: bool = False


def compute_rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    roll_up = gain.rolling(window=period, min_periods=period).mean()
    roll_down = loss.rolling(window=period, min_periods=period).mean()
    rs = roll_up / roll_down
    rsi = 100 - (100 / (1 + rs))
    return rsi

def compute_atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    prev_close = close.shift(1)
    tr = pd.concat([
        (high - low).abs(),
        (high - prev_close).abs(),
        (low - prev_close).abs()
    ], axis=1).max(axis=1)
    atr = tr.rolling(window=period, min_periods=period).mean()
    return atr


_YF_SEM = asyncio.Semaphore(5)

# ------------------------------------------------------------------
# Lightweight in-process caches to reduce duplicate network calls
# ------------------------------------------------------------------
_HIST_CACHE: Dict[Tuple[str, str, str, bool], Tuple[datetime, pd.DataFrame]] = {}
_NAME_CACHE: Dict[str, Tuple[datetime, Optional[str]]] = {}

def _ttl_for(period: str, interval: str) -> int:
    # Short TTL for intraday, longer for daily+; seconds
    if interval in {"1m","2m","5m","15m","30m","60m","90m","1h"}:
        return 30
    return 300

def _cache_get_hist(key: Tuple[str,str,str,bool]) -> Optional[pd.DataFrame]:
    try:
        ts, df = _HIST_CACHE.get(key, (None, None))  # type: ignore
        if ts is None or df is None:
            return None
        period, interval = key[1], key[2]
        ttl = _ttl_for(period, interval)
        if (datetime.utcnow() - ts).total_seconds() > ttl:
            return None
        return df
    except Exception:
        return None

def _cache_set_hist(key: Tuple[str,str,str,bool], df: pd.DataFrame) -> None:
    _HIST_CACHE[key] = (datetime.utcnow(), df)

def _cache_get_name(ticker: str) -> Optional[str]:
    try:
        ts, name = _NAME_CACHE.get(ticker.upper(), (None, None))  # type: ignore
        if ts is None:
            return None
        if (datetime.utcnow() - ts).total_seconds() > 86400:
            return None
        return name
    except Exception:
        return None

def _cache_set_name(ticker: str, name: Optional[str]) -> None:
    _NAME_CACHE[ticker.upper()] = (datetime.utcnow(), name)

# Shared HTTP clients to reuse connections
_ASYNC_CLIENT: Optional[httpx.AsyncClient] = None
_SYNC_CLIENT: Optional[httpx.Client] = None

def _get_async_client() -> httpx.AsyncClient:
    global _ASYNC_CLIENT
    if _ASYNC_CLIENT is None:
        _ASYNC_CLIENT = httpx.AsyncClient(timeout=10.0, headers={"User-Agent":"Mozilla/5.0 (compatible; StockScanner/1.0)"})
    return _ASYNC_CLIENT

def _get_sync_client() -> httpx.Client:
    global _SYNC_CLIENT
    if _SYNC_CLIENT is None:
        _SYNC_CLIENT = httpx.Client(timeout=8.0, headers={"User-Agent":"Mozilla/5.0 (compatible; StockScanner/1.0)"})
    return _SYNC_CLIENT

async def fetch_history(ticker: str, period: str, interval: str) -> Optional[pd.DataFrame]:
    # Cache key includes pre/post flag since it affects candles
    prepost = os.environ.get('SCANNER_INCLUDE_PREPOST', '1') == '1'
    ckey = (ticker.upper(), period, interval, prepost)
    cached = _cache_get_hist(ckey)
    if cached is not None:
        return cached
    # Optional fast path: force synthetic data for demos/tests
    if os.environ.get('SCANNER_FORCE_MOCK', '0') == '1':
        try:
            import numpy as np
            rng = pd.bdate_range(end=pd.Timestamp.today(), periods=40)
            base = 50.0 + (hash(ticker) % 100)  # deterministic per ticker
            noise = np.cumsum(np.random.randn(len(rng)) * 0.5)
            close = base + noise
            high = close * (1 + np.random.rand(len(rng)) * 0.03)
            low = close * (1 - np.random.rand(len(rng)) * 0.03)
            openp = close * (1 + (np.random.rand(len(rng)) - 0.5) * 0.01)
            vol = (np.random.randint(200_000, 3_000_000, size=len(rng)))
            mock = pd.DataFrame({
                'Open': openp,
                'High': high,
                'Low': low,
                'Close': close,
                'Volume': vol,
            }, index=rng)
            mock.attrs['mock'] = True
            return mock
        except Exception:
            return None
    df = None
    if yf is not None:
        # yfinance is synchronous; run in thread to avoid blocking loop
        def _dl() -> pd.DataFrame:
            return yf.Ticker(ticker).history(period=period, interval=interval)
        try:
            async with _YF_SEM:
                df = await asyncio.to_thread(_dl)
        except asyncio.CancelledError:
            return None
        except Exception:
            df = None

    # If yfinance failed or returned empty, try Yahoo chart API (JSON) which doesn't need crumb
    if (df is None or getattr(df, 'empty', True)):
        try:
            # Map common period/interval pairs directly
            range_param = period if period in {"1d","5d","1mo","3mo","6mo","1y","2y","5y","10y","ytd","max"} else "3mo"
            interval_param = interval if interval in {"1m","2m","5m","15m","30m","60m","90m","1h","1d","5d","1wk","1mo","3mo"} else "1d"
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?range={range_param}&interval={interval_param}&includePrePost={'true' if prepost else 'false'}"
            client = _get_async_client()
            # Retry with backoff on transient errors / throttling
            for attempt in range(3):
                resp = await client.get(url)
                if 200 <= resp.status_code < 300:
                    data = resp.json()
                    res = (data or {}).get('chart', {}).get('result', [])
                    if res:
                        r0 = res[0]
                        ts = r0.get('timestamp') or []
                        ind = (r0.get('indicators') or {}).get('quote') or []
                        if ts and ind:
                            q = ind[0]
                            import numpy as np
                            frame = pd.DataFrame({
                                'Open': q.get('open'),
                                'High': q.get('high'),
                                'Low': q.get('low'),
                                'Close': q.get('close'),
                                'Volume': q.get('volume'),
                            })
                            if not frame.empty and len(frame) == len(ts):
                                idx = pd.to_datetime(pd.Series(ts), unit='s', utc=True)
                                frame.index = idx
                                df = frame
                    break
                # 429 or 5xx backoff
                if resp.status_code in (429, 500, 502, 503, 504):
                    await asyncio.sleep(0.5 * (2 ** attempt))
                else:
                    break
        except Exception:
            pass

    # Final fallback: Yahoo v7 CSV download (daily/weekly/monthly only) using crumb + cookies
    if (df is None or getattr(df, 'empty', True)) and interval in {"1d","1wk","1mo"}:
        try:
            def _period_start(p: str) -> datetime:
                now = datetime.now(timezone.utc)
                p = (p or '').lower()
                if p == 'ytd':
                    return datetime(now.year, 1, 1, tzinfo=timezone.utc)
                mapping = {
                    '5d': 7,
                    '1mo': 30,
                    '3mo': 90,
                    '6mo': 180,
                    '1y': 365,
                    '2y': 730,
                    '5y': 1825,
                    '10y': 3650,
                }
                days = mapping.get(p, 90)
                return now - timedelta(days=days)

            start = _period_start(period)
            end = datetime.now(timezone.utc)
            p1 = int(start.timestamp())
            p2 = int(end.timestamp())

            client = _get_sync_client()
            # Prime cookies via quote page
            client.get(f"https://finance.yahoo.com/quote/{ticker}")
            # Get crumb
            rc = client.get("https://query1.finance.yahoo.com/v1/test/getcrumb")
            if 200 <= rc.status_code < 300:
                crumb = (rc.text or '').strip()
                if crumb:
                    url = (
                        f"https://query1.finance.yahoo.com/v7/finance/download/{ticker}"
                        f"?period1={p1}&period2={p2}&interval={interval}&events=history&includeAdjustedClose=true&crumb={crumb}"
                    )
                    csvr = client.get(url)
                    if 200 <= csvr.status_code < 300 and csvr.text:
                        raw = io.StringIO(csvr.text)
                        frame = pd.read_csv(raw)
                        if not frame.empty and 'Date' in frame.columns:
                            frame['Date'] = pd.to_datetime(frame['Date'], utc=True)
                            frame = frame.set_index('Date')
                            # Ensure expected columns exist
                            cols = {'Open':'Open','High':'High','Low':'Low','Close':'Close','Volume':'Volume'}
                            if all(c in frame.columns for c in cols):
                                df = frame[list(cols)]
        except Exception:
            pass
    # Fallback: synthetic data when explicitly allowed
    if (df is None or getattr(df, 'empty', True)) and os.environ.get('SCANNER_ALLOW_MOCK', '0') == '1':
        try:
            import numpy as np
            rng = pd.bdate_range(end=pd.Timestamp.today(), periods=40)
            base = 50.0 + (hash(ticker) % 100)  # deterministic per ticker
            noise = np.cumsum(np.random.randn(len(rng)) * 0.5)
            close = base + noise
            high = close * (1 + np.random.rand(len(rng)) * 0.03)
            low = close * (1 - np.random.rand(len(rng)) * 0.03)
            openp = close * (1 + (np.random.rand(len(rng)) - 0.5) * 0.01)
            vol = (np.random.randint(200_000, 3_000_000, size=len(rng)))
            mock = pd.DataFrame({
                'Open': openp,
                'High': high,
                'Low': low,
                'Close': close,
                'Volume': vol,
            }, index=rng)
            mock.attrs['mock'] = True
            return mock
        except Exception:
            return None
    if df is None or df.empty:
        return None
    # Ensure expected columns (yfinance returns 'Close', 'High', 'Low', 'Volume')
    _cache_set_hist(ckey, df)
    return df


async def scan_ticker(ticker: str, params: ScanParams) -> Optional[Dict[str, Any]]:
    try:
        df = await fetch_history(ticker, params.period, params.interval)
        if df is None or df.empty:
            return None
        data_mode = 'mock' if df.attrs.get('mock') else 'live'

        # Compute metrics
        df['RSI14'] = compute_rsi(df['Close'])
        df['AvgVol20'] = df['Volume'].rolling(20, min_periods=5).mean()
        df['HighMax20'] = df['High'].rolling(params.breakout_lookback, min_periods=5).max().shift(1)
        df['ATR14'] = compute_atr(df['High'], df['Low'], df['Close'])
        df['SMA20'] = df['Close'].rolling(20, min_periods=5).mean()
        df['SMA50'] = df['Close'].rolling(50, min_periods=10).mean()
        # Volatility: daily range percentage
        df['RangePct'] = (df['High'] - df['Low']) / df['Close']
        # Gap catalyst: today's open vs yesterday close
        prev_close = df['Close'].shift(1)
        df['GapPct'] = (df['Open'] - prev_close) / prev_close
        # MACD (12,26,9)
        ema12 = df['Close'].ewm(span=12, adjust=False, min_periods=12).mean()
        ema26 = df['Close'].ewm(span=26, adjust=False, min_periods=26).mean()
        df['MACD'] = ema12 - ema26
        df['MACDSignal'] = df['MACD'].ewm(span=9, adjust=False, min_periods=9).mean()

        last = df.iloc[-1]
        prev = df.iloc[-2] if len(df) >= 2 else None
        # Timestamp for last bar
        try:
            as_of = str(getattr(last, 'name'))
        except Exception:
            as_of = None

        last_price = float(last['Close'])
        last_rsi = float(last['RSI14']) if pd.notna(last['RSI14']) else None
        last_vol = int(last['Volume']) if pd.notna(last['Volume']) else None
        avg_vol = float(last['AvgVol20']) if pd.notna(last['AvgVol20']) else None
        breakout_level = float(last['HighMax20']) if pd.notna(last['HighMax20']) else None
        atr14 = float(last['ATR14']) if pd.notna(last['ATR14']) else None
        sma20 = float(last['SMA20']) if pd.notna(last['SMA20']) else None
        sma50 = float(last['SMA50']) if pd.notna(last['SMA50']) else None
        range_pct = float(last['RangePct']) if pd.notna(last['RangePct']) else None
        gap_pct = float(last['GapPct']) if pd.notna(last['GapPct']) else None
        macd = float(last['MACD']) if pd.notna(last['MACD']) else None
        macd_signal = float(last['MACDSignal']) if pd.notna(last['MACDSignal']) else None

        # Previous-day levels and classic floor pivots (calculated from previous day)
        prev_high = float(prev['High']) if prev is not None and pd.notna(prev['High']) else None
        prev_low = float(prev['Low']) if prev is not None and pd.notna(prev['Low']) else None
        prev_close = float(prev['Close']) if prev is not None and pd.notna(prev['Close']) else None
        pivot_p = pivot_r1 = pivot_r2 = pivot_s1 = pivot_s2 = None
        if prev_high is not None and prev_low is not None and prev_close is not None:
            pp = (prev_high + prev_low + prev_close) / 3.0
            pivot_p = float(pp)
            pivot_r1 = float(2 * pp - prev_low)
            pivot_s1 = float(2 * pp - prev_high)
            hl = (prev_high - prev_low)
            pivot_r2 = float(pp + hl)
            pivot_s2 = float(pp - hl)

        # Recent swing low (last N bars excluding current)
        try:
            swing_low_10 = float(df['Low'].rolling(10, min_periods=3).min().shift(1).iloc[-1])
        except Exception:
            swing_low_10 = None

        # Optionally override with real-time price closer to Yahoo UI
        env_intraday = os.environ.get('SCANNER_USE_INTRADAY', '1') == '1'
        use_intraday = getattr(params, 'use_intraday', False) or env_intraday
        if use_intraday:
            def _live_price() -> Optional[float]:
                try:
                    # First try Yahoo chart API 1m JSON
                    prepost = os.environ.get('SCANNER_INCLUDE_PREPOST', '1') == '1'
                    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?range=1d&interval=1m&includePrePost={'true' if prepost else 'false'}"
                    with httpx.Client(timeout=8.0, headers={"User-Agent":"Mozilla/5.0 (compatible; StockScanner/1.0)"}) as client:
                        r = client.get(url)
                        if r.status_code >= 200 and r.status_code < 300:
                            data = r.json()
                            res = (data or {}).get('chart', {}).get('result', [])
                            if res:
                                q = (res[0].get('indicators') or {}).get('quote') or []
                                if q and q[0].get('close'):
                                    closes = q[0]['close']
                                    for p in reversed(closes):
                                        if p is not None:
                                            return float(p)
                    # Next, try yfinance 1m bars if available
                    if yf is not None:
                        t = yf.Ticker(ticker)
                        q = t.history(period='1d', interval='1m', prepost=prepost)
                        if q is not None and not q.empty:
                            return float(q['Close'].iloc[-1])
                        fi = getattr(t, 'fast_info', None)
                        if fi:
                            for k in ('last_price','lastPrice','regularMarketPrice','regular_market_price'):
                                try:
                                    pv = fi.get(k) if hasattr(fi, 'get') else getattr(fi, k, None)
                                except Exception:
                                    pv = None
                                if pv is not None:
                                    try:
                                        return float(pv)
                                    except Exception:
                                        pass
                except Exception:
                    return None
                return None
            lp = await asyncio.to_thread(_live_price)
            if lp is not None and lp > 0:
                last_price = lp
                as_of = datetime.utcnow().isoformat()

        # Apply filters
        reasons = []
        ok = True

        # Price range (hard gate)
        if not (params.price_min <= last_price <= params.price_max):
            return None
        reasons.append(f"Price ${last_price:.2f} within ${params.price_min}-${params.price_max}")

        # RSI range
        if last_rsi is None or not (params.rsi_min <= last_rsi <= params.rsi_max):
            ok = False
        else:
            reasons.append(f"RSI14 {last_rsi:.1f} between {params.rsi_min}-{params.rsi_max}")

        # Liquidity
        if avg_vol is None or avg_vol < params.min_avg_volume:
            return None
        reasons.append(f"AvgVol20 {int(avg_vol):,} >= {params.min_avg_volume:,}")

        # Rising volume vs avg
        vol_ok = not (last_vol is None or avg_vol is None or last_vol < params.vol_factor_min * avg_vol)
        if vol_ok:
            reasons.append(f"Today Vol {last_vol:,} ≥ {params.vol_factor_min:.1f}× AvgVol20")
        elif params.require_vol_surge:
            ok = False

        # Breakout
        bo_ok = not (breakout_level is None or last_price <= breakout_level)
        if bo_ok:
            reasons.append(f"Breakout above {params.breakout_lookback}-day high {breakout_level:.2f}")
        elif params.require_breakout:
            ok = False

        # Volatility filter
        if range_pct is None or range_pct < params.min_range_pct:
            ok = False
        else:
            reasons.append(f"Daily range {(range_pct*100):.1f}% ≥ {(params.min_range_pct*100):.0f}%")

        # Catalyst hint: gap
        if gap_pct is not None and abs(gap_pct) >= 0.03:
            reasons.append(f"Gap {(gap_pct*100):.1f}% vs prior close (possible catalyst)")

        if not ok and params.require_breakout and params.require_vol_surge:
            return None

        # Try to fetch company name (best-effort)
        company_name: Optional[str] = _cache_get_name(ticker)
        if company_name is None and yf is not None:
            def _info() -> Optional[str]:
                try:
                    info = yf.Ticker(ticker).get_info()
                    return info.get('shortName') or info.get('longName')
                except Exception:
                    return None
            try:
                company_name = await asyncio.to_thread(_info)
                _cache_set_name(ticker, company_name)
            except Exception:
                company_name = None

        return {
            "ticker": ticker.upper(),
            "company_name": company_name,
            "last_price": last_price,
            "as_of": as_of,
            "rsi14": last_rsi,
            "volume": last_vol,
            "avg_volume_20": int(avg_vol) if avg_vol is not None else None,
            "breakout_level": breakout_level,
            "atr14": atr14,
            "sma20": sma20,
            "sma50": sma50,
            "range_pct": range_pct,
            "gap_pct": gap_pct,
            "macd": macd,
            "macd_signal": macd_signal,
            "prev_high": prev_high,
            "prev_low": prev_low,
            "prev_close": prev_close,
            "pivot_p": pivot_p,
            "pivot_r1": pivot_r1,
            "pivot_r2": pivot_r2,
            "pivot_s1": pivot_s1,
            "pivot_s2": pivot_s2,
            "swing_low_10": swing_low_10,
            "data_mode": data_mode,
            "reasons": reasons,
        }
    except asyncio.CancelledError:
        return None
    except Exception:
        return None


async def scan_universe(tickers: List[str], params: ScanParams) -> Dict[str, Any]:
    if yf is None:
        return {
            "error": "yfinance not installed",
            "hint": "Activate venv then: pip install yfinance",
        }
    tasks = [scan_ticker(t, params) for t in tickers]
    try:
        results = await asyncio.gather(*tasks, return_exceptions=True)
    except asyncio.CancelledError:
        return {"count": 0, "picks": []}
    picks = []
    for r in results:
        if isinstance(r, dict):
            # attach score for ranking visibility
            try:
                r['score'] = score_pick(r)
                r['features'] = compute_features(r)
            except Exception:
                r['score'] = 0.0
            picks.append(r)
    # Sort by learned score
    picks.sort(key=lambda x: x.get('score', 0.0), reverse=True)
    return {
        "count": len(picks[: params.top_n]),
        "picks": picks[: params.top_n],
    }

# -----------------------------------------------------------
# Feature engineering for learning-to-rank and scoring
# -----------------------------------------------------------

DEFAULT_WEIGHTS: Dict[str, float] = {
    "vol_surge": 0.25,
    "rsi_mid": 0.15,
    "range_norm": 0.20,
    "breakout": 0.20,
    "above_sma": 0.10,
    "macd_pos": 0.05,
    "gap_catalyst": 0.05,
    "atr_rel": 0.00,
}

# Mutable current weights (can be updated at runtime via admin API)
CURRENT_WEIGHTS: Dict[str, float] = DEFAULT_WEIGHTS.copy()

def compute_features(p: Dict[str, Any]) -> Dict[str, float]:
    def safe(v, d=None):
        return v if v is not None else d
    price = safe(p.get('last_price'), 0.0) or safe(p.get('price'), 0.0) or 0.0
    rsi = safe(p.get('rsi14'), 0.0) or 0.0
    vol = safe(p.get('volume'), 0.0) or 0.0
    avgv = safe(p.get('avg_volume_20'), 0.0) or 0.0
    rng = safe(p.get('range_pct'), 0.0) or 0.0
    gap = safe(p.get('gap_pct'), 0.0) or 0.0
    bo = p.get('breakout_level')
    sma20 = p.get('sma20'); sma50 = p.get('sma50')
    macd = p.get('macd'); macds = p.get('macd_signal')
    atr = safe(p.get('atr14'), 0.0) or 0.0

    # Volume surge up to 5x normalized
    surge = 0.0
    if vol and avgv:
        surge = min(vol / max(1.0, float(avgv)), 5.0) / 5.0

    # RSI preference around 60 within ~20-80
    rsi_mid = 0.0
    if rsi and rsi > 0:
        rsi_mid = max(0.0, 1.0 - abs((rsi - 60.0) / 40.0))

    # Range normalized to 6%
    range_norm = min(max(rng, 0.0) / 0.06, 1.0)

    # Breakout boolean
    breakout = 1.0 if (bo is not None and price and price > bo) else 0.0

    # Above SMAs
    above_sma = 0.0
    if price and sma20:
        above_sma = 0.5 if price > sma20 else 0.0
    if price and sma50 and price > max(sma20 or 0.0, sma50):
        above_sma = 1.0

    # MACD cross
    macd_pos = 1.0 if (macd is not None and macds is not None and macd > macds) else 0.0

    # Gap catalyst up to 5%
    gap_catalyst = min(abs(gap) / 0.05, 1.0) if gap is not None else 0.0

    # ATR relative to price (volatility budget)
    atr_rel = 0.0
    if price:
        atr_rel = min((atr / price) / 0.03, 1.0) if atr else 0.0

    return {
        "vol_surge": float(surge),
        "rsi_mid": float(rsi_mid),
        "range_norm": float(range_norm),
        "breakout": float(breakout),
        "above_sma": float(above_sma),
        "macd_pos": float(macd_pos),
        "gap_catalyst": float(gap_catalyst),
        "atr_rel": float(atr_rel),
    }

def score_pick(p: Dict[str, Any], weights: Optional[Dict[str, float]] = None) -> float:
    w = (weights or CURRENT_WEIGHTS or DEFAULT_WEIGHTS)
    feats = compute_features(p)
    score = 0.0
    for k, v in feats.items():
        score += float(w.get(k, 0.0)) * float(v)
    return float(score)

def get_weights() -> Dict[str, float]:
    return dict(CURRENT_WEIGHTS)

def update_weights(new_w: Dict[str, float]) -> Dict[str, float]:
    # Only accept known keys; ignore others
    for k in DEFAULT_WEIGHTS.keys():
        if k in new_w and new_w[k] is not None:
            try:
                CURRENT_WEIGHTS[k] = float(new_w[k])
            except Exception:
                pass
    return get_weights()
