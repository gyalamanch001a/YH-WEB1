import os
import sys
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import threading, time, json, pickle, os, sqlite3
from typing import Dict, List, Optional, Any
from datetime import timedelta, datetime, timezone
import pandas as pd
import yfinance as yf
from dataclasses import dataclass
from sklearn.ensemble import RandomForestRegressor
import logging
import httpx
from backend.database import Database

logger = logging.getLogger(__name__)

# --- Indicator helpers (subset of GUI enrich) ---

def _sma(s: pd.Series, n: int):
    return s.rolling(n).mean()

def _ema(s: pd.Series, n: int):
    return s.ewm(span=n, adjust=False).mean()

def _rsi(close: pd.Series, n: int = 14):
    delta = close.diff()
    up = (delta.clip(lower=0)).ewm(alpha=1/n, adjust=False).mean()
    down = (-delta.clip(upper=0)).ewm(alpha=1/n, adjust=False).mean()
    rs = up / (down + 1e-9)
    return 100 - (100 / (1 + rs))

def _atr(df: pd.DataFrame, n: int = 14):
    h,l,c = df['High'], df['Low'], df['Close']
    tr = pd.concat([
        (h-l),
        (h-c.shift()).abs(),
        (l-c.shift()).abs()
    ], axis=1).max(axis=1)
    return tr.rolling(n).mean()

def enrich(df: pd.DataFrame):
    if df.empty: return df
    out = df.copy()
    out['SMA20'] = _sma(out['Close'], 20)
    out['EMA20'] = _ema(out['Close'], 20)
    out['RSI14'] = _rsi(out['Close'], 14)
    out['ATR14'] = _atr(out, 14)
    # 20-period rolling z-score of close (Close minus rolling mean divided by rolling std)
    try:
        roll_mean = out['Close'].rolling(20).mean()
        roll_std = out['Close'].rolling(20).std()
        out['Z20'] = (out['Close'] - roll_mean) / (roll_std.replace(0, pd.NA))
    except Exception:
        out['Z20'] = pd.NA
    # MACD (12,26,9)
    try:
        ema12 = _ema(out['Close'], 12)
        ema26 = _ema(out['Close'], 26)
        macd_line = ema12 - ema26
        signal = macd_line.ewm(span=9, adjust=False).mean()
        hist = macd_line - signal
        out['MACD'] = macd_line
        out['MACDSignal'] = signal
        out['MACDHist'] = hist
    except Exception:
        pass
    # Bollinger Bands (20, 2 std)
    try:
        bb_mid = _sma(out['Close'], 20)
        rolling_std = out['Close'].rolling(20).std()
        out['BBUpper'] = bb_mid + 2*rolling_std
        out['BBLower'] = bb_mid - 2*rolling_std
    except Exception:
        pass
    return out

@dataclass
class ModelBundle:
    high: RandomForestRegressor
    low: RandomForestRegressor
    features: List[str]

    def predict(self, row: pd.DataFrame):
        X = row[self.features]
        return float(self.high.predict(X)[0]), float(self.low.predict(X)[0])

class StockService:
    def __init__(self):
        self.tickers: List[str] = []
        self.data: Dict[str, pd.DataFrame] = {}
        self.models: Dict[str, ModelBundle] = {}
        # Track per-symbol data source ('live' or 'synthetic') so a one-off
        # force-live fetch isn't misreported as synthetic later if the global
        # STOCK_SYNTHETIC env var is still set.
        self._data_source: Dict[str, str] = {}
        self._lock = threading.Lock()
        self.training = False
        self.last_error: Optional[str] = None
        self.store_path = 'stock_models'
        # Optional future progress counters (used by UI progress bar feature)
        self.training_total: int = 0
        self.training_done: int = 0
        # Simple cooldown registry for failed downloads to reduce repeated rate-limit hits
        self._fail_cooldown: Dict[str, tuple[float, int]] = {}
        self._fail_default_cooldown = int(os.environ.get('YF_FAIL_COOLDOWN_SEC', '180'))
        self._ensure_store()
        self._load_index()
        self._db_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "../data/stock.db"))
        self._persisted_predictions: Dict[str, dict] = {}
        try:
            # Initialize the database
            self.database = Database(self._db_path)
            self.database.init_db()
            self._load_db_predictions()
        except Exception as e:
            logger.warning('DB init/load failed: %s', e)
        # Concurrency cap for future parallel download refactor (currently sequential loop uses it trivially)
        from threading import Semaphore
        max_conc = int(os.environ.get('STOCK_DOWNLOAD_MAX_CONC','4'))
        self._download_sem = Semaphore(max_conc if max_conc>0 else 4)
        # --- Global rate limit shielding state ---
        self._rl_global_events: list[float] = []  # timestamps of recent rate limit hits (any symbol)
        self._rl_global_cooldown_until: float | None = None
        self._rl_last_log: float = 0.0
        self._rl_threshold = int(os.environ.get('YF_GLOBAL_LIMIT_THRESHOLD','3'))  # hits within window to trigger cooldown
        self._rl_window_sec = int(os.environ.get('YF_GLOBAL_LIMIT_WINDOW_SEC','60'))
        self._rl_cooldown_sec = int(os.environ.get('YF_GLOBAL_COOLDOWN_SEC','180'))
        self._rl_soft_cooldown_sec = int(os.environ.get('YF_GLOBAL_SOFT_COOLDOWN_SEC','45'))
        self._rl_synthetic_on_storm = os.environ.get('YF_STORM_SYNTHETIC','1') == '1'
        # Intraday cache: key (symbol, interval) -> (timestamp, dataframe)
        self._intra_cache: dict[tuple[str,str], tuple[float,pd.DataFrame]] = {}
        self._intra_fail: dict[tuple[str,str], float] = {}
        self._intra_fail_cooldown = int(os.environ.get('STOCK_INTRADAY_FAIL_COOLDOWN_SEC','120'))
        # Quote cache for lightweight real-time quotes (fast_info / 1m history)
        self._quote_cache: dict[str, tuple[float, dict]] = {}
        self._quote_fail: dict[str, float] = {}
        self._quote_ttl = int(os.environ.get('STOCK_QUOTE_TTL','45'))
        self._quote_fail_cooldown = int(os.environ.get('STOCK_QUOTE_FAIL_COOLDOWN_SEC','120'))
        try:
            self._quote_max_deviation = float(os.environ.get('STOCK_QUOTE_MAX_DEVIATION','0.4'))
        except Exception:
            self._quote_max_deviation = 0.4
        self._realtime_intraday_enabled = os.environ.get('STOCK_REALTIME_INTRADAY','0') == '1'
        self._alpha_key = os.environ.get('ALPHAVANTAGE_API_KEY')
        self._alpha_last_call = 0.0
        self._alpha_cooldown = int(os.environ.get('ALPHAVANTAGE_COOLDOWN_SEC','12'))
        # DB candle read cache: (symbol, limit) -> (ts_cached, candles list)
        DB_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "../data/stock.db"))
        self._db_candle_cache: dict[tuple[str,int], tuple[float, list[dict]]] = {}
        self._db_candle_cache_ttl = int(os.environ.get('STOCK_DB_CACHE_TTL','30'))

    def intraday_data(self, sym: str, interval: str) -> Optional[pd.DataFrame]:
        """Fetch intraday data with simple TTL cache.
        Supported intervals: 1h,30m,15m,5m.
        TTL: 180 seconds for <=30m, 300 seconds for 1h.
        """
        interval = interval.lower()
        if interval not in ('1h','30m','15m','5m'):
            return None
        now = time.time()
        ttl = 300 if interval=='1h' else 180
        key = (sym.upper(), interval)
        cached = self._intra_cache.get(key)
        if cached and (now - cached[0]) < ttl:
            return cached[1]
        if os.environ.get('STOCK_SYNTHETIC') == '1':
            # derive synthetic intraday from daily synthetic scaled
            base = self._synthetic_frame(sym)
            self._intra_cache[key] = (now, base)
            return base
        # Map interval to yfinance period
        period = '5d' if interval in ('15m','5m') else '30d'
        try:
            raw = yf.download(sym, period=period, interval=interval, progress=False)
            if raw is None or raw.empty:
                return None
            if isinstance(raw.columns, pd.MultiIndex):
                try:
                    symbols = set([c[1] for c in raw.columns if isinstance(c, tuple)])
                    if len(symbols) == 1:
                        raw.columns = [c[0] if isinstance(c, tuple) else c for c in raw.columns]
                    else:
                        raw = raw.xs(sym, axis=1, level=1)
                except Exception:
                    raw.columns = [c[0] if isinstance(c, tuple) else c for c in raw.columns]
            df = raw.rename(columns=lambda c: c[0].title() if isinstance(c, tuple) else str(c).title())
            df = enrich(df)
            self._intra_cache[key] = (now, df)
            return df
        except Exception as e:
            msg = str(e)
            if 'Too Many Requests' in msg or 'rate limit' in msg.lower():
                logger.warning('Rate limited intraday %s %s: %s', sym, interval, msg)
            else:
                logger.warning('Intraday fetch failed %s %s: %s', sym, interval, msg.split('\n')[0])
            return None

    def reset_all(self, clear_models: bool = True, clear_predictions: bool = True, clear_tickers: bool = True):
        """Completely wipe in-memory and persisted model/prediction state.
        Args:
            clear_models: delete pickled model files and index.json
            clear_predictions: wipe SQLite prediction table and in-memory cache
            clear_tickers: remove tickers list
        Returns summary dict of what was cleared.
        """
        removed_models = []
        with self._lock:
            if clear_models:
                try:
                    if os.path.isdir(self.store_path):
                        for f in os.listdir(self.store_path):
                            p = os.path.join(self.store_path, f)
                            if f.endswith('.pkl') or f == 'index.json':
                                try:
                                    os.remove(p)
                                    removed_models.append(f)
                                except Exception:
                                    pass
                except Exception as e:
                    logger.warning('Model dir clean failed: %s', e)
                self.models.clear()
            if clear_tickers:
                self.tickers.clear()
            self.data.clear()
            self._data_source.clear()
            self.training_total = 0
            self.training_done = 0
            if clear_predictions:
                self._persisted_predictions.clear()
                try:
                    with self._get_conn() as conn:
                        cur = conn.cursor()
                        cur.execute('DELETE FROM stock_predictions')
                        conn.commit()
                except Exception as e:
                    logger.warning('Prediction DB wipe failed: %s', e)
            # Persist index (now possibly empty)
            try:
                self._persist_index()
            except Exception:
                pass
        return {
            'models_deleted': len(removed_models),
            'tickers_cleared': clear_tickers,
            'predictions_cleared': clear_predictions
        }

    # --- Internal helpers ---
    def _cooldown_active(self, sym: str, now: float) -> bool:
        rec = self._fail_cooldown.get(sym)
        if rec is None:
            return False
        if isinstance(rec, tuple):
            ts, duration = rec
        else:  # backward compatibility with legacy float entries
            ts, duration = rec, self._fail_default_cooldown
        return (now - ts) < duration

    def _mark_failure(self, sym: str, *, seconds: int | None = None):
        duration = seconds or self._fail_default_cooldown
        self._fail_cooldown[sym] = (time.time(), duration)

    def _synthetic_frame(self, sym: str):
        import numpy as np
        from datetime import datetime, timedelta
        dates = [datetime.utcnow() - timedelta(days=i) for i in range(180)][::-1]
        # Provide a deterministic seed per symbol to keep patterns stable between runs
        seed = (hash(sym) % 10_000)
        rng = np.random.default_rng(seed)
        # Adjust synthetic base to a wider, more realistic range (simulate varied price levels)
        # For example: map hash bucket to a nominal price anchor between 5 and 250
        anchor = 5 + (seed % 245)  # 5..249
        drift = rng.normal(0.0008, 0.0005)  # small daily drift
        series = [anchor]
        for _ in range(1, len(dates)):
            prev = series[-1]
            change = prev * drift + rng.normal(0, prev * 0.01)
            series.append(max(0.5, prev + change))
        base = np.array(series)
        noise = rng.normal(0, anchor * 0.005, len(dates))
        close = base + noise
        high = close + rng.uniform(0.002*anchor,0.028*anchor,len(dates))
        low = close - rng.uniform(0.002*anchor,0.028*anchor,len(dates))
        openp = close + rng.uniform(-0.012*anchor,0.012*anchor,len(dates))
        vol = rng.integers(60_000, 320_000, len(dates))
        df = pd.DataFrame({'Open':openp,'High':high,'Low':low,'Close':close,'Adj Close':close,'Volume':vol}, index=pd.to_datetime(dates))
        return enrich(df)

    def _get_realtime_quotes_batch(self, symbols: List[str]) -> Dict[str, dict]:
        now = time.time()
        result: Dict[str, dict] = {}
        need: List[str] = []
        for sym in symbols:
            sym_u = sym.upper()
            cached = self._quote_cache.get(sym_u)
            if cached and (now - cached[0]) < self._quote_ttl:
                result[sym_u] = cached[1]
                continue
            fail_ts = self._quote_fail.get(sym_u)
            if fail_ts and (now - fail_ts) < self._quote_fail_cooldown:
                continue
            need.append(sym_u)
        if not need:
            return result
        chunk_size = int(os.environ.get('STOCK_QUOTE_CHUNK_SIZE', '8'))
        chunk_size = max(1, min(chunk_size, 20))
        for i in range(0, len(need), chunk_size):
            chunk = need[i:i+chunk_size]
            try:
                resp = httpx.get(
                    'https://query1.finance.yahoo.com/v7/finance/quote',
                    params={'symbols': ','.join(chunk)},
                    timeout=5.0
                )
                resp.raise_for_status()
                data = resp.json()
                items = data.get('quoteResponse', {}).get('result', []) if isinstance(data, dict) else []
                for item in items:
                    sym = (item.get('symbol') or '').upper()
                    if not sym:
                        continue
                    quote = {
                        'last_price': item.get('regularMarketPrice'),
                        'previous_close': item.get('regularMarketPreviousClose') or item.get('previousClose'),
                        'open': item.get('regularMarketOpen'),
                        'day_high': item.get('regularMarketDayHigh'),
                        'day_low': item.get('regularMarketDayLow'),
                        'volume': item.get('regularMarketVolume'),
                        'currency': item.get('currency'),
                        'timestamp': item.get('regularMarketTime'),
                        'provider': 'yahoo'
                    }
                    self._quote_cache[sym] = (now, quote)
                    self._quote_fail.pop(sym, None)
                    result[sym] = quote
            except Exception:
                for sym in chunk:
                    self._quote_fail[sym] = now
        if self._alpha_key:
            missing = [sym for sym in need if sym not in result]
            for sym in missing:
                alpha_quote = self._get_alpha_quote(sym)
                if alpha_quote:
                    result[sym] = alpha_quote
        missing = [sym for sym in need if sym not in result]
        for sym in missing:
            stooq_quote = self._get_stooq_quote(sym)
            if stooq_quote:
                result[sym] = stooq_quote
        return result

    def _get_alpha_quote(self, sym: str) -> Optional[dict]:
        sym_u = sym.upper()
        now = time.time()
        if self._alpha_key is None:
            return None
        if (now - self._alpha_last_call) < self._alpha_cooldown:
            return None
        try:
            resp = httpx.get(
                'https://www.alphavantage.co/query',
                params={'function': 'GLOBAL_QUOTE', 'symbol': sym_u, 'apikey': self._alpha_key},
                timeout=6.0
            )
            resp.raise_for_status()
            data = resp.json()
            quote_data = data.get('Global Quote') or data.get('Realtime Global Securities Quote')
            if not quote_data:
                return None
            def _get(key: str):
                return quote_data.get(key) or quote_data.get(key.lower())

            quote = {
                'last_price': _get('05. price') or _get('03. latest trading day price') or _get('last_price'),
                'previous_close': _get('08. previous close') or _get('previous_close'),
                'open': _get('02. open') or _get('open'),
                'day_high': _get('03. high') or _get('high'),
                'day_low': _get('04. low') or _get('low'),
                'volume': _get('06. volume') or _get('volume'),
                'currency': _get('currency') or 'USD',
                'timestamp': _get('07. latest trading day') or _get('latest_trading_day'),
                'provider': 'alpha_vantage'
            }
            # Parse timestamp if provided as date string
            ts_val = quote.get('timestamp')
            if ts_val:
                try:
                    if isinstance(ts_val, str):
                        dt = datetime.fromisoformat(ts_val)
                        quote['timestamp'] = int(dt.timestamp())
                    else:
                        quote['timestamp'] = int(ts_val)
                except Exception:
                    quote.pop('timestamp', None)
            if quote.get('last_price') is not None:
                try:
                    quote['last_price'] = float(quote['last_price'])
                except Exception:
                    pass
                self._quote_cache[sym_u] = (now, quote)
                self._quote_fail.pop(sym_u, None)
                self._alpha_last_call = now
                return quote
        except Exception:
            pass
        return None

    def _get_stooq_quote(self, sym: str) -> Optional[dict]:
        sym_u = sym.upper()
        now = time.time()
        sym_q = sym_u.lower()
        if '.' not in sym_q:
            sym_q = f"{sym_q}.us"
        try:
            resp = httpx.get(
                'https://stooq.com/q/d/l/',
                params={'s': sym_q, 'i': 'd'},
                timeout=6.0
            )
            resp.raise_for_status()
            lines = [line.strip() for line in resp.text.splitlines() if line and not line.lower().startswith('date')]
            if not lines:
                return None
            latest = lines[-1].split(',')
            if len(latest) < 6:
                return None
            prev = lines[-2].split(',') if len(lines) > 1 else None
            date_str = latest[0]
            try:
                open_v = float(latest[1])
                high_v = float(latest[2])
                low_v = float(latest[3])
                close_v = float(latest[4])
                vol_v = latest[5]
            except Exception:
                return None
            prev_close = None
            if prev and len(prev) >= 5:
                try:
                    prev_close = float(prev[4])
                except Exception:
                    prev_close = None
            ts = None
            try:
                dt = datetime.strptime(date_str, '%Y-%m-%d')
                dt = dt.replace(tzinfo=timezone.utc)
                ts = int(dt.timestamp())
            except Exception:
                ts = None
            try:
                volume = int(float(vol_v)) if vol_v not in ('', None) else None
            except Exception:
                volume = None
            quote = {
                'last_price': close_v,
                'previous_close': prev_close,
                'open': open_v,
                'day_high': high_v,
                'day_low': low_v,
                'volume': volume,
                'currency': 'USD',
                'timestamp': ts,
                'provider': 'stooq'
            }
            self._quote_cache[sym_u] = (now, quote)
            self._quote_fail.pop(sym_u, None)
            return quote
        except Exception:
            self._quote_fail[sym_u] = now
            return None

    def _get_realtime_quote(self, sym: str) -> Optional[dict]:
        sym_u = sym.upper()
        now = time.time()
        cached = self._quote_cache.get(sym_u)
        if cached and (now - cached[0]) < self._quote_ttl:
            return cached[1]
        fail_ts = self._quote_fail.get(sym_u)
        if fail_ts and (now - fail_ts) < self._quote_fail_cooldown:
            return None
        try:
            ticker = yf.Ticker(sym_u)
            quote: dict[str, Any] = {}
            fast = getattr(ticker, 'fast_info', None)
            if fast:
                try:
                    quote = {
                        'last_price': fast.get('last_price') or fast.get('lastPrice'),
                        'previous_close': fast.get('previous_close') or fast.get('previousClose'),
                        'open': fast.get('open'),
                        'day_high': fast.get('day_high') or fast.get('dayHigh'),
                        'day_low': fast.get('day_low') or fast.get('dayLow'),
                        'volume': fast.get('last_volume') or fast.get('volume'),
                        'currency': fast.get('currency'),
                        'timestamp': fast.get('last_price_time') or fast.get('last_price_timestamp'),
                        'provider': 'yahoo'
                    }
                except Exception:
                    quote = {}
            if not quote.get('last_price'):
                try:
                    hist = ticker.history(period='1d', interval='1m')
                except Exception:
                    hist = None
                if hist is not None and not hist.empty:
                    last_row = hist.iloc[-1]
                    try:
                        quote['last_price'] = float(last_row['Close'])
                    except Exception:
                        pass
                    try:
                        quote['timestamp'] = int(hist.index[-1].timestamp())
                    except Exception:
                        pass
                    try:
                        quote.setdefault('open', float(hist['Open'].iloc[0]))
                    except Exception:
                        pass
                    try:
                        quote.setdefault('previous_close', float(hist['Close'].iloc[0]))
                    except Exception:
                        pass
            if quote.get('last_price') is not None:
                quote.setdefault('provider', 'yahoo')
                self._quote_cache[sym_u] = (now, quote)
                self._quote_fail.pop(sym_u, None)
                return quote
        except Exception as e:
            msg = str(e)
            # Treat rate-limit and transient errors similarly with cooldown
            if 'Too Many Requests' in msg or 'rate limit' in msg.lower():
                self._quote_fail[sym_u] = now
            else:
                self._quote_fail[sym_u] = now
        if self._alpha_key:
            alpha_quote = self._get_alpha_quote(sym_u)
            if alpha_quote:
                self._quote_cache[sym_u] = (now, alpha_quote)
                return alpha_quote
        stooq_quote = self._get_stooq_quote(sym_u)
        if stooq_quote:
            return stooq_quote
        return None

    def _download_symbol(self, sym: str) -> Optional[pd.DataFrame]:
        """Download symbol price data or provide synthetic fallback.
        Honors env var STOCK_SYNTHETIC=1 to force synthetic.
        Applies cooldown after rate-limit failures.
        """
        if os.environ.get('STOCK_SYNTHETIC') == '1':
            return self._synthetic_frame(sym)
        now = time.time()
        # Global cooldown active? provide synthetic (optional) or skip
        if self._rl_global_cooldown_until and now < self._rl_global_cooldown_until:
            if self._rl_synthetic_on_storm:
                if (now - self._rl_last_log) > 15:
                    logger.warning('Global rate-limit cooldown active (%.0fs remaining); using synthetic for %s', self._rl_global_cooldown_until - now, sym)
                    self._rl_last_log = now
                return self._synthetic_frame(sym)
            else:
                if (now - self._rl_last_log) > 15:
                    logger.warning('Global rate-limit cooldown active (%.0fs remaining); skipping %s', self._rl_global_cooldown_until - now, sym)
                    self._rl_last_log = now
                return None
        if self._cooldown_active(sym, now):
            logger.info('Skipping %s due to cooldown after prior failure', sym)
            return None
        # Track consecutive rate limit errors to widen cooldown and temporary synthetic fallback
        rl_key = f"_rl_{sym}"
        if not hasattr(self, '_rate_limit_counts'):
            self._rate_limit_counts = {}
        try:
            raw = yf.download(sym, period='6mo', interval='1d', progress=False)
            if raw is None or raw.empty:
                # fallback attempt
                try:
                    raw = yf.Ticker(sym).history(period='6mo', interval='1d')
                except Exception:
                    pass
            if raw is None or raw.empty:
                self._mark_failure(sym)
                logger.warning('No data downloaded for %s (empty)', sym)
                return None
            # Flatten potential multi-index
            if isinstance(raw.columns, pd.MultiIndex):
                try:
                    symbols = set([c[1] for c in raw.columns if isinstance(c, tuple)])
                    if len(symbols) == 1:
                        raw.columns = [c[0] if isinstance(c, tuple) else c for c in raw.columns]
                    else:
                        raw = raw.xs(sym, axis=1, level=1)
                except Exception:
                    raw.columns = [c[0] if isinstance(c, tuple) else c for c in raw.columns]
            df = raw.rename(columns=lambda c: c[0].title() if isinstance(c, tuple) else str(c).title())
            return enrich(df)
        except Exception as e:
            msg = str(e)
            if 'Too Many Requests' in msg or 'rate limit' in msg.lower():
                # Escalating per-symbol cooldown (max 15 minutes)
                now2 = time.time()
                rl_key = f"_rl_{sym}"
                self._rate_limit_counts[rl_key] = self._rate_limit_counts.get(rl_key, 0)
                self._rate_limit_counts[rl_key] += 1
                count = self._rate_limit_counts[rl_key]
                cooldown_secs = min(900, self._fail_default_cooldown + (count - 1) * 120)
                self._mark_failure(sym, seconds=cooldown_secs)
                # Increment rate limit counter
                self._rl_global_events.append(now2)
                # prune old
                self._rl_global_events = [t for t in self._rl_global_events if (now2 - t) <= self._rl_window_sec]
                if len(self._rl_global_events) >= self._rl_threshold and (not self._rl_global_cooldown_until or now2 >= self._rl_global_cooldown_until):
                    self._rl_global_cooldown_until = now2 + self._rl_cooldown_sec
                    logger.warning('Rate-limit storm detected (%d hits in %ds) -> entering global cooldown for %ds (synthetic=%s)',
                                   len(self._rl_global_events), self._rl_window_sec, self._rl_cooldown_sec, self._rl_synthetic_on_storm)
                else:
                    soft_until = now2 + self._rl_soft_cooldown_sec * max(1, min(count, 3))
                    if not self._rl_global_cooldown_until or soft_until > self._rl_global_cooldown_until:
                        self._rl_global_cooldown_until = soft_until
                        if (now2 - self._rl_last_log) > 10:
                            logger.warning('Rate limit detected for %s; soft cooldown %.0fs engaged', sym, self._rl_global_cooldown_until - now2)
                            self._rl_last_log = now2
                # Escalating cooldown: after 3 consecutive rate limits, fabricate synthetic frame once
                if count >= 3:
                    logger.warning('Rate limit persistent for %s (count=%d); providing synthetic fallback', sym, count)
                    return self._synthetic_frame(sym)
                logger.warning('Rate limited downloading %s: %s', sym, msg)
            else:
                logger.warning('Download error %s: %s', sym, msg.split('\n')[0])
            return None

    def _ensure_store(self):
        import os
        if not os.path.isdir(self.store_path):
            os.makedirs(self.store_path, exist_ok=True)

    def _index_file(self):
        import os
        return f"{self.store_path}/index.json"

    def _load_index(self):
        try:
            path = self._index_file()
            import os
            if not os.path.exists(path):
                return
            meta = json.loads(open(path,'r',encoding='utf-8').read())
            # restore tickers
            self.tickers = meta.get('tickers', [])
            for sym in list(self.tickers):
                mfile = f"{self.store_path}/{sym}.pkl"
                if not os.path.exists(mfile):
                    continue
                try:
                    with open(mfile,'rb') as fh:
                        obj = pickle.load(fh)
                    if isinstance(obj, ModelBundle):
                        self.models[sym] = obj
                except Exception:
                    continue
        except Exception as e:
            logger.warning('Failed loading stock model index: %s', e)

    def _persist_index(self):
        try:
            meta = { 'tickers': self.tickers }
            with open(self._index_file(),'w',encoding='utf-8') as fh:
                json.dump(meta, fh, indent=2)
        except Exception as e:
            logger.warning('Persist index failed: %s', e)

    # ---------- SQLite persistence layer ----------
    def _init_db(self):
        with self.database.get_conn() as conn:
            cur = conn.cursor()
            cur.execute("""
            CREATE TABLE IF NOT EXISTS stock_predictions (
                ticker TEXT PRIMARY KEY,
                last_close REAL,
                prev_close REAL,
                pred_high REAL,
                pred_low REAL,
                entry REAL,
                exit REAL,
                stop_loss REAL,
                rsi14 REAL,
                atr14 REAL,
                err_high REAL,
                err_low REAL,
                mae_high REAL,
                mae_low REAL,
                err_count INTEGER,
                pred_for_ts INTEGER,
                updated_at TEXT
            )""")
            # New table for persisted OHLCV candles per symbol
            cur.execute("""
            CREATE TABLE IF NOT EXISTS stock_candles (
                ticker TEXT NOT NULL,
                ts INTEGER NOT NULL,
                open REAL,
                high REAL,
                low REAL,
                close REAL,
                volume REAL,
                PRIMARY KEY (ticker, ts)
            )""")
            # Attempt to add new columns if upgrading from prior schema
            try:
                cur.execute("PRAGMA table_info(stock_predictions)")
                cols = [r[1] for r in cur.fetchall()]
                if 'rsi14' not in cols:
                    cur.execute('ALTER TABLE stock_predictions ADD COLUMN rsi14 REAL')
                if 'atr14' not in cols:
                    cur.execute('ALTER TABLE stock_predictions ADD COLUMN atr14 REAL')
                if 'err_high' not in cols:
                    cur.execute('ALTER TABLE stock_predictions ADD COLUMN err_high REAL')
                if 'err_low' not in cols:
                    cur.execute('ALTER TABLE stock_predictions ADD COLUMN err_low REAL')
                if 'mae_high' not in cols:
                    cur.execute('ALTER TABLE stock_predictions ADD COLUMN mae_high REAL')
                if 'mae_low' not in cols:
                    cur.execute('ALTER TABLE stock_predictions ADD COLUMN mae_low REAL')
                if 'err_count' not in cols:
                    cur.execute('ALTER TABLE stock_predictions ADD COLUMN err_count INTEGER')
                if 'pred_for_ts' not in cols:
                    cur.execute('ALTER TABLE stock_predictions ADD COLUMN pred_for_ts INTEGER')
            except Exception:
                pass
            # Table for persisted narratives cache (auto-upgrades older schemas)
            try:
                cur.execute("""
                CREATE TABLE IF NOT EXISTS stock_narratives (
                    stock_symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    narrative TEXT,
                    stats_json TEXT,
                    updated_at TEXT,
                    PRIMARY KEY (stock_symbol, timeframe)
                )""")
                cur.execute("PRAGMA table_info(stock_narratives)")
                cols = {r[1] for r in cur.fetchall()}

                def ensure_column(name: str, ddl: str):
                    if name not in cols:
                        cur.execute(ddl)
                        cols.add(name)

                ensure_column('stock_symbol', "ALTER TABLE stock_narratives ADD COLUMN stock_symbol TEXT")
                ensure_column('timeframe', "ALTER TABLE stock_narratives ADD COLUMN timeframe TEXT")
                ensure_column('narrative', "ALTER TABLE stock_narratives ADD COLUMN narrative TEXT")
                ensure_column('stats_json', "ALTER TABLE stock_narratives ADD COLUMN stats_json TEXT")
                ensure_column('updated_at', "ALTER TABLE stock_narratives ADD COLUMN updated_at TEXT")

                if 'stock_symbol' in cols and 'ticker' in cols:
                    cur.execute("""
                        UPDATE stock_narratives
                        SET stock_symbol = COALESCE(stock_symbol, ticker)
                        WHERE ticker IS NOT NULL AND (stock_symbol IS NULL OR stock_symbol='')
                    """)
                if 'timeframe' in cols:
                    cur.execute("UPDATE stock_narratives SET timeframe = COALESCE(NULLIF(timeframe,''), '1d')")
                if 'stats_json' in cols:
                    cur.execute("UPDATE stock_narratives SET stats_json = COALESCE(stats_json, '{}')")
                if 'updated_at' in cols:
                    cur.execute("UPDATE stock_narratives SET updated_at = COALESCE(updated_at, datetime('now'))")
                cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_stock_narratives_symbol_tf ON stock_narratives(stock_symbol, timeframe)")
            except Exception as e:
                logger.warning('Failed to ensure stock_narratives schema: %s', e)
            conn.commit()

    def _db_upsert_prediction(self, row: dict):
        try:
            with self.database.get_conn() as conn:
                cur = conn.cursor()
                cur.execute("""
                    INSERT INTO stock_predictions (ticker,last_close,prev_close,pred_high,pred_low,entry,exit,stop_loss,rsi14,atr14,err_high,err_low,mae_high,mae_low,err_count,pred_for_ts,updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'))
                    ON CONFLICT(ticker) DO UPDATE SET
                        last_close=excluded.last_close,
                        prev_close=excluded.prev_close,
                        pred_high=excluded.pred_high,
                        pred_low=excluded.pred_low,
                        entry=excluded.entry,
                        exit=excluded.exit,
                        stop_loss=excluded.stop_loss,
                        rsi14=excluded.rsi14,
                        atr14=excluded.atr14,
                        err_high=excluded.err_high,
                        err_low=excluded.err_low,
                        mae_high=excluded.mae_high,
                        mae_low=excluded.mae_low,
                        err_count=excluded.err_count,
                        pred_for_ts=excluded.pred_for_ts,
                        updated_at=datetime('now')
                """, (
                    row.get('ticker'), row.get('last_close'), row.get('prev_close'), row.get('pred_high'),
                    row.get('pred_low'), row.get('entry'), row.get('exit'), row.get('stop_loss'),
                    row.get('rsi14'), row.get('atr14'), row.get('err_high'), row.get('err_low'),
                    row.get('mae_high'), row.get('mae_low'), row.get('err_count'), row.get('pred_for_ts')
                ))
                conn.commit()
        except Exception as e:
            logger.warning('DB upsert failed for %s: %s', row.get('ticker'), e)

    def _db_delete_prediction(self, ticker: str):
        try:
            with self.database.get_conn() as conn:
                cur = conn.cursor()
                cur.execute("DELETE FROM stock_predictions WHERE ticker=?", (ticker,))
                # Also delete any candles for this ticker
                try:
                    cur.execute("DELETE FROM stock_candles WHERE ticker = ?", (ticker,))
                except Exception:
                    pass
                conn.commit()
        except Exception as e:
            logger.warning('DB delete failed for %s: %s', ticker, e)

    def _load_db_predictions(self):
        try:
            with self.database.get_conn() as conn:
                cur = conn.cursor()
                cur.execute("SELECT ticker,last_close,prev_close,pred_high,pred_low,entry,exit,stop_loss,rsi14,atr14,err_high,err_low,mae_high,mae_low,err_count,pred_for_ts,updated_at FROM stock_predictions")
                rows = cur.fetchall()
                for r in rows:
                    self._persisted_predictions[r[0]] = {
                        'ticker': r[0], 'last_close': r[1], 'prev_close': r[2], 'pred_high': r[3],
                        'pred_low': r[4], 'entry': r[5], 'exit': r[6], 'stop_loss': r[7], 'rsi14': r[8], 'atr14': r[9],
                        'err_high': r[10], 'err_low': r[11], 'mae_high': r[12], 'mae_low': r[13], 'err_count': r[14], 'pred_for_ts': r[15],
                        'updated_at': r[16]
                    }
        except Exception as e:
            logger.warning('Load predictions from DB failed: %s', e)
        # Load persisted narratives into a temporary cache; server will merge to global to avoid circular import
        self._loaded_narratives: list[tuple[str,str,str,str]] = []
        try:
            with self.database.get_conn() as conn:
                cur = conn.cursor()
                cur.execute("SELECT stock_symbol,timeframe,narrative,stats_json,updated_at FROM stock_narratives")
                self._loaded_narratives = cur.fetchall()
        except Exception as e:
            logger.warning('Load narratives from DB failed: %s', e)

    def upsert_narrative(self, symbol: str, timeframe: str, narrative: str, stats: dict):
        try:
            with self.database.get_conn() as conn:
                cur = conn.cursor()
                payload = json.dumps(stats or {}, ensure_ascii=False)
                cur.execute("""
                    INSERT INTO stock_narratives (stock_symbol,timeframe,narrative,stats_json,updated_at)
                    VALUES (?,?,?,?,datetime('now'))
                    ON CONFLICT(stock_symbol,timeframe) DO UPDATE SET
                        narrative=excluded.narrative,
                        stats_json=excluded.stats_json,
                        updated_at=datetime('now')
                """, (symbol.upper(), timeframe.lower(), narrative, payload))
                conn.commit()
        except Exception as e:
            logger.warning('Persist narrative failed %s %s: %s', symbol, timeframe, e)

    def reload_db(self):
        self._persisted_predictions.clear()
        self._load_db_predictions()
        return len(self._persisted_predictions)

    def add_ticker(self, sym: str):
        sym = sym.upper().strip()
        if not sym: return False
        with self._lock:
            if sym in self.tickers: return False
            self.tickers.append(sym)
            self._persist_index()
        return True

    def db_candles(self, sym: str, limit: int = 600):
        """Return candles from persisted stock_candles table as list of dicts.
        Falls back to empty list if none.
        """
        sym_u = sym.upper()
        now = time.time()
        key_exact = (sym_u, limit)
        # Exact cache hit
        cached = self._db_candle_cache.get(key_exact)
        if cached and (now - cached[0]) < self._db_candle_cache_ttl:
            return cached[1]
        # Reuse larger cached set if available
        larger = [((s,l), val) for (s,l), val in self._db_candle_cache.items() if s==sym_u and l>limit]
        for (k_sym, k_limit), (ts_cached, candles) in larger:
            if (now - ts_cached) < self._db_candle_cache_ttl:
                sliced = candles[-limit:]
                self._db_candle_cache[key_exact] = (now, sliced)
                return sliced
        out: list[dict] = []
        try:
            with self.database.get_conn() as conn:
                cur = conn.cursor()
                cur.execute("SELECT ts,open,high,low,close,volume FROM stock_candles WHERE ticker=? ORDER BY ts DESC LIMIT ?", (sym_u, limit))
                rows = cur.fetchall()
                for ts_v, o, h, l, c, v in rows:
                    out.append({'time': int(ts_v), 'open': o, 'high': h, 'low': l, 'close': c, 'volume': v})
            out.reverse()
        except Exception as e:
            logger.warning('db_candles failed %s: %s', sym_u, e)
        self._db_candle_cache[key_exact] = (now, out)
        return out

    def invalidate_db_candle_cache(self, sym: str):
        sym_u = sym.upper()
        to_del = [k for k in self._db_candle_cache.keys() if k[0]==sym_u]
        for k in to_del:
            self._db_candle_cache.pop(k, None)

    def candle_range(self, sym: str):
        """Return (count, min_ts, max_ts) for existing DB candles of symbol.
        Returns (0,None,None) if none.
        """
        try:
            with self.database.get_conn() as conn:
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*), MIN(ts), MAX(ts) FROM stock_candles WHERE ticker=?", (sym.upper(),))
                row = cur.fetchone()
                if not row or row[0]==0:
                    return 0, None, None
                return int(row[0]), int(row[1]), int(row[2])
        except Exception as e:
            logger.warning('candle_range failed %s: %s', sym, e)
            return 0, None, None

    def remove_ticker(self, sym: str):
        sym = sym.upper().strip()
        with self._lock:
            if sym in self.tickers:
                self.tickers.remove(sym)
                self.data.pop(sym, None)
                self.models.pop(sym, None)
                self._data_source.pop(sym, None)
                # Delete model pickle file if present
                try:
                    mfile = f"{self.store_path}/{sym}.pkl"
                    if os.path.exists(mfile):
                        os.remove(mfile)
                except Exception:
                    pass
                # Remove persisted prediction snapshot
                if sym in self._persisted_predictions:
                    self._persisted_predictions.pop(sym, None)
                # Delete from DB outside of lock safe region
                try:
                    self._db_delete_prediction(sym)
                except Exception:
                    pass
                self._persist_index()
                return True
        return False

    def list_state(self):
        real_time_enabled = os.environ.get('STOCK_REALTIME_DISABLE', '0') != '1'
        intraday_interval = os.environ.get('STOCK_REALTIME_INTERVAL', '5m').lower()
        if intraday_interval not in ('1m','2m','3m','5m','15m','30m','60m','1h'):
            intraday_interval = '5m'
        with self._lock:
            rows = []
            global_rl = None
            if self._rl_global_cooldown_until:
                remain = self._rl_global_cooldown_until - time.time()
                if remain > 0:
                    global_rl = {
                        'cooldown_remaining_sec': round(remain,1),
                        'synthetic_during_cooldown': self._rl_synthetic_on_storm,
                        'recent_hits': len([t for t in self._rl_global_events if (time.time()-t)<=self._rl_window_sec])
                    }
            # Snapshot references outside mutation block to limit lock duration per symbol
            tickers = list(self.tickers)
            data_snap = {sym: self.data.get(sym) for sym in tickers}
            model_snap = {sym: self.models.get(sym) for sym in tickers}
            source_snap = {sym: self._data_source.get(sym, 'synthetic' if os.environ.get('STOCK_SYNTHETIC') == '1' else 'live') for sym in tickers}
            saved_predictions = {sym: self._persisted_predictions.get(sym) for sym in tickers}
        # Iterate outside lock so any slow network fetches (intraday updates) do not block writers
        quote_map: Dict[str, dict] = {}
        if real_time_enabled:
            try:
                quote_map = self._get_realtime_quotes_batch(tickers)
            except Exception:
                quote_map = {}
        for t in tickers:
            source = source_snap.get(t, 'live')
            synthetic = (source == 'synthetic')
            df = data_snap.get(t)
            last_close = None
            prev_close = None
            rsi14 = None
            atr14 = None
            saved_snapshot = saved_predictions.get(t)
            if df is not None and not df.empty:
                try:
                    if 'Close' in df.columns and not isinstance(df['Close'], pd.DataFrame):
                        last_close = float(df['Close'].iloc[-1])
                        if len(df) > 1:
                            prev_close = float(df['Close'].iloc[-2])
                    elif 'Adj Close' in df.columns and not isinstance(df['Adj Close'], pd.DataFrame):
                        last_close = float(df['Adj Close'].iloc[-1])
                        if len(df) > 1:
                            prev_close = float(df['Adj Close'].iloc[-2])
                    elif isinstance(df.columns, pd.MultiIndex):
                        flat_map = {}
                        for col in df.columns:
                            if isinstance(col, tuple):
                                flat_map[col] = col[0]
                        fdf = df.copy()
                        fdf.columns = [flat_map.get(c, c if not isinstance(c, tuple) else c[0]) for c in df.columns]
                        if 'Close' in fdf.columns:
                            last_close = float(fdf['Close'].iloc[-1])
                        elif 'Adj Close' in fdf.columns:
                            last_close = float(fdf['Adj Close'].iloc[-1])
                        if len(fdf) > 1 and prev_close is None:
                            prev_close = float(fdf['Close'].iloc[-2]) if 'Close' in fdf.columns else prev_close
                    if 'RSI14' in df.columns and pd.notna(df['RSI14'].iloc[-1]):
                        rsi14 = float(df['RSI14'].iloc[-1])
                    if 'ATR14' in df.columns and pd.notna(df['ATR14'].iloc[-1]):
                        atr14 = float(df['ATR14'].iloc[-1])
                except Exception:
                    pass
            if last_close is None and saved_snapshot and saved_snapshot.get('last_close') is not None:
                try:
                    last_close = float(saved_snapshot.get('last_close'))
                except Exception:
                    pass
            if prev_close is None and saved_snapshot and saved_snapshot.get('prev_close') is not None:
                try:
                    prev_close = float(saved_snapshot.get('prev_close'))
                except Exception:
                    pass
            if rsi14 is None and saved_snapshot and saved_snapshot.get('rsi14') is not None:
                try:
                    rsi14 = float(saved_snapshot.get('rsi14'))
                except Exception:
                    pass
            if atr14 is None and saved_snapshot and saved_snapshot.get('atr14') is not None:
                try:
                    atr14 = float(saved_snapshot.get('atr14'))
                except Exception:
                    pass
            ph = pl = None
            model_bundle = model_snap.get(t)
            if model_bundle is not None and df is not None and not df.empty:
                try:
                    ph, pl = model_bundle.predict(df.tail(1))
                except Exception:
                    ph = pl = None
            last_price_source = 'daily' if last_close is not None else None
            last_price_ts = None
            quote = quote_map.get(t.upper()) if real_time_enabled else None
            quote_provider = quote.get('provider') if isinstance(quote, dict) else None
            snap_open = None
            day_high = None
            day_low = None
            volume = None
            currency = None
            baseline_last_close = last_close
            quote_flag: dict | None = None
            if real_time_enabled:
                if self._realtime_intraday_enabled:
                    intraday_df = None
                    # Prefer cached intraday if available (avoid refetch when TTL valid)
                    cache_key = (t.upper(), intraday_interval)
                    cached = self._intra_cache.get(cache_key)
                    ttl = 300 if intraday_interval in ('1h','60m') else 180
                    now = time.time()
                    if cached and (now - cached[0]) < ttl:
                        intraday_df = cached[1]
                    else:
                        with self._lock:
                            fail_ts = self._intra_fail.get(cache_key)
                        if fail_ts and (now - fail_ts) < self._intra_fail_cooldown:
                            intraday_df = None
                        else:
                            try:
                                intraday_df = self.intraday_data(t, intraday_interval)
                            except Exception:
                                intraday_df = None
                            if intraday_df is None or intraday_df.empty:
                                with self._lock:
                                    self._intra_fail[cache_key] = time.time()
                            else:
                                with self._lock:
                                    self._intra_fail.pop(cache_key, None)
                    if intraday_df is not None and not intraday_df.empty:
                        try:
                            latest_idx = intraday_df.index[-1]
                            latest_row = intraday_df.iloc[-1]
                            live_price = float(latest_row['Close'])
                            if not pd.isna(live_price):
                                last_close = live_price
                                last_price_source = f'intraday_{intraday_interval}'
                                last_price_ts = int(pd.Timestamp(latest_idx).timestamp())
                            if 'RSI14' in intraday_df.columns and pd.notna(latest_row.get('RSI14')):
                                rsi14 = float(latest_row.get('RSI14'))
                            if 'ATR14' in intraday_df.columns and pd.notna(latest_row.get('ATR14')):
                                atr14 = float(latest_row.get('ATR14'))
                            if prev_close is None and len(intraday_df) > 1:
                                try:
                                    prev_close = float(intraday_df['Close'].iloc[-2])
                                except Exception:
                                    pass
                        except Exception:
                            pass
                if not quote:
                    quote = self._get_realtime_quote(t)
                if quote:
                    quote_provider = quote.get('provider') if isinstance(quote, dict) else None
                    lp = quote.get('last_price')
                    quote_allowed = True
                    lp_f = None
                    if lp is not None:
                        try:
                            lp_f = float(lp)
                            if baseline_last_close is not None and abs(baseline_last_close) > 1e-6 and self._quote_max_deviation > 0:
                                diff_pct = abs(lp_f - baseline_last_close) / abs(baseline_last_close)
                                if diff_pct > self._quote_max_deviation:
                                    quote_allowed = False
                                    quote_flag = {
                                        'reason': 'quote_deviation',
                                        'provider': quote_provider or 'unknown',
                                        'last_price': lp_f,
                                        'baseline': baseline_last_close,
                                        'diff_pct': round(diff_pct, 4)
                                    }
                                else:
                                    last_close = lp_f
                                    last_price_source = f"quote_{quote_provider}" if quote_provider else 'quote'
                            else:
                                last_close = lp_f
                                last_price_source = f"quote_{quote_provider}" if quote_provider else 'quote'
                        except Exception:
                            quote_allowed = False
                    if quote_allowed:
                        ts = quote.get('timestamp')
                        if ts is not None:
                            try:
                                last_price_ts = int(ts)
                            except Exception:
                                pass
                        prev = quote.get('previous_close')
                        if prev is not None:
                            try:
                                prev_close = float(prev)
                            except Exception:
                                pass
                        if quote.get('open') is not None:
                            try:
                                snap_open = float(quote['open'])
                            except Exception:
                                snap_open = None
                        else:
                            snap_open = None
                        day_high = quote.get('day_high')
                        day_low = quote.get('day_low')
                        volume = quote.get('volume')
                        currency = quote.get('currency')
                    else:
                        quote = None
                        quote_provider = quote_provider if quote_provider else (quote_flag.get('provider') if quote_flag else None)
            if quote and not quote_provider:
                quote_provider = quote.get('provider') if isinstance(quote, dict) else None
            entry = exit_target = stop_loss = None
            if last_close is not None:
                atr = atr14
                entry = last_close
                stop_loss = last_close - (atr if atr else (last_close * 0.03))
                if ph is not None and ph > last_close:
                    exit_target = ph
                else:
                    exit_target = last_close + (1.2 * atr if atr else (last_close * 0.05))
            snap = {
                'ticker': t,
                'last_close': last_close,
                'prev_close': prev_close,
                'pred_high': ph,
                'pred_low': pl,
                'entry': entry,
                'exit': exit_target,
                'stop_loss': stop_loss,
                'synthetic': synthetic,
                'rsi14': rsi14,
                'atr14': atr14,
                'source': source,
                'last_price_source': last_price_source
            }
            if last_price_ts is not None:
                snap['last_price_ts'] = last_price_ts
            if quote:
                if snap_open is not None:
                    snap['open'] = snap_open
                if day_high is not None:
                    try:
                        snap['day_high'] = float(day_high)
                    except Exception:
                        pass
                if day_low is not None:
                    try:
                        snap['day_low'] = float(day_low)
                    except Exception:
                        pass
                if volume is not None:
                    try:
                        snap['volume'] = int(volume)
                    except Exception:
                        pass
                if currency:
                    snap['currency'] = currency
                if quote_provider:
                    snap['quote_provider'] = quote_provider
            if quote_flag:
                snap['quote_flag'] = quote_flag
            if saved_snapshot:
                for k in ('err_high','err_low','mae_high','mae_low','err_count'):
                    if k in saved_snapshot and saved_snapshot.get(k) is not None:
                        snap[k] = saved_snapshot.get(k)
            rows.append(snap)
        # Merge persisted predictions for any missing fields
        for r in rows:
            saved = saved_predictions.get(r['ticker'])
            if not saved:
                continue
            for k in ('last_close','prev_close','pred_high','pred_low','entry','exit','stop_loss','rsi14','atr14'):
                if r.get(k) is None and saved.get(k) is not None:
                    r[k] = saved.get(k)
        if global_rl and rows:
            rows[0]['rate_limit_status'] = global_rl
        for r in rows:
            if r.get('last_price_source') is None:
                if r.get('synthetic'):
                    r['last_price_source'] = 'synthetic'
                elif saved_predictions.get(r['ticker']):
                    r['last_price_source'] = 'persisted'
                elif r.get('last_close') is not None:
                    r['last_price_source'] = 'daily'
        return rows

    def ingest_scan_snapshot(self, picks: List[dict]):
        """Ingest scan/setups rows (FIN-C logic) to persist latest live values without full model training."""
        with self._lock:
            for p in picks:
                sym = p.get('ticker') or p.get('symbol')
                if not sym: continue
                sym = sym.upper()
                if sym not in self.tickers:
                    self.tickers.append(sym)
                last_price = p.get('last_price') or p.get('price') or p.get('last_close')
                rsi = p.get('rsi14') or p.get('RSI14')
                atr = p.get('atr14') or p.get('ATR14')
                # Simple plan placeholders
                entry = last_price
                stop_loss = (last_price - (atr if atr else (last_price * 0.03))) if last_price else None
                exit_target = None
                if last_price and atr:
                    exit_target = last_price + 1.2 * atr
                snapshot = {
                    'ticker': sym,
                    'last_close': last_price,
                    'prev_close': None,
                    'pred_high': None,
                    'pred_low': None,
                    'entry': entry,
                    'exit': exit_target,
                    'stop_loss': stop_loss,
                    'rsi14': rsi,
                    'atr14': atr
                }
                self._persisted_predictions[sym] = snapshot
                try:
                    self._db_upsert_prediction(snapshot)
                except Exception:
                    pass
            # Persist updated tickers index
            try:
                self._persist_index()
            except Exception:
                pass

    def _train_thread(self):
        try:
            with self._lock:
                tickers = list(self.tickers)
                self.training_total = len(tickers)
                self.training_done = 0
            for sym in tickers:
                try:
                    # If we already have data (e.g., fetched live explicitly) reuse it; else download.
                    existing = None
                    with self._lock:
                        existing = self.data.get(sym)
                    if existing is not None and not existing.empty:
                        df = existing
                    else:
                        # Use semaphore to cap potential future parallelization (currently sequential)
                        with self._download_sem:
                            df = self._download_symbol(sym)
                    if df is None or df.empty:
                        continue
                    # Feature selection (lenient): include indicator columns even if early NaNs exist.
                    cand = [c for c in df.columns if c not in ('High','Low','Open','Adj Close','Volume')]
                    work = df[cand].copy()
                    work = work.ffill().bfill()
                    valid_cols = []
                    for c in cand:
                        series = work[c]
                        if series.isna().mean() <= 0.10:  # allow small residual gaps
                            valid_cols.append(c)
                    if not valid_cols:
                        valid_cols = [c for c in cand if c.startswith(('SMA','EMA','RSI','ATR'))]
                    feats = valid_cols
                    # Targets next bar high/low
                    shifted = df.copy()
                    shifted['TargetHigh'] = shifted['High'].shift(-1)
                    shifted['TargetLow'] = shifted['Low'].shift(-1)
                    train = shifted.dropna().iloc[-400:]
                    if train.empty: continue
                    X = train[feats]
                    y_high = train['TargetHigh']
                    y_low = train['TargetLow']
                    if len(X) < 40: continue
                    mh = RandomForestRegressor(n_estimators=60, random_state=42)
                    ml = RandomForestRegressor(n_estimators=60, random_state=42)
                    mh.fit(X, y_high)
                    ml.fit(X, y_low)
                    bundle = ModelBundle(high=mh, low=ml, features=feats)
                    with self._lock:
                        self.data[sym] = df
                        # Infer data source if not already assigned
                        if sym not in self._data_source:
                            self._data_source[sym] = 'synthetic' if os.environ.get('STOCK_SYNTHETIC') == '1' else 'live'
                        self.models[sym] = bundle
                        try:
                            with open(f"{self.store_path}/{sym}.pkl",'wb') as fh:
                                pickle.dump(bundle, fh)
                        except Exception as e:
                            logger.warning('Persist model %s failed: %s', sym, e)
                except Exception as e:
                    msg = str(e)
                    # Downgrade verbosity for common external data issues (rate limiting / HTTP errors)
                    if 'Too Many Requests' in msg or 'rate limit' in msg.lower():
                        logger.warning('Rate limited while training %s: %s', sym, msg)
                    elif 'Max retries' in msg or 'HTTPError' in msg:
                        logger.warning('Transient data error training %s: %s', sym, msg.split('\n')[0])
                    else:
                        logger.exception('Train failed for %s', sym)
                time.sleep(0.7)  # backoff to reduce rate limiting
                with self._lock:
                    self.training_done += 1
                    # Persist latest prediction snapshot if available
                    if sym in self.data and sym in self.models:
                        try:
                            ph, pl = self.models[sym].predict(self.data[sym].tail(1))
                        except Exception:
                            ph = pl = None
                        df_sym = self.data[sym]
                        last_close = float(df_sym['Close'].iloc[-1]) if 'Close' in df_sym.columns else None
                        prev_close = float(df_sym['Close'].iloc[-2]) if 'Close' in df_sym.columns and len(df_sym) > 1 else None
                        atr = df_sym['ATR14'].iloc[-1] if 'ATR14' in df_sym.columns else None
                        entry = last_close
                        stop_loss = (last_close - (atr if atr else (last_close * 0.03))) if last_close else None
                        exit_target = ph if ph is not None and last_close and ph > last_close else (last_close + (1.2*atr if (last_close and atr) else (last_close*0.05))) if last_close else None
                        # Before creating new snapshot evaluate previous prediction error (if any)
                        prev_snap = self._persisted_predictions.get(sym)
                        if prev_snap and prev_snap.get('pred_for_ts') and prev_snap.get('pred_high') is not None:
                            try:
                                target_ts = prev_snap.get('pred_for_ts')
                                # Locate actual bar matching target_ts
                                # Accept +- 12h tolerance (daily bars) by comparing date
                                dt_target = datetime.utcfromtimestamp(target_ts)
                                # find row with same date
                                actual_row = None
                                for idx, r in df_sym.iterrows():
                                    if idx.date() == dt_target.date():
                                        actual_row = r
                                if actual_row is not None and 'High' in df_sym.columns and 'Low' in df_sym.columns:
                                    act_high = float(actual_row.High)
                                    act_low = float(actual_row.Low)
                                    predH = prev_snap.get('pred_high')
                                    predL = prev_snap.get('pred_low')
                                    if predH is not None and predL is not None:
                                        errH = abs(act_high - predH)
                                        errL = abs(predL - act_low)  # maintain positive magnitude
                                        prev_count = prev_snap.get('err_count') or 0
                                        prev_mae_h = prev_snap.get('mae_high') or 0.0
                                        prev_mae_l = prev_snap.get('mae_low') or 0.0
                                        new_count = prev_count + 1
                                        mae_high = (prev_mae_h * prev_count + errH)/new_count
                                        mae_low = (prev_mae_l * prev_count + errL)/new_count
                                        prev_snap.update({
                                            'err_high': errH,
                                            'err_low': errL,
                                            'mae_high': mae_high,
                                            'mae_low': mae_low,
                                            'err_count': new_count
                                        })
                                        # Upsert updated previous snapshot with error metrics
                                        try:
                                            self._db_upsert_prediction(prev_snap)
                                        except Exception:
                                            pass
                            except Exception:
                                pass
                        snapshot = {
                            'ticker': sym,
                            'last_close': last_close,
                            'prev_close': prev_close,
                            'pred_high': ph,
                            'pred_low': pl,
                            'entry': entry,
                            'exit': exit_target,
                            'stop_loss': stop_loss,
                            'err_high': None,
                            'err_low': None,
                            'mae_high': prev_snap.get('mae_high') if prev_snap else None,
                            'mae_low': prev_snap.get('mae_low') if prev_snap else None,
                            'err_count': prev_snap.get('err_count') if prev_snap else None,
                            'pred_for_ts': int((df_sym.index[-1] + timedelta(days=1)).timestamp()) if len(df_sym.index) else None
                        }
                        self._persisted_predictions[sym] = snapshot
                        self._db_upsert_prediction(snapshot)
                        # Persist (upsert) the latest window of candle data to DB
                        try:
                            recent_candles = df_sym.tail(450)  # ~ 1.5 years daily
                            with self.database.get_conn() as conn:
                                cur = conn.cursor()
                                rows = [(
                                    sym,
                                    int(idx.timestamp()),
                                    float(r.Open),
                                    float(r.High),
                                    float(r.Low),
                                    float(r.Close),
                                    float(r.Volume) if 'Volume' in recent_candles.columns else None
                                ) for idx, r in recent_candles.iterrows()]
                                # Use executemany with INSERT OR REPLACE for idempotence
                                cur.executemany("""
                                    INSERT OR REPLACE INTO stock_candles (ticker, ts, open, high, low, close, volume)
                                    VALUES (?,?,?,?,?,?,?)
                                """, rows)
                                conn.commit()
                        except Exception as e:
                            logger.warning('Persist candles failed for %s: %s', sym, e)
        finally:
            self.training = False
            self._persist_index()
            # Invalidate any cached narratives for symbols just trained
            try:
                from . import server as _server_mod  # local import to avoid circular at top-level
                if hasattr(_server_mod, 'narrative_training_hook'):
                    _server_mod.narrative_training_hook(tickers)
            except Exception:
                pass

    def start_training(self):
        if self.training: return False
        self.training = True
        threading.Thread(target=self._train_thread, daemon=True).start()
        return True

    # --- Test helper: deterministic synthetic training without network ---
    def start_training_fake(self, symbols=None):
        """Populate synthetic data & simple models for provided symbols (or existing tickers).
        Useful in tests to avoid network and rate limiting.
        """
        import pandas as pd, numpy as np
        from datetime import datetime, timedelta
        from sklearn.ensemble import RandomForestRegressor
        if symbols is None:
            symbols = list(self.tickers)
        if not symbols:
            return False
        with self._lock:
            self.training_total = len(symbols)
            self.training_done = 0
            self.training = True
        for sym in symbols:
            try:
                now = datetime.utcnow()
                dates = [now - timedelta(days=i) for i in range(120)][::-1]
                base = 100 + np.linspace(0, 5, len(dates))
                noise = np.random.normal(0, 0.8, len(dates))
                close = base + noise
                high = close + np.random.uniform(0.5,1.2,len(dates))
                low = close - np.random.uniform(0.5,1.2,len(dates))
                openp = close + np.random.uniform(-0.4,0.4,len(dates))
                vol = np.random.randint(120000, 180000, len(dates))
                df = pd.DataFrame({'Open':openp,'High':high,'Low':low,'Close':close,'Adj Close':close,'Volume':vol}, index=pd.to_datetime(dates))
                df = enrich(df)
                cand = [c for c in df.columns if c not in ('High','Low','Open','Adj Close','Volume')]
                work = df[cand].copy().ffill().bfill()
                valid_cols = [c for c in cand if work[c].isna().mean() <= 0.10]
                if not valid_cols:
                    valid_cols = [c for c in cand if c.startswith(('SMA','EMA','RSI','ATR'))]
                feats = valid_cols
                shifted = df.copy()
                shifted['TargetHigh'] = shifted['High'].shift(-1)
                shifted['TargetLow'] = shifted['Low'].shift(-1)
                train = shifted.dropna().tail(80)
                if train.empty: continue
                X = train[feats]
                yH = train['TargetHigh']
                yL = train['TargetLow']
                mh = RandomForestRegressor(n_estimators=30, random_state=42)
                ml = RandomForestRegressor(n_estimators=30, random_state=42)
                mh.fit(X,yH); ml.fit(X,yL)
                bundle = ModelBundle(high=mh, low=ml, features=feats)
                with self._lock:
                    if sym not in self.tickers:
                        self.tickers.append(sym)
                    self.data[sym] = df
                    self.models[sym] = bundle
                    # Persist a prediction-style row to SQLite so reload_db() can reflect it
                    try:
                        last = df.tail(2)
                        last_close = float(last.iloc[-1].Close)
                        prev_close = float(last.iloc[-2].Close) if len(last) > 1 else last_close
                        high_pred, low_pred = bundle.predict(last.tail(1)[bundle.features])
                        entry = (low_pred + high_pred) / 2.0
                        exitv = high_pred * 1.01
                        stop = low_pred * 0.99
                        with self.database.get_conn() as conn:
                            cur = conn.cursor()
                            cur.execute("""
                                INSERT OR REPLACE INTO stock_predictions (ticker,last_close,prev_close,pred_high,pred_low,entry,exit,stop_loss,rsi14,atr14,err_high,err_low,mae_high,mae_low,err_count,pred_for_ts,updated_at)
                                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'))
                            """, (
                                sym.upper(), last_close, prev_close, float(high_pred), float(low_pred), entry, exitv, stop,
                                float(df['RSI14'].iloc[-1]) if 'RSI14' in df.columns and pd.notna(df['RSI14'].iloc[-1]) else None,
                                float(df['ATR14'].iloc[-1]) if 'ATR14' in df.columns and pd.notna(df['ATR14'].iloc[-1]) else None,
                                None, None, None, None, 0, int(last.index[-1].timestamp()),
                            ))
                            conn.commit()
                    except Exception as e:
                        logger.warning('Persist synthetic prediction failed %s: %s', sym, e)
                    self.training_done += 1
            except Exception:
                with self._lock:
                    self.training_done += 1
        with self._lock:
            self.training = False
        return True

    def ingest_price_frame(self, sym: str, df: pd.DataFrame, *, source: str | None = None, persist_db: bool = True, update_snapshot: bool = True) -> bool:
        """Store freshly downloaded price frame in memory, persist to SQLite, and refresh summary snapshot.

        Args:
            sym: Symbol ticker.
            df: Enriched price dataframe (expects OHLC columns).
            source: Optional data source label (e.g., 'live' or 'synthetic').
            persist_db: When True, upsert candles into ``stock_candles`` table.
            update_snapshot: When True, refresh ``_persisted_predictions`` cache for UI panels.
        Returns:
            bool indicating whether the frame was ingested.
        """
        if df is None or df.empty:
            return False
        sym_u = sym.upper()
        with self._lock:
            self.data[sym_u] = df
            if sym_u not in self.tickers:
                self.tickers.append(sym_u)
                try:
                    self._persist_index()
                except Exception:
                    pass
            if source:
                self._data_source[sym_u] = source
        if persist_db:
            try:
                recent = df.tail(600)
                import pandas as pd  # local import to avoid top-level circular refs
                with self.database.get_conn() as conn:
                    cur = conn.cursor()
                    rows: list[tuple] = []
                    for idx, row in recent.iterrows():
                        try:
                            ts = int(pd.Timestamp(idx).timestamp())
                            open_v = float(row.Open)
                            high_v = float(row.High)
                            low_v = float(row.Low)
                            close_v = float(row.Close)
                            volume_v = float(row.Volume) if 'Volume' in recent.columns and pd.notna(row.Volume) else None
                            rows.append((sym_u, ts, open_v, high_v, low_v, close_v, volume_v))
                        except Exception:
                            continue
                    if rows:
                        cur.executemany(
                            """
                            INSERT OR REPLACE INTO stock_candles (ticker, ts, open, high, low, close, volume)
                            VALUES (?,?,?,?,?,?,?)
                            """,
                            rows,
                        )
                        conn.commit()
                self.invalidate_db_candle_cache(sym_u)
            except Exception as e:
                logger.warning('Persist candles failed for %s: %s', sym_u, e)
        if update_snapshot:
            last_close = None
            prev_close = None
            try:
                if 'Close' in df.columns and not df['Close'].empty:
                    last_close = float(df['Close'].iloc[-1])
                    if len(df['Close']) > 1:
                        prev_close = float(df['Close'].iloc[-2])
            except Exception:
                pass
            atr_val = None
            try:
                if 'ATR14' in df.columns and not df['ATR14'].empty:
                    val = df['ATR14'].iloc[-1]
                    if pd.notna(val):
                        atr_val = float(val)
            except Exception:
                pass
            entry = last_close
            stop_loss = None
            if last_close is not None:
                stop_loss = last_close - (1.2 * atr_val if atr_val is not None else last_close * 0.03)
            snapshot = {
                'ticker': sym_u,
                'last_close': last_close,
                'prev_close': prev_close,
                'pred_high': None,
                'pred_low': None,
                'entry': entry,
                'exit': None,
                'stop_loss': stop_loss,
                'rsi14': float(df['RSI14'].iloc[-1]) if 'RSI14' in df.columns and pd.notna(df['RSI14'].iloc[-1]) else None,
                'atr14': atr_val,
                'err_high': None,
                'err_low': None,
                'mae_high': None,
                'mae_low': None,
                'err_count': None,
                'pred_for_ts': None,
            }
            self._persisted_predictions[sym_u] = snapshot
            try:
                self._db_upsert_prediction(snapshot)
            except Exception:
                pass
        return True

    def chart_data(self, sym: str, limit: int = 150):
        with self._lock:
            df = self.data.get(sym)
        if df is None or df.empty:
            # Fallback to DB persisted candles
            try:
                with self.database.get_conn() as conn:
                    cur = conn.cursor()
                    cur.execute("SELECT ts, open, high, low, close, volume FROM stock_candles WHERE ticker = ? ORDER BY ts DESC LIMIT ?", (sym, limit))
                    rows = cur.fetchall()
                rows = list(reversed(rows))  # oldest first
                return [
                    {
                        'time': int(ts),
                        'open': float(o) if o is not None else None,
                        'high': float(h) if h is not None else None,
                        'low': float(l) if l is not None else None,
                        'close': float(c) if c is not None else None,
                        'volume': float(v) if v is not None else None
                    } for (ts,o,h,l,c,v) in rows
                ]
            except Exception:
                return []
        recent = df.tail(limit)
        return [
            {
                'time': int(idx.timestamp()),
                'open': float(r.Open),
                'high': float(r.High),
                'low': float(r.Low),
                'close': float(r.Close),
                'volume': float(r.Volume) if 'Volume' in df.columns else None
            } for idx, r in recent.iterrows()
        ]

    def export_csv(self) -> str:
        rows = self.list_state()
        import io, csv
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(['ticker','last_close','pred_high','pred_low'])
        for r in rows:
            w.writerow([r['ticker'], r.get('last_close'), r.get('pred_high'), r.get('pred_low')])
        return buf.getvalue()

STOCK_SERVICE = StockService()
