#!/usr/bin/env python3
import sys
import os

# Add project root to sys.path
project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if project_root not in sys.path:
    sys.path.insert(0, project_root)
from backend import scanner, news_search
from fastapi import FastAPI, APIRouter, HTTPException, BackgroundTasks, Request, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from fastapi.responses import Response
from fastapi.responses import PlainTextResponse
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
try:  # motor is optional; guard to avoid hard crash if missing
    from motor.motor_asyncio import AsyncIOMotorClient  # type: ignore
except Exception:  # pragma: no cover - optional dependency
    AsyncIOMotorClient = None  # type: ignore
import os
import logging

logger = logging.getLogger("backend.server")
import atexit
import signal
import time
from pathlib import Path
from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any
from collections import deque
import uuid
from datetime import datetime
import asyncio
import contextlib
import re
import html as html_lib
import httpx
import urllib.parse
from . import scanner, news_search
from . import web_search
from .config import settings
from .llm.provider import LLMProvider, MockLLM, OpenAILLM
from starlette.middleware.base import BaseHTTPMiddleware  # legacy import; will replace with ASGI middleware below
import random
from .stock_service import STOCK_SERVICE
from .ai_agent import AIAgent, AgentTaskRequest
from statsmodels.tsa.arima.model import ARIMA
from .stock_backtest import run_backtest as run_stock_backtest
import jwt
from datetime import timedelta
import hashlib
import hmac
import secrets

# --- Download cooldown cache to mitigate yfinance rate limits ---
_DL_CACHE: dict[str, dict] = {}  # symbol -> {ts: float, rows: int}
_DL_COOLDOWN_SEC = int(os.environ.get('YF_DL_COOLDOWN_SEC', '60'))  # per-symbol cooldown
_DL_FAIL_CACHE: dict[str, float] = {}  # symbol -> last failure timestamp
_DL_FAIL_COOLDOWN_SEC = int(os.environ.get('YF_DL_FAIL_COOLDOWN_SEC', '180'))

def _download_symbol_with_cooldown(symbol: str, service):
    """Wrapper adding a short cooldown to underlying STOCK_SERVICE._download_symbol.
    If recent successful fetch within cooldown window exists, skip actual network call.
    """
    now = time.time()
    rec = _DL_CACHE.get(symbol)
    if rec and (now - rec['ts']) < _DL_COOLDOWN_SEC:
        return service.data.get(symbol)  # return already stored DataFrame (may be None)
    fail_ts = _DL_FAIL_CACHE.get(symbol)
    if fail_ts and (now - fail_ts) < _DL_FAIL_COOLDOWN_SEC:
        remaining = _DL_FAIL_COOLDOWN_SEC - (now - fail_ts)
        if remaining > 0:
            logger.info('Skipping download for %s due to recent failure cooldown (%.0fs remaining)', symbol, remaining)
        return service.data.get(symbol)
    data = service._download_symbol(symbol)
    if data is not None and not data.empty:
        _DL_CACHE[symbol] = {'ts': now, 'rows': len(data)}
        _DL_FAIL_CACHE.pop(symbol, None)
        return data
    _DL_FAIL_CACHE[symbol] = now
    return data

# Auth scaffold (reordered after api_router definition below)
JWT_SECRET = os.environ.get('JWT_SECRET','dev-secret-change')
JWT_ALG = 'HS256'
ACCESS_TOKEN_EXPIRE_MINUTES = 60*24
REFRESH_TOKEN_EXPIRE_MINUTES = 60*24*14  # 14 days
PBKDF2_ITERATIONS = int(os.environ.get('PBKDF2_ITERATIONS','480000'))
PBKDF2_ALGO = 'pbkdf2_sha256'

# --- Simple In-Memory Rate Limiting (per IP+endpoint sliding window) ---
_RL_BUCKETS: dict[tuple[str,str], list[float]] = {}
_RL_LIMITS = {
    '/auth/register': (10, 60),
    '/auth/login': (30, 60),
    '/auth/refresh': (60, 60),
    '/auth/revoke': (20, 60),
}

# --- Intraday fallback telemetry ---
_FALLBACK_COUNTS: dict[str, int] = {
    'synthetic_intraday': 0,
    'empty_intraday': 0,
    'fallback_disabled': 0,
    'intraday_live': 0,
    'requests': 0,
    'requests_with_fallback': 0,
}
_FALLBACK_LAST_TS: dict[str, float] = {}
_FALLBACK_RECENT = deque(maxlen=int(os.environ.get('FALLBACK_EVENT_BUFFER', '40')))


def _record_fallback_event(event: str, *, symbol: str, interval: str, timeframe: str, details: dict | None = None):
    now = time.time()
    _FALLBACK_COUNTS[event] = _FALLBACK_COUNTS.get(event, 0) + 1
    _FALLBACK_LAST_TS[event] = now
    payload = {
        'event': event,
        'symbol': symbol,
        'interval': interval,
        'timeframe': timeframe,
        'ts': datetime.utcnow().isoformat() + 'Z',
    }
    if details:
        payload.update(details)
    _FALLBACK_RECENT.append(payload)
    logger.info("history fallback event %s", payload)

_REDIS_RATE = None
def _init_redis():  # lazy
    global _REDIS_RATE
    if _REDIS_RATE is not None:
        return _REDIS_RATE
    url = os.environ.get('REDIS_URL')
    if not url:
        _REDIS_RATE = False
        return _REDIS_RATE
    try:
        import redis
        _REDIS_RATE = redis.Redis.from_url(url)
    except Exception:
        _REDIS_RATE = False
    return _REDIS_RATE

def _rate_limit(request: Request, path: str):
    lim = _RL_LIMITS.get(path)
    if not lim:
        return
    max_calls, window = lim
    ip = request.client.host if request and request.client else 'unknown'
    now = time.time()
    rcli = _init_redis()
    if rcli:
        try:
            key = f"rl:{ip}:{path}"
            # Use Redis sorted set: members=timestamp; score=timestamp
            pipe = rcli.pipeline()
            cutoff = now - window
            pipe.zremrangebyscore(key, 0, cutoff)
            pipe.zcard(key)
            pipe.execute()
            count = rcli.zcard(key)
            if count >= max_calls:
                # fetch earliest timestamp for Retry-After
                oldest = rcli.zrange(key, 0, 0, withscores=True)
                retry_after = window
                if oldest:
                    retry_after = int(oldest[0][1] + window - now) + 1
                raise HTTPException(status_code=429, detail=f'rate limit exceeded: {path}', headers={'Retry-After': str(retry_after)})
            pipe = rcli.pipeline()
            pipe.zadd(key, {str(now): now})
            pipe.expire(key, window)
            pipe.execute()
            return
        except HTTPException:
            raise
        except Exception:
            pass  # fallback to in-memory
    # In-memory fallback
    bucket = _RL_BUCKETS.setdefault((ip, path), [])
    cutoff = now - window
    # prune
    while bucket and bucket[0] < cutoff:
        bucket.pop(0)
    if len(bucket) >= max_calls:
        retry_after = int(bucket[0] + window - now) + 1
        raise HTTPException(status_code=429, detail=f'rate limit exceeded: {path}', headers={'Retry-After': str(retry_after)})
    bucket.append(now)

def _hash_pw_sha256(p: str) -> str:
    return hashlib.sha256(p.encode('utf-8')).hexdigest()

def _hash_pw_pbkdf2(p: str, salt: bytes | None = None) -> str:
    if salt is None:
        salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac('sha256', p.encode('utf-8'), salt, PBKDF2_ITERATIONS, dklen=32)
    return f"{PBKDF2_ALGO}${PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"

def _verify_pbkdf2(p: str, stored: str) -> bool:
    try:
        algo, iter_s, salt_hex, hash_hex = stored.split('$',3)
        if algo != PBKDF2_ALGO:
            return False
        iters = int(iter_s)
        salt = bytes.fromhex(salt_hex)
        dk = hashlib.pbkdf2_hmac('sha256', p.encode('utf-8'), salt, iters, dklen=32)
        return hmac.compare_digest(dk.hex(), hash_hex)
    except Exception:
        return False

def _hash_pw(p: str) -> str:
    return _hash_pw_pbkdf2(p)

def _verify_pw(p: str, h: str) -> bool:
    # Accept legacy sha256 for migration transparency
    if not h:
        return False
    if h.startswith(PBKDF2_ALGO+'$'):
        return _verify_pbkdf2(p, h)
    # legacy path
    return _hash_pw_sha256(p) == h
_USERS: dict[str, dict] = {}

def _ensure_users_file(root: Path):
    return root / 'users.json'

# (USERS_FILE will be set after ROOT_DIR definition later)
USERS_FILE = None  # type: ignore

def _init_users_file():
    global USERS_FILE
    if USERS_FILE is None:
        USERS_FILE = ROOT_DIR / 'users.json'
        _load_users()

def _load_users():  # loads into _USERS
    global USERS_FILE
    if USERS_FILE is None:
        return
    if USERS_FILE.exists():
        try:
            import json
            data=json.loads(USERS_FILE.read_text('utf-8'))
            if isinstance(data, dict):
                for k,v in data.items():
                    if isinstance(v, dict):
                        _USERS[k]=v
        except Exception:
            pass

def _persist_users():
    global USERS_FILE
    if USERS_FILE is None:
        return
    try:
        import json
        USERS_FILE.write_text(json.dumps(_USERS, indent=2),'utf-8')
    except Exception:
        pass

class RegisterRequest(BaseModel):
    username: str
    password: str

class LoginRequest(BaseModel):
    username: str
    password: str

class RefreshRequest(BaseModel):
    refresh_token: str
class RevokeRequest(BaseModel):
    refresh_token: str | None = None  # if provided revoke only that token
    all: bool = False  # if true revoke all refresh tokens for current user

def _create_access_token(sub: str):
    exp = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    payload={'sub':sub,'exp':exp,'type':'access'}
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALG)

def _create_refresh_token(sub: str):
    exp = datetime.utcnow() + timedelta(minutes=REFRESH_TOKEN_EXPIRE_MINUTES)
    jti = secrets.token_hex(8)
    payload={'sub':sub,'exp':exp,'type':'refresh','jti':jti}
    token = jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALG)
    # store jti for revocation checking
    rec = _USERS.get(sub)
    if rec is not None:
        rec.setdefault('refresh', {})
        rec['refresh'][jti] = {'exp': exp.isoformat()}
        _persist_users()
    return token

# --- Structured Auth Logging ---
def log_auth_event(event: str, **fields):
    try:
        payload = {'evt': event, 'ts': datetime.utcnow().isoformat()+'Z'}
        for k,v in fields.items():
            # avoid logging secrets directly
            if k in ('password','refresh_token','access_token'):
                continue
            payload[k]=v
        logger.info('[auth] %s', payload)
    except Exception:
        pass

def _get_auth_username(request: Request) -> str | None:
    auth = request.headers.get('authorization') or request.headers.get('Authorization')
    if not auth or not auth.lower().startswith('bearer '):
        return None
    token=auth.split(' ',1)[1].strip()
    try:
        data=jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
        sub=data.get('sub')
        if isinstance(sub,str) and sub in _USERS:
            return sub
    except Exception:
        return None
    return None

AsyncOpenAI = None  # no direct use after abstraction; keep name for static checks

# Instantiate AI agent aligned with capability wheel
AI_AGENT = AIAgent()

# Create initial FastAPI app and router
app = FastAPI()

# Enable CORS for local static site (8000) to call this backend (8001)
try:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:8000",
            "http://localhost:8000",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
except Exception:
    pass

# Mount top-level static site so /static/*.html works when running from pur clone
try:
    STATIC_DIR = Path(__file__).resolve().parents[2] / "static"
    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
        @app.get("/")
        async def root_index():
            # Serve the SPA homepage directly; other pages are linked under /static
            index_path = STATIC_DIR / "index.html"
            if index_path.exists():
                return FileResponse(str(index_path))
            return {"message": "static index not found", "static_dir": str(STATIC_DIR)}
    else:
        logger.warning(f"Static directory not found: {STATIC_DIR}")
except Exception as e:
    logger.warning(f"Failed to mount static directory: {e}")

# Routers will be included after all endpoints are declared (bottom of file)
api_router = APIRouter(prefix="/api")
# Separate router for admin endpoints to ensure clear registration
admin_router = APIRouter(prefix="/api/admin")

# ----- Health Endpoints -----
def _health_payload():
    now = datetime.utcnow()
    uptime_sec = (now - _START_TIME).total_seconds()
    return {"status": "ok", "uptime_sec": int(uptime_sec), "time": now.isoformat() + "Z"}

@app.get("/health", tags=["health"])
async def health_root():
    return _health_payload()

@api_router.get("/health", tags=["health"])
async def health_api():
    return _health_payload()

ROOT_DIR = Path(__file__).parent
_init_users_file()
@api_router.post('/auth/register')
async def auth_register(req: RegisterRequest, request: Request):
    """
    Registers a new user or returns tokens for an existing user if password matches.
    Edge cases:
      - Returns 400 if username is invalid (empty or too short).
      - Returns 409 if user exists and password does not match.
      - Migrates legacy password hashes to PBKDF2 transparently.
      - Initializes an empty watchlist file for new users.
    """
    _rate_limit(request, '/auth/register')
    user=req.username.strip().lower()
    if not user or len(user)<3:
        raise HTTPException(status_code=400, detail='invalid username')
    if user in _USERS:
        # Idempotent: if password matches (legacy or new), issue new tokens
        rec = _USERS[user]
        if _verify_pw(req.password, rec.get('password_hash','')):
            # Migrate hash if legacy
            if not rec.get('password_hash','').startswith(PBKDF2_ALGO+'$'):
                rec['password_hash'] = _hash_pw(req.password)
                rec['algo'] = PBKDF2_ALGO
                _persist_users()
            token=_create_access_token(user)
            refresh=_create_refresh_token(user)
            log_auth_event('register.idempotent', user=user, migrated=not rec.get('password_hash','').startswith(PBKDF2_ALGO+'$'))
            return {'access_token':token,'refresh_token':refresh,'token_type':'bearer','user':user,'existing':True,'migrated':True}
        raise HTTPException(status_code=409, detail='user exists')
    hash_=_hash_pw(req.password)
    _USERS[user]={'username':user,'password_hash':hash_, 'created': datetime.utcnow().isoformat(), 'algo':PBKDF2_ALGO, 'refresh': {}}
    _persist_users()
    token=_create_access_token(user)
    refresh=_create_refresh_token(user)
    # Initialize empty watchlist file for new user to avoid inheriting residual state
    try:
        wl_dir = ROOT_DIR / 'watchlists'
        wl_dir.mkdir(exist_ok=True)
        wl_file = wl_dir / f"user_{user}.json"
        if not wl_file.exists():
            wl_file.write_text('[]', encoding='utf-8')
    except Exception:
        pass
    log_auth_event(
        'register.created',
        user=user,
        timestamp=datetime.utcnow().isoformat() + 'Z',
        ip=request.client.host if request and request.client else None
    )
    return {'access_token':token,'refresh_token':refresh,'token_type':'bearer','user':user,'existing':False,'migrated':False}

@api_router.post('/auth/login')
async def auth_login(req: LoginRequest, request: Request, response: Response):
    _rate_limit(request, '/auth/login')
    """Authenticate user and migrate any anonymous (cookie-based) watchlist.

    Migration rules:
    - If an anonymous watchlist (cookie WLUID) exists and user has no watchlist -> move (rename) entirely.
    - If both exist -> merge by appending non-duplicate symbols from anonymous list preserving user ordering first.
    - Anonymous file/cache is removed after migration attempt. Cookie cleared.
    """
    user=req.username.strip().lower()
    rec=_USERS.get(user)
    if not rec or not _verify_pw(req.password, rec.get('password_hash','')):
        raise HTTPException(status_code=401, detail='invalid credentials')
    # If legacy hash, upgrade transparently
    if not rec.get('password_hash','').startswith(PBKDF2_ALGO+'$'):
        rec['password_hash'] = _hash_pw(req.password)
        rec['algo'] = PBKDF2_ALGO
        _persist_users()
    token=_create_access_token(user)
    refresh=_create_refresh_token(user)
    migrated=False; merged=False; added=0; final_count=None
    try:
        anon_id = request.cookies.get(COOKIE_NAME)
        user_id = f'user:{user}'
        if anon_id and anon_id != user_id:
            anon_list = _load_user_watchlist(anon_id)
            user_list = _load_user_watchlist(user_id)
            if anon_list:
                if not user_list:  # direct migration
                    _WL_CACHE[user_id] = list(anon_list)
                    migrated=True
                else:  # merge
                    existing=set(user_list)
                    for s in anon_list:
                        if s not in existing:
                            user_list.append(s); existing.add(s); added+=1
                    if added>0:
                        merged=True
                if migrated or merged:
                    _persist_user_watchlist(user_id)
                # Remove anonymous artifacts
                try:
                    p=_wl_path(anon_id)
                    if p.exists(): p.unlink()
                except Exception:
                    pass
                _WL_CACHE.pop(anon_id, None)
            # Clear cookie regardless (now authenticated)
            response.delete_cookie(COOKIE_NAME)
        final_count = len(_WL_CACHE.get(f'user:{user}', []))
    except Exception:
        # Non-fatal; proceed without migration details
        pass
    log_auth_event('login.success', user=user, migrated=migrated, merged=merged, added=added, wl_count=final_count)
    return {
        'access_token':token,
        'refresh_token':refresh,
        'token_type':'bearer',
        'user':user,
        'watchlist_migrated': migrated,
        'watchlist_merged': merged,
        'watchlist_added': added,
        'watchlist_count': final_count
    }

@api_router.post('/auth/refresh')
async def auth_refresh(req: RefreshRequest, request: Request):
    _rate_limit(request, '/auth/refresh')
    token=req.refresh_token.strip()
    try:
        data=jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
    except Exception:
        raise HTTPException(status_code=401, detail='invalid refresh token')
    if data.get('type')!='refresh':
        raise HTTPException(status_code=400, detail='not a refresh token')
    sub=data.get('sub')
    jti=data.get('jti')
    if not isinstance(sub,str) or not isinstance(jti,str) or sub not in _USERS:
        raise HTTPException(status_code=401, detail='invalid refresh token')
    rec=_USERS[sub]
    if 'refresh' not in rec or jti not in rec['refresh']:
        raise HTTPException(status_code=401, detail='revoked')
    # Rotation: remove old jti then issue new refresh + access
    try:
        rec['refresh'].pop(jti, None)
    except Exception:
        pass
    new_access=_create_access_token(sub)
    new_refresh=_create_refresh_token(sub)
    _persist_users()
    log_auth_event('refresh.rotate', user=sub)
    return {'access_token':new_access,'refresh_token':new_refresh,'token_type':'bearer','user':sub, 'rotated': True}

@api_router.post('/auth/revoke')
async def auth_revoke(req: RevokeRequest, request: Request):
    _rate_limit(request, '/auth/revoke')
    # Authenticate via access token header
    user = _get_auth_username(request)
    if not user:
        raise HTTPException(status_code=401, detail='auth required')
    rec = _USERS.get(user)
    if rec is None:
        raise HTTPException(status_code=401, detail='unknown user')
    changed=False
    if req.all:
        rec['refresh'] = {}
        changed=True
    elif req.refresh_token:
        # Decode to get jti
        try:
            data=jwt.decode(req.refresh_token.strip(), JWT_SECRET, algorithms=[JWT_ALG])
            if data.get('type')=='refresh' and data.get('sub')==user:
                jti=data.get('jti')
                if jti in rec.get('refresh', {}):
                    rec['refresh'].pop(jti, None); changed=True
        except Exception:
            pass
    if changed:
        _persist_users()
    log_auth_event('revoke', user=user, all=req.all, changed=changed)
    return {'revoked': changed, 'all': req.all}
load_dotenv(ROOT_DIR / '.env')
APP_VERSION = settings.app_version
logging.basicConfig(level=logging.INFO, format='[%(asctime)s] %(levelname)s %(name)s: %(message)s')
# Suppress noisy external library logs
atexit.register(lambda: logger.warning('Process exiting (atexit).'))

# --- Diagnostics: signal handlers & heartbeat (can help investigate unexpected exits) ---
_HEARTBEAT_ENABLED = os.environ.get('DISABLE_HEARTBEAT','0') != '1'
from datetime import datetime, timezone
_START_TIME = datetime.now(timezone.utc)
_WATCHDOG_ENABLED = os.environ.get('DISABLE_WATCHDOG','0') != '1'
_WATCHDOG_INTERVAL = int(os.environ.get('WATCHDOG_INTERVAL_SEC','45'))
_WATCHDOG_HANG_THRESHOLD = int(os.environ.get('WATCHDOG_HANG_THRESHOLD_SEC','120'))
_last_progress_ts = _START_TIME.timestamp()
_LAST_STACK_DUMP_UTC = None  # updated whenever a stack dump is taken
# --- Metrics counters (basic in-memory) ---
REQUEST_COUNT = 0
ERROR_COUNT = 0
PER_ROUTE: dict[str, int] = {}
STATUS_CODE_COUNTS: dict[str, int] = {}
LAST_REQUEST_UTC: datetime | None = None

def _capture_all_stacks() -> str:
    import sys, threading, traceback
    out_lines = [f"===== STACK DUMP @ {datetime.utcnow().isoformat()} ====="]
    frames = sys._current_frames()
    for tid, frame in frames.items():
        thread_name = ''
        for t in threading.enumerate():
            if t.ident == tid:
                thread_name = t.name
                break
        out_lines.append(f"--- Thread {tid} ({thread_name}) ---")
        out_lines.extend(traceback.format_stack(frame))
    return ''.join(out_lines)

def _log_stack_dump(reason: str):
    try:
        dump = _capture_all_stacks()
        global _LAST_STACK_DUMP_UTC
        _LAST_STACK_DUMP_UTC = datetime.utcnow()
        logger.warning(f"Stack dump requested ({reason})\n{dump}")
    except Exception as e:
        logger.error(f"Failed creating stack dump: {e}")

def _watchdog_loop():  # pragma: no cover
    import time
    global _last_progress_ts
    while _WATCHDOG_ENABLED:
        time.sleep(_WATCHDOG_INTERVAL)
        try:
            now = time.time()
            # If training is in progress use its progress as a liveness signal
            try:
                from .stock_service import STOCK_SERVICE as _SS
                # progress change: training_done advances or training flag toggles
                prog_key = f"{_SS.training}-{_SS.training_done}"
            except Exception:
                prog_key = None
            # Update liveness timestamp whenever something happens (API requests also set it via middleware optionally in future)
            if prog_key:
                _last_progress_ts = now
            # Detect potential hang (no progress for threshold)
            if (now - _last_progress_ts) > _WATCHDOG_HANG_THRESHOLD:
                _log_stack_dump(f"watchdog hang > {_WATCHDOG_HANG_THRESHOLD}s")
                _last_progress_ts = now  # prevent flooding
        except Exception as e:
            logger.warning(f"Watchdog error: {e}")

def _start_watchdog():  # pragma: no cover
    import threading
    if _WATCHDOG_ENABLED:
        try:
            t = threading.Thread(target=_watchdog_loop, name='watchdog', daemon=True)
            t.start()
        except Exception as e:
            logger.warning(f"Failed to start watchdog: {e}")

def _sig_handler(signum, frame):  # pragma: no cover - diagnostic
    try:
        logger.warning(f"Received signal {signum}; initiating shutdown.")
    except Exception:
        import uvicorn, os
        port = int(os.environ.get('PORT','8000'))
        uvicorn.run('backend.server:app', host='0.0.0.0', port=port, reload=os.environ.get('RELOAD','1')=='1')

for _sig in [getattr(signal, 'SIGTERM', None), getattr(signal, 'SIGINT', None)]:
    if _sig:
        try:
            signal.signal(_sig, _sig_handler)
        except Exception:
            pass

async def _heartbeat_loop():  # pragma: no cover - runtime aid
    while True:
        try:
            await asyncio.sleep(60)
            uptime = (datetime.utcnow() - _START_TIME).total_seconds()/60.0
            logger.info(f"Heartbeat: server alive (uptime {uptime:.1f} min)")
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.warning(f"Heartbeat error: {e}")

# --- Lifespan management replacing deprecated startup event ---
from contextlib import asynccontextmanager

@asynccontextmanager
async def app_lifespan(app_instance: FastAPI):  # pragma: no cover - runtime
    # Startup
    if _HEARTBEAT_ENABLED:
        try:
            asyncio.create_task(_heartbeat_loop())
        except Exception:
            pass
    _start_watchdog()
    # Start periodic Nasdaq refresh task
    try:
        asyncio.create_task(_nasdaq_refresh_loop())
    except Exception:
        pass
    try:
        yield
    finally:
        # Place for future graceful shutdown logic if needed
        pass

app.router.lifespan_context = app_lifespan

# --- Admin diagnostic endpoint for manual stack dump ---
@admin_router.get('/diagnostics/dump-stacks')
async def admin_dump_stacks():
    _log_stack_dump('manual endpoint trigger')
    return { 'dumped': True, 'timestamp': datetime.utcnow().isoformat() }
logging.getLogger("yfinance").setLevel(logging.WARNING)
logging.getLogger("urllib3").setLevel(logging.WARNING)
logging.getLogger("yfinance").setLevel(logging.WARNING)
logging.getLogger("urllib3").setLevel(logging.WARNING)
client = None
db = None
mongo_url = settings.mongo_url
if mongo_url:
    try:
        client = AsyncIOMotorClient(mongo_url, serverSelectionTimeoutMS=500)
        db = client[settings.db_name]
    except Exception as e:
        suppress = os.environ.get('SUPPRESS_MONGO_WARNING') == '1'
        if suppress:
            logger.info("Mongo unavailable; falling back to in-memory (suppressed warning): %s", e)
        else:
            logger.warning(f"Could not initialize Mongo client early: {e}")

# ---- LLM Provider Selection (restored) ----
def _select_llm_provider() -> LLMProvider:
    if os.environ.get('FORCE_MOCK_LLM') == '1':
        return MockLLM()
    key = settings.openai_api_key
    model = settings.openai_model
    if key:
        try:
            return OpenAILLM(api_key=key, model=model)
        except Exception:
            logger.warning("OpenAI client unavailable; falling back to mock LLM.")
    return MockLLM()

llm: LLMProvider = _select_llm_provider()
# --- Watchlist (server-side) ---
# Early flag setup (was previously near bottom; moved up so early endpoints referencing it are safe)
USE_IN_MEMORY = False  # will be updated during lifespan if Mongo is unreachable
in_memory_sessions = {}
class StockScanRequest(BaseModel):
    tickers: List[str]
    price_min: Optional[float] = 10.0
    price_max: Optional[float] = 100.0
    rsi_min: Optional[float] = 50.0
    rsi_max: Optional[float] = 70.0
    vol_factor_min: Optional[float] = 1.2
    min_avg_volume: Optional[int] = 500_000
    breakout_lookback: Optional[int] = 20
    top_n: Optional[int] = 3
    min_range_pct: Optional[float] = 0.05
    use_intraday: Optional[bool] = None

class StockPick(BaseModel):
    ticker: str
    company_name: Optional[str] = None
    last_price: float
    as_of: Optional[str] = None
    data_mode: Optional[str] = None
    score: Optional[float] = None
    rsi14: float
    volume: int
    avg_volume_20: Optional[int]
    breakout_level: Optional[float]
    atr14: Optional[float] = None
    sma20: Optional[float] = None
    sma50: Optional[float] = None
    range_pct: Optional[float] = None
    gap_pct: Optional[float] = None
    macd: Optional[float] = None
    macd_signal: Optional[float] = None
    reasons: List[str]

class StockScanResponse(BaseModel):
    picks: List[StockPick]
    debug: Dict[str, Any]

# --- Search / Session domain models (restored) ---
class Source(BaseModel):
    title: str
    url: str
    snippet: Optional[str] = None

class SearchRequest(BaseModel):
    query: str
    session_id: Optional[str] = None
    summarize_sources: Optional[bool] = False
    llm_provider: Optional[str] = None
    model: Optional[str] = None

class SearchResponse(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    question: str
    answer: str
    sources: List[Source]
    sources_summary: Optional[str] = None
    follow_up_questions: List[str]
    session_id: str
    timestamp: datetime = Field(default_factory=datetime.utcnow)

# Session & Agent domain (restored)
class KnowledgeEntry(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    topic: str
    content: str
    source_url: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)
    tokens: Optional[int] = None
    meta: Dict[str, Any] = Field(default_factory=dict)

class Agent(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str
    description: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    knowledge: List[KnowledgeEntry] = []
    meta: Dict[str, Any] = Field(default_factory=dict)
    llm_provider: Optional[str] = None
    llm_model: Optional[str] = None
    system_prompt: Optional[str] = None

class Session(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    title: str
    searches: List[SearchResponse] = []
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)

class SessionCreate(BaseModel):
    title: Optional[str] = "New Conversation"

class DiscoverStocksResponse(BaseModel):
    query: str
    picks: List[StockPick]
    sources: List[Source]

class DiscoverStocksRequest(BaseModel):
    query: str
    max_symbols: Optional[int] = 20

class SetupRequest(BaseModel):
    tickers: List[str]
    price_min: Optional[float] = 10.0
    price_max: Optional[float] = 100.0
    rsi_min: Optional[float] = 50.0
    rsi_max: Optional[float] = 70.0
    vol_factor_min: Optional[float] = 1.2
    min_avg_volume: Optional[int] = 500_000
    breakout_lookback: Optional[int] = 20
    top_n: Optional[int] = 3
    min_range_pct: Optional[float] = 0.05
    use_intraday: Optional[bool] = None
    plan_mode: Optional[str] = Field(default="breakout")
    risk_atr: Optional[float] = None
    rr1_multiple: Optional[float] = None
    rr2_multiple: Optional[float] = None

class SetupItem(BaseModel):
    ticker: str
    headline: str
    narrative: str
    price: float
    score: Optional[float] = None
    entry_low: Optional[float] = None
    entry_high: Optional[float] = None
    stop_loss: Optional[float] = None
    target1: Optional[float] = None
    target2: Optional[float] = None
    rr1: Optional[float] = None
    rr2: Optional[float] = None
    as_of: Optional[str] = None
    data_mode: Optional[str] = None
    company_name: Optional[str] = None
    rsi14: Optional[float] = None
    atr14: Optional[float] = None
    breakout_level: Optional[float] = None
    sma20: Optional[float] = None
    sma50: Optional[float] = None
    range_pct: Optional[float] = None
    gap_pct: Optional[float] = None
    macd: Optional[float] = None
    macd_signal: Optional[float] = None
    sources: List[Source]

class SetupResponse(BaseModel):
    count: int
    setups: List[SetupItem]

# -------- Agent feature models --------
class KnowledgeEntry(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    topic: str
    summary: str
    sources: List[Source]
    created_at: datetime = Field(default_factory=datetime.utcnow)
    tokens: Optional[List[str]] = None  # lightweight token index for similarity
    embedding: Optional[List[float]] = None  # optional vector embedding

def _tokenize(text: str) -> List[str]:
    parts = re.findall(r"[a-zA-Z0-9]+", text.lower())
    seen = []
    for p in parts:
        if p not in seen:
            seen.append(p)
    return seen[:256]

class AgentCreate(BaseModel):
    name: str
    description: Optional[str] = None

class Agent(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str
    description: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    knowledge: List[KnowledgeEntry] = []
    meta: Dict[str, Any] = Field(default_factory=dict, description="Arbitrary agent metadata (timestamps, caches)")
    # Optional per-agent LLM overrides
    llm_provider: Optional[str] = Field(default=None, description="'openai' or 'mock' to override global provider")
    llm_model: Optional[str] = Field(default=None, description="Model name if provider supports models (e.g., gpt-4o-mini)")
    system_prompt: Optional[str] = Field(default=None, description="Custom system prompt to prepend for agent queries")

class AgentListResponse(BaseModel):
    agents: List[Agent]

class AgentLearnRequest(BaseModel):
    topic: str
    max_sources: Optional[int] = 6

class AgentLearnResponse(BaseModel):
    agent_id: str
    entry: KnowledgeEntry
    candles: Optional[List[Dict[str, Any]]] = None  # Optional OHLCV data for stock learning

class AgentQueryRequest(BaseModel):
    question: str
    top_k: Optional[int] = 5

class AgentQueryResponse(BaseModel):
    agent_id: str
    answer: str
    used_entries: List[KnowledgeEntry]
    citations: Optional[List[str]] = None  # footnote style citations (urls)

# -------- Market Activity (Nasdaq) --------
class MarketItem(BaseModel):
    ticker: str
    name: Optional[str] = None
    price: Optional[float] = None
    change_pct: Optional[float] = None
    volume: Optional[int] = None

class NasdaqActivity(BaseModel):
    most_active: List[MarketItem] = []
    top_gainers: List[MarketItem] = []
    top_losers: List[MarketItem] = []
    retail_top5: List[MarketItem] = []  # Top 5 by Percent of Retail Equity Flow
    # Latest news/trending articles present on Nasdaq Market Activity page
    trending_articles: List[Dict[str, Any]] = []  # {title, url, published, publisher, views}
    updated_at: Optional[datetime] = None
    source_mode: Optional[str] = None  # 'json' | 'html' | 'sample'

# Simple in-memory cache for Nasdaq activity
_NAS_CACHE: dict[str, Any] = { 'data': None, 'ts': None }
_NAS_REFRESH_SECS = int(os.environ.get('NASDAQ_REFRESH_SECS', '300'))  # default 5 min

def _parse_ticker_chunks(html_text: str, limit: int = 10) -> List[MarketItem]:
    # Very lightweight HTML scrape via regex; fallback if blocked
    import re
    items: List[MarketItem] = []
    # Attempt to find ticker cells: /market-activity/stocks/<TICKER>
    for m in re.finditer(r"/market-activity/stocks/([A-Z0-9\.\-]{1,10})", html_text or ''):
        t = m.group(1).upper()
        if not any(x.ticker == t for x in items):
            items.append(MarketItem(ticker=t))
        if len(items) >= limit:
            break
    return items

async def _fetch_nasdaq_section(path: str, limit: int = 10) -> List[MarketItem]:
    url = f"https://www.nasdaq.com{path}"
    try:
        async with httpx.AsyncClient(timeout=8.0, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": "https://www.nasdaq.com/market-activity",
        }) as cli:
            r = await cli.get(url)
            if r.status_code == 200:
                return _parse_ticker_chunks(r.text, limit=limit)
    except Exception:
        pass
    return []

def _parse_trending_articles(html_text: str, limit: int = 10) -> List[Dict[str, Any]]:
    # Lightweight parse for the Trending box on /market-activity
    import re
    text = html_text or ''
    out: List[Dict[str, Any]] = []
    # Find UL block first to reduce noise
    ul_m = re.search(r"<ul[^>]*class=\"[^\"]*jupiter22-trending__items[^\"]*\"[^>]*>(.+?)</ul>", text, re.DOTALL|re.IGNORECASE)
    block = ul_m.group(1) if ul_m else text
    for m in re.finditer(r"<li[^>]*class=\"[^\"]*jupiter22-trending-articles__item[^\"]*\"[^>]*>(.+?)</li>", block, re.DOTALL|re.IGNORECASE):
        li = m.group(1)
        href_m = re.search(r"<a[^>]*href=\"([^\"]+)\"", li, re.IGNORECASE)
        title_m = re.search(r"jupiter22-trending-articles__item__title\">\s*([^<]+)\s*<", li, re.IGNORECASE)
        date_m = re.search(r"jupiter22-trending-articles__item__date\">\s*([^<]+)\s*<", li, re.IGNORECASE)
        pub_m = re.search(r"jupiter22-trending-articles__item__publisher\">\s*([^<]+)\s*<", li, re.IGNORECASE)
        views_m = re.search(r"data-view-count=\"([0-9]+)\"", m.group(0))
        href = href_m.group(1) if href_m else None
        title = title_m.group(1).strip() if title_m else None
        if not href or not title:
            continue
        url = href if href.startswith('http') else f"https://www.nasdaq.com{href}"
        item = {
            'title': title,
            'url': url,
            'published': date_m.group(1).strip() if date_m else None,
            'publisher': pub_m.group(1).strip() if pub_m else None,
            'views': int(views_m.group(1)) if views_m else None,
        }
        out.append(item)
        if len(out) >= limit:
            break
    return out

async def _fetch_nasdaq_trending(limit: int = 10) -> List[Dict[str, Any]]:
    url = "https://www.nasdaq.com/market-activity"
    try:
        async with httpx.AsyncClient(timeout=10.0, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": "https://www.nasdaq.com/market-activity",
        }) as cli:
            r = await cli.get(url)
            if r.status_code == 200 and r.text:
                return _parse_trending_articles(r.text, limit=limit)
    except Exception:
        return []
    return []

async def _fetch_nasdaq_json(path: str, params: dict | None = None) -> dict | None:
    base = "https://api.nasdaq.com"
    url = base + path
    try:
        async with httpx.AsyncClient(timeout=10.0, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Origin": "https://www.nasdaq.com",
            "Referer": "https://www.nasdaq.com/market-activity",
        }) as cli:
            r = await cli.get(url, params=params or {})
            if r.status_code == 200:
                return r.json()
    except Exception:
        return None
    return None

def _map_market_movers_json(data: dict | None, limit: int = 10) -> List[MarketItem]:
    if not data:
        return []
    try:
        rows = data.get('data', {}).get('table', {}).get('rows') or []
        out: List[MarketItem] = []
        for row in rows:
            sym = (row.get('symbol') or row.get('symbolName') or '').strip().upper()
            if not sym:
                continue
            try:
                ch = row.get('percentageChange') or row.get('pctChange') or row.get('change')
                if isinstance(ch, str):
                    ch = ch.replace('%','').replace('+','').strip()
                chf = float(ch) if ch not in (None, '') else None
            except Exception:
                chf = None
            try:
                vol = row.get('volume')
                if isinstance(vol, str):
                    vol = vol.replace(',','').strip()
                vol = int(vol) if vol not in (None, '') else None
            except Exception:
                vol = None
            out.append(MarketItem(ticker=sym, change_pct=chf, volume=vol))
            if len(out) >= limit:
                break
        return out
    except Exception:
        return []

async def _fetch_market_activity_via_json() -> dict[str, List[MarketItem]]:
    """Try Nasdaq market movers JSON endpoints. Returns dict of lists or empty."""
    most = _map_market_movers_json(await _fetch_nasdaq_json('/api/marketmovers', { 'assetclass': 'stocks', 'type': 'mostactive' }), 12)
    gain = _map_market_movers_json(await _fetch_nasdaq_json('/api/marketmovers', { 'assetclass': 'stocks', 'type': 'gainers' }), 10)
    lose = _map_market_movers_json(await _fetch_nasdaq_json('/api/marketmovers', { 'assetclass': 'stocks', 'type': 'losers' }), 10)
    retail: List[MarketItem] = []
    # Retail endpoint may vary; try a couple of likely paths
    for p in ['/api/market-intel/retail-trading-activity', '/api/marketintel/retail-trading-activity']:
        jd = await _fetch_nasdaq_json(p)
        if jd and isinstance(jd.get('data'), dict):
            try:
                rows = jd['data'].get('rows') or jd['data'].get('table', {}).get('rows') or []
                tmp: List[MarketItem] = []
                for row in rows:
                    sym = (row.get('symbol') or row.get('symbolName') or '').strip().upper()
                    if sym:
                        tmp.append(MarketItem(ticker=sym))
                        if len(tmp) >= 5:
                            break
                if tmp:
                    retail = tmp
                    break
            except Exception:
                pass
    return { 'most_active': most, 'top_gainers': gain, 'top_losers': lose, 'retail_top5': retail }

def _sample_activity() -> NasdaqActivity:
    # Deterministic sample for offline/dev/test
    syms = ["AAPL","MSFT","NVDA","AMZN","META","TSLA","AMD","GOOGL","NFLX","AVGO"]
    most = [MarketItem(ticker=s, price=100.0+i, change_pct=0.5*i, volume=1_000_000*(i+1)) for i,s in enumerate(syms[:10])]
    gain = [MarketItem(ticker=t, change_pct=+5.0-i) for i,t in enumerate(["AFRM","COIN","PLTR","SMCI","MDB"])]
    loss = [MarketItem(ticker=t, change_pct=-(3.0+i)) for i,t in enumerate(["INTC","CSCO","ORCL","PYPL","CRM"])]
    retail = [MarketItem(ticker=t, change_pct=None) for t in ["TSLA","AAPL","NVDA","AMD","PLTR"]]
    trending = [
        { 'title': 'Sample: Markets rally into close', 'url': 'https://www.nasdaq.com/articles/sample-markets-rally', 'published': 'just now', 'publisher': 'Nasdaq', 'views': 123 },
        { 'title': 'Sample: Tech leads weekly gains', 'url': 'https://www.nasdaq.com/articles/sample-tech-leads', 'published': '5 min ago', 'publisher': 'Nasdaq', 'views': 89 },
    ]
    return NasdaqActivity(most_active=most, top_gainers=gain, top_losers=loss, retail_top5=retail, trending_articles=trending)

@api_router.get('/market/nasdaq/activity', response_model=NasdaqActivity)
async def nasdaq_activity():
    if os.environ.get('NASDAQ_SCRAPE_DISABLE','0') == '1':
        act = _sample_activity()
        act.updated_at = datetime.utcnow()
        act.source_mode = 'sample'
        return act
    # Fetch sections in parallel with timeouts; if all empty, return sample
    try:
        # First try JSON APIs for better reliability
        via_json = await _fetch_market_activity_via_json()
        most = via_json.get('most_active') or []
        gain = via_json.get('top_gainers') or []
        lose = via_json.get('top_losers') or []
        retail = via_json.get('retail_top5') or []
        mode = 'json' if (most or gain or lose or retail) else 'html'
        # If any are empty, backfill from HTML pages
        if not most:
            most = await _fetch_nasdaq_section('/market-activity/most-active', 12)
        if not gain:
            gain = await _fetch_nasdaq_section('/market-activity/top-gainers', 10)
        if not lose:
            lose = await _fetch_nasdaq_section('/market-activity/top-losers', 10)
        if not retail:
            retail = await _fetch_nasdaq_section('/market-activity/retail-trading-activity', 5)
        # Fetch trending articles from the Market Activity landing page (best-effort)
        trending: List[Dict[str, Any]] = []
        try:
            trending = await _fetch_nasdaq_trending(limit=8)
        except Exception:
            trending = []
        act = NasdaqActivity(
            most_active=most or [],
            top_gainers=gain or [],
            top_losers=lose or [],
            retail_top5=retail[:5] if retail else [],
            trending_articles=trending or [],
            updated_at=datetime.utcnow(),
            source_mode=mode,
        )
        if not (act.most_active or act.top_gainers or act.top_losers or act.retail_top5):
            smp = _sample_activity()
            smp.updated_at = datetime.utcnow()
            smp.source_mode = 'sample'
            return smp
        # update cache
        try:
            _NAS_CACHE['data'] = act
            _NAS_CACHE['ts'] = datetime.utcnow()
        except Exception:
            pass
        return act
    except Exception:
        act = _sample_activity()
        act.updated_at = datetime.utcnow()
        act.source_mode = 'sample'
        return act

async def _nasdaq_refresh_loop():  # pragma: no cover - runtime aid
    while True:
        try:
            await asyncio.sleep(_NAS_REFRESH_SECS)
            try:
                await nasdaq_activity()
            except Exception as e:
                logger.info(f"Nasdaq refresh failed: {e}")
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.info(f"Nasdaq loop error: {e}")

@api_router.get('/market/nasdaq/latest', response_model=NasdaqActivity)
async def nasdaq_latest():
    data = _NAS_CACHE.get('data')
    if data:
        return data
    return await nasdaq_activity()

class LearnNasdaqRequest(BaseModel):
    include_symbols: Optional[bool] = True
    max_symbols: Optional[int] = 10

@api_router.post('/agents/{agent_id}/learn/nasdaq-activity', response_model=AgentLearnResponse)
async def agent_learn_from_nasdaq(agent_id: str, body: LearnNasdaqRequest):
    agent = await _load_agent(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail='Agent not found')
    act = await nasdaq_activity()
    # Build a concise summary
    def _fmt(section: List[MarketItem], label: str, k: int) -> str:
        sy = ', '.join([x.ticker for x in (section[:k] if section else [])])
        return f"{label}: {sy}" if sy else f"{label}: (none)"
    summary = "Nasdaq Market Activity (latest):\n" + "\n".join([
        _fmt(act.most_active, "Most Active", 10),
        _fmt(act.top_gainers, "Top Gainers", 5),
        _fmt(act.top_losers, "Top Losers", 5),
        _fmt(act.retail_top5, "Retail Top 5", 5),
    ])
    entry = KnowledgeEntry(topic='Nasdaq Market Activity', summary=summary, sources=[
        Source(title='Nasdaq Market Activity', url='https://www.nasdaq.com/market-activity')
    ], tokens=_tokenize(summary))
    agent.knowledge.append(entry)
    agent.updated_at = datetime.utcnow()
    await _store_agent(agent)
    # Optionally add symbols and trigger training
    added = []
    if body.include_symbols:
        syms: List[str] = []
        for seq in (act.most_active, act.top_gainers, act.top_losers, act.retail_top5):
            for it in seq:
                if it.ticker and it.ticker not in syms:
                    syms.append(it.ticker)
        if body.max_symbols and isinstance(body.max_symbols, int) and body.max_symbols > 0:
            syms = syms[:body.max_symbols]
        # Add to stock service
        for s in syms:
            try:
                if s not in STOCK_SERVICE.tickers:
                    STOCK_SERVICE.add_ticker(s)
                    added.append(s)
            except Exception:
                continue
        try:
            if added:
                STOCK_SERVICE.start_training()
        except Exception:
            pass
    return AgentLearnResponse(agent_id=agent.id, entry=entry, candles=None)

# ---------- Autonomous Run Models ----------
class RunLogEntry(BaseModel):
    step: int
    subquery: str
    summary: Optional[str] = None
    message: Optional[str] = None
    sources: List[Source] = []

class AgentRun(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    agent_id: str
    goal: str
    max_steps: int = 3
    current_step: int = 0
    status: str = 'running'  # running|succeeded|failed|cancelled
    logs: List[RunLogEntry] = []
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)

class AgentRunResponse(BaseModel):
    run: AgentRun

AGENT_RUNS_MEM: dict[str, AgentRun] = {}
AGENT_RUNS_FILE = ROOT_DIR / 'agent_runs.json'
_CANCEL_FLAGS: set[str] = set()

def _load_runs_file():
    if AGENT_RUNS_FILE.exists():
        try:
            import json
            data = json.loads(AGENT_RUNS_FILE.read_text('utf-8'))
            for obj in data:
                try:
                    r = AgentRun(**obj)
                    AGENT_RUNS_MEM[r.id] = r
                except Exception:
                    continue
        except Exception:
            logger.warning('Failed loading agent_runs.json; starting empty.')

def _persist_runs_file():
    try:
        if settings.mongo_url:
            return  # for now skip DB persistence; could add later
        import json
        AGENT_RUNS_FILE.write_text(
            json.dumps([r.model_dump() for r in AGENT_RUNS_MEM.values()], default=str, indent=2),
            'utf-8'
        )
    except Exception as e:
        logger.warning(f'Failed writing agent_runs.json: {e}')

_load_runs_file()

_AUTO_MAX_STEPS = int(os.environ.get('AUTO_MAX_STEPS_DEFAULT', '3'))
_AUTO_JACCARD_STOP = float(os.environ.get('AUTO_JACCARD_STOP', '0.7'))
_AUTO_ENABLE = os.environ.get('AUTO_ENABLE', '1') != '0'
_OPENAI_FALLBACK = os.environ.get('OPENAI_FALLBACK_TO_MOCK', '1') != '0'
_AUTO_STEP_DELAY_MS = int(os.environ.get('AUTO_RUN_STEP_DELAY_MS', '0'))

async def _agent_llm_for(agent: Agent) -> LLMProvider:
    if os.environ.get('FORCE_MOCK_LLM') == '1':
        return MockLLM()
    if not agent.llm_provider:
        return llm
    prov = agent.llm_provider.lower()
    if prov == 'mock':
        return MockLLM()
    if prov == 'openai':
        key = settings.openai_api_key
        if not key:
            return MockLLM()
        try:
            model_name = agent.llm_model or settings.openai_model
            return OpenAILLM(api_key=key, model=model_name)
        except Exception:
            return MockLLM()
    return llm

async def _auto_run_loop(run_id: str):
    run = AGENT_RUNS_MEM.get(run_id)
    if not run:
        return
    try:
        agent = await _load_agent(run.agent_id)
        if not agent:
            run.status = 'failed'; run.logs.append(RunLogEntry(step=0, subquery='', message='Agent missing'))
            _persist_runs_file(); return
        provider = await _agent_llm_for(agent)
        summaries_tokens: List[set] = []
        async def _chat_with_retry(provider: LLMProvider, system: str, user: str, temperature: float, max_attempts: int = 4):
            delay = 0.4
            for attempt in range(1, max_attempts+1):
                try:
                    return await provider.chat(system, user, temperature=temperature)
                except Exception as e:
                    msg = str(e).lower()
                    # Do not retry quota/429 here (handled elsewhere)
                    if any(k in msg for k in ['quota','insufficient_quota','429']):
                        raise
                    if attempt == max_attempts:
                        raise
                    await asyncio.sleep(delay + random.random()*0.2)
                    delay *= 2
            raise RuntimeError('unreachable retry loop')

        start_time = datetime.utcnow()
        # Increase default minimal runtime to widen cancellation window for tests
        min_success_seconds = float(os.environ.get('AUTO_MIN_SUCCESS_SECONDS', '0.8'))
        for step in range(1, run.max_steps+1):
            # Re-check for cancellation before starting step
            if run.status != 'running':
                _persist_runs_file(); break
            if run.id in _CANCEL_FLAGS:
                run.status = 'cancelled'; _persist_runs_file(); break
                break
            # Cooperative yield so external cancel request can land before heavy work
            await asyncio.sleep(0)
            if run.status != 'running': _persist_runs_file(); break
            if run.id in _CANCEL_FLAGS:
                run.status = 'cancelled'; _persist_runs_file(); break
            if _AUTO_STEP_DELAY_MS > 0:
                await asyncio.sleep(_AUTO_STEP_DELAY_MS/1000)
            run.current_step = step
            run.updated_at = datetime.utcnow()
            # Generate subquery
            try:
                prev_context = ''
                if run.logs:
                    recent = run.logs[-2:]
                    prev_context = '\n'.join([l.summary or '' for l in recent if l.summary])[:800]
                sys_msg = 'You are a research planner. Given a goal, produce a concise web search query (5-10 words) to gather new facts.'
                if agent.system_prompt:
                    sys_msg = agent.system_prompt.strip() + "\n\n" + sys_msg
                user_msg = f"Goal: {run.goal}\nPrior context: {prev_context or 'None'}\nReturn ONLY the query phrase." 
                try:
                    subquery = await _chat_with_retry(provider, sys_msg, user_msg, temperature=0.4)
                except Exception as e_chat:
                    # Auto fallback if quota / 429 and configured
                    msg = str(e_chat)
                    if _OPENAI_FALLBACK and ('429' in msg or 'quota' in msg.lower() or 'insufficient_quota' in msg.lower()):
                        provider = MockLLM()
                        subquery = await provider.chat(sys_msg, user_msg, temperature=0.0)
                        run.logs.append(RunLogEntry(step=step, subquery=subquery, message='LLM quota error; fell back to mock'))
                    else:
                        raise
                subquery = subquery.strip().split('\n')[0][:120]
            except Exception as e:
                subquery = run.goal[:120]
                run.logs.append(RunLogEntry(step=step, subquery=subquery, message=f'Subquery generation failed: {e}'))
            # Check cancellation after subquery generation
            if run.status != 'running': _persist_runs_file(); break
            if run.id in _CANCEL_FLAGS:
                run.status = 'cancelled'; _persist_runs_file(); break
            # Search
            try:
                src_dicts = await web_search.search_sources(subquery, top_n=6)
                sources = [Source(title=s['title'], url=s['url']) for s in src_dicts]
            except Exception as e:
                run.status='failed'; run.logs.append(RunLogEntry(step=step, subquery=subquery, message=f'Search failed: {e}', sources=[])); _persist_runs_file(); break
            if not sources:
                run.logs.append(RunLogEntry(step=step, subquery=subquery, message='No sources found', sources=[]))
                run.status = 'succeeded' if step>1 else 'failed'
                _persist_runs_file(); break
            if run.status != 'running': _persist_runs_file(); break
            if run.id in _CANCEL_FLAGS:
                run.status = 'cancelled'; _persist_runs_file(); break
            # Summarize
            try:
                titles_block = '\n'.join([s.title for s in sources])
                sum_sys = 'You are a concise researcher. Summarize the key points from the listed source titles in 4-6 bullet points.'
                if agent.system_prompt:
                    sum_sys = agent.system_prompt.strip() + "\n\n" + sum_sys
                try:
                    summary = await _chat_with_retry(provider, sum_sys, f"Goal: {run.goal}\nSubquery: {subquery}\nSources:\n{titles_block}", temperature=0.5)
                except Exception as e_sum:
                    msg = str(e_sum)
                    if _OPENAI_FALLBACK and ('429' in msg or 'quota' in msg.lower() or 'insufficient_quota' in msg.lower()):
                        provider = MockLLM()
                        summary = await provider.chat(sum_sys, f"Goal: {run.goal}\nSubquery: {subquery}\nSources:\n{titles_block}", temperature=0.0)
                        run.logs.append(RunLogEntry(step=step, subquery=subquery, message='Summary fallback to mock due to quota'))
                    else:
                        raise
            except Exception as e:
                summary = f"(fallback) Sources: {', '.join(s.title for s in sources[:3])}"
                run.logs.append(RunLogEntry(step=step, subquery=subquery, message=f'Summary fallback: {e}', summary=summary, sources=sources))
            if summary and not any(l.step==step for l in run.logs):
                run.logs.append(RunLogEntry(step=step, subquery=subquery, summary=summary, sources=sources))
            if run.status != 'running': _persist_runs_file(); break
            if run.id in _CANCEL_FLAGS:
                run.status = 'cancelled'; _persist_runs_file(); break
            # Store as knowledge entry
            try:
                entry_tokens = _tokenize(subquery + ' ' + (summary or ''))
                ke = KnowledgeEntry(topic=f"{run.goal} (step {step}: {subquery})", summary=summary or '', sources=sources[:6], tokens=entry_tokens)
                agent.knowledge.append(ke)
                agent.updated_at = datetime.utcnow()
                await _store_agent(agent)
                summaries_tokens.append(set(entry_tokens))
            except Exception as e:
                run.logs.append(RunLogEntry(step=step, subquery=subquery, message=f'Persist error: {e}', summary=summary, sources=sources))
            # Early stop on diminishing returns
            if len(summaries_tokens) >= 2:
                a, b = summaries_tokens[-1], summaries_tokens[-2]
                inter = len(a & b); union = len(a | b) or 1
                jacc = inter/union
                if jacc >= _AUTO_JACCARD_STOP:
                    run.status='succeeded'; run.logs.append(RunLogEntry(step=step, subquery=subquery, message=f'Stopped (similarity {jacc:.2f} >= threshold)'))
                    _persist_runs_file(); break
            if step == run.max_steps:
                # Defer marking success until after loop for unified logic
                break
            _persist_runs_file()
            # Inter-step delay to widen cancellation window
            if _AUTO_STEP_DELAY_MS > 0 and run.status=='running':
                await asyncio.sleep(_AUTO_STEP_DELAY_MS/1000)
        if run.status=='running':
            # Honor cancellation flag first
            if run.id in _CANCEL_FLAGS:
                run.status='cancelled'
            else:
                elapsed = (datetime.utcnow()-start_time).total_seconds()
                if elapsed < min_success_seconds and run.max_steps > 1:
                    # brief wait window for possible cancel
                    remaining = min_success_seconds - elapsed
                    end_ts = datetime.utcnow().timestamp() + remaining
                    while datetime.utcnow().timestamp() < end_ts:
                        if run.id in _CANCEL_FLAGS:
                            run.status='cancelled'
                            break
                        await asyncio.sleep(0.05)
                    if run.status=='running' and run.id not in _CANCEL_FLAGS:
                        run.status='succeeded'
                else:
                    if run.status=='running' and run.id not in _CANCEL_FLAGS:
                        run.status='succeeded'
        run.updated_at = datetime.utcnow()
        _persist_runs_file()
    except Exception as e:
        run.status='failed'
        run.logs.append(RunLogEntry(step=run.current_step, subquery='', message=f'Unhandled error: {e}'))
        _persist_runs_file()


# In-memory storage + optional JSON file persistence fallback
AGENTS_MEM: dict[str, Agent] = {}
AGENTS_FILE = ROOT_DIR / 'agents.json'
AGENTS_BACKUP_COUNT = int(os.environ.get('AGENTS_BACKUP_COUNT', '3'))

def _load_agents_file():
    if AGENTS_FILE.exists():
        try:
            import json
            data = json.loads(AGENTS_FILE.read_text(encoding='utf-8'))
            if isinstance(data, list):
                for obj in data:
                    try:
                        a = Agent(**obj)
                        AGENTS_MEM[a.id] = a
                    except Exception:
                        continue
        except Exception:
            logger.warning('Failed to load agents.json; starting fresh.')

def _persist_agents_file():
    if settings.mongo_url:
        return  # prefer database
    try:
        import json
        # rotate backups
        if AGENTS_FILE.exists() and AGENTS_BACKUP_COUNT > 0:
            for i in range(AGENTS_BACKUP_COUNT, 0, -1):
                prev = AGENTS_FILE.with_name(f"agents.json.bak{i}")
                if i == AGENTS_BACKUP_COUNT and prev.exists():
                    try: prev.unlink()
                    except Exception: pass
                if i > 1:
                    earlier = AGENTS_FILE.with_name(f"agents.json.bak{i-1}")
                    if earlier.exists():
                        try: earlier.replace(prev)
                        except Exception: pass
                else:
                    # i == 1, copy current to bak1
                    try:
                        import shutil
                        shutil.copy2(AGENTS_FILE, prev)
                    except Exception:
                        pass
        AGENTS_FILE.write_text(
              json.dumps([a.model_dump() for a in AGENTS_MEM.values()], default=str, indent=2),
            encoding='utf-8'
        )
    except Exception as e:
        logger.warning(f'Failed writing agents.json: {e}')

# Load on module import
_load_agents_file()

async def _store_agent(agent: Agent):
    if settings.mongo_url:
        try:
            await db.agents.update_one({"id": agent.id}, {"$set": agent.model_dump()}, upsert=True)
            return
        except Exception:
            pass
    AGENTS_MEM[agent.id] = agent
    _persist_agents_file()

async def _load_agent(agent_id: str) -> Agent | None:
    if settings.mongo_url:
        try:
            doc = await db.agents.find_one({"id": agent_id})
            if doc:
                return Agent(**doc)
        except Exception:
            pass
    return AGENTS_MEM.get(agent_id)

async def _list_agents() -> List[Agent]:
    out: List[Agent] = []
    if settings.mongo_url:
        try:
            cursor = db.agents.find().sort("updated_at", -1).limit(100)
            async for d in cursor:
                out.append(Agent(**d))
        except Exception:
            pass
    if not out:
        out = list(AGENTS_MEM.values())
    return out

class LevelsRequest(BaseModel):
    ticker: str
    use_intraday: Optional[bool] = None

class LevelsResponse(BaseModel):
    ticker: str
    last_price: float
    as_of: Optional[str] = None
    data_mode: Optional[str] = None
    breakout_level: Optional[float] = None
    atr14: Optional[float] = None
    rsi14: Optional[float] = None
    sma20: Optional[float] = None
    sma50: Optional[float] = None
    prev_high: Optional[float] = None
    prev_low: Optional[float] = None
    prev_close: Optional[float] = None
    pivot_p: Optional[float] = None
    pivot_r1: Optional[float] = None
    pivot_r2: Optional[float] = None
    pivot_s1: Optional[float] = None
    pivot_s2: Optional[float] = None
    swing_low_10: Optional[float] = None

## Duplicate /levels endpoint removed (was defined earlier). This block intentionally deleted to avoid duplicate operation IDs.

@api_router.post("/scan-to-setups", response_model=SetupResponse)
async def scan_to_setups(req: SetupRequest):
    """Turn scan results into narrative bullish breakout setups with computed plan levels."""
    try:
        params = scanner.ScanParams(
            price_min=req.price_min if req.price_min is not None else 5.0,
            price_max=req.price_max if req.price_max is not None else 500.0,
            rsi_min=req.rsi_min if req.rsi_min is not None else 40.0,
            rsi_max=req.rsi_max if req.rsi_max is not None else 80.0,
            vol_factor_min=req.vol_factor_min if req.vol_factor_min is not None else 1.0,
            breakout_lookback=req.breakout_lookback if req.breakout_lookback is not None else 20,
            min_avg_volume=req.min_avg_volume if req.min_avg_volume is not None else 200_000,
            top_n=req.top_n if req.top_n is not None else 3,
            min_range_pct=req.min_range_pct if req.min_range_pct is not None else 0.04,
            require_breakout=False,
            require_vol_surge=False,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        tickers = [t.strip().upper() for t in req.tickers if t.strip()]
        scan = await scanner.scan_universe(tickers, params)
        if 'error' in scan:
            raise HTTPException(status_code=400, detail=scan)
        # Fallback: if no picks, relax constraints and try again
        if not scan.get('picks'):
            relaxed = scanner.ScanParams(
                price_min=min(5.0, params.price_min or 5.0),
                price_max=max(1000.0, params.price_max or 1000.0),
                rsi_min=35.0,
                rsi_max=85.0,
                vol_factor_min=0.8,
                breakout_lookback=10,
                min_avg_volume=max(150_000, params.min_avg_volume or 150_000),
                top_n=max(5, params.top_n or 5),
                period=params.period,
                interval=params.interval,
                min_range_pct=min(0.03, params.min_range_pct or 0.05),
                require_breakout=False,
                require_vol_surge=False,
                use_intraday=getattr(params, 'use_intraday', False),
            )
            scan = await scanner.scan_universe(tickers, relaxed)
        setups: List[SetupItem] = []
        # Determine effective tuning defaults per mode
        # For breakout-anchored plans default stop buffer is 0.6 ATR; for ATR-anchored fallback it's 0.8 ATR
        risk_atr_breakout = req.risk_atr if req.risk_atr is not None else 0.6
        risk_atr_atrmode = req.risk_atr if req.risk_atr is not None else 0.8
        rr1_mult = req.rr1_multiple
        rr2_mult = req.rr2_multiple

        for p in scan.get('picks', []):
            name = p.get('company_name')
            label = f"{p['ticker']} - {name}" if name else p['ticker']
            dm = p.get('data_mode')
            headline = f"{label} (${p['last_price']:.2f}) high-volatility breakout setup"
            # Compute plan levels using requested mode
            atr = p.get('atr14') or 0.0
            bl = p.get('breakout_level')
            last = p.get('last_price') or 0.0
            plan_mode = (req.plan_mode or 'breakout').lower()
            entry_low = entry_high = stop_loss = target1 = target2 = rr1 = rr2 = None
            try:
                if plan_mode == 'pivots_strict':
                    # Exact pivot targeting: targets at R1/R2; stop just below S1 (or swing low)
                    pp = p.get('pivot_p'); r1 = p.get('pivot_r1'); r2 = p.get('pivot_r2'); s1 = p.get('pivot_s1')
                    swing_low = p.get('swing_low_10')
                    base = bl if bl else pp
                    tick = 0.01 if (last and last < 1000) else 0.1
                    if base:
                        entry_low = round(base + tick, 2)
                        entry_high = round(base + max(0.2 * (atr or 0), tick), 2)
                    # Stop: prefer S1 minus a tick, else swing low minus a tick, else ATR-based
                    candidates = []
                    if s1:
                        candidates.append(s1 - tick)
                    if swing_low:
                        candidates.append(swing_low - tick)
                    if base and atr:
                        candidates.append(base - (risk_atr_breakout * atr))
                    if candidates:
                        stop_loss = round(max(min(candidates), 0.01), 2)
                    # Targets: exact R1/R2 when available, else ATR-based
                    # Targets: prefer RR multiples if provided; else exact R1/R2; else ATR-based
                    # We'll compute RR targets after we know risk, if rr_* provided
                    if not (rr1_mult and rr2_mult):
                        if r1:
                            target1 = round(r1, 2)
                        if r2:
                            target2 = round(r2, 2)
                        if not target1 and base and atr:
                            target1 = round(base + 1.0 * atr, 2)
                        if not target2 and base and atr:
                            target2 = round(base + 1.6 * atr, 2)
                elif plan_mode == 'pivots':
                    # Use classic floor pivots from previous day
                    pp = p.get('pivot_p'); r1 = p.get('pivot_r1'); r2 = p.get('pivot_r2'); s1 = p.get('pivot_s1')
                    swing_low = p.get('swing_low_10')
                    # Entry zone: above pivot point or near breakout if provided
                    base = bl if bl else pp
                    if base:
                        buf = 0.1 * atr if atr else max(0.001 * base, 0.01)
                        entry_low = round(base + buf, 2)
                        entry_high = round(base + max(0.4 * atr, buf), 2) if atr else round((base or 0) + 0.5, 2)
                    # Stop: just below S1 or below recent swing low
                    candidates = [v for v in [s1, swing_low, (pp - ((risk_atr_breakout * atr) if pp and atr else None))] if v]
                    if candidates:
                        stop_loss = round(min(candidates) * (0.999 if min(candidates) > 5 else 0.995), 2)
                    # Targets: prefer RR multiples if provided; else R1/R2; else ATR projections
                    if not (rr1_mult and rr2_mult):
                        if r1:
                            target1 = round(r1, 2)
                        if r2:
                            target2 = round(r2, 2)
                        if not target1 and atr and base:
                            target1 = round(base + 1.0 * atr, 2)
                        if not target2 and atr and base:
                            target2 = round(base + 1.6 * atr, 2)
                elif plan_mode == 'breakout' and bl:
                    # Anchor to breakout level: small buffer above for entry zone
                    buf = 0.1 * atr if atr else max(0.001 * bl, 0.01)
                    entry_low = round(bl + buf, 2)
                    entry_high = round(bl + max(0.4 * atr, buf), 2) if atr else round(bl + 0.5, 2)
                    stop_loss = round(bl - ((risk_atr_breakout * atr) if atr else 0.5), 2)
                    if not (rr1_mult and rr2_mult):
                        target1 = round(bl + (1.0 * atr if atr else (entry_high - entry_low) * 3), 2)
                        target2 = round(bl + (1.6 * atr if atr else (entry_high - entry_low) * 6), 2)
                else:
                    # ATR-anchored around last price (fallback)
                    if atr and last:
                        entry_low = round(last - 0.1 * atr, 2)
                        entry_high = round(last + 0.1 * atr, 2)
                        stop_loss = round(last - (risk_atr_atrmode * atr), 2)
                        if not (rr1_mult and rr2_mult):
                            target1 = round(last + 1.6 * atr, 2)
                            target2 = round(last + 2.4 * atr, 2)
                # Post-compute RR-based targets if requested and risk is defined
                if all(v is not None for v in [entry_low, entry_high, stop_loss]) and entry_low and stop_loss:
                    risk = (entry_low - stop_loss)
                    if rr1_mult and risk > 0:
                        target1 = round(entry_low + rr1_mult * risk, 2)
                    if rr2_mult and risk > 0:
                        target2 = round(entry_low + rr2_mult * risk, 2)
                    if target1 is not None and target2 is not None and risk > 0:
                        rr1 = round((target1 - entry_low) / risk, 1)
                        rr2 = round((target2 - entry_low) / risk, 1)
                # Attach plan values back to p for narrative formatter
                p['entry_low'] = entry_low; p['entry_high'] = entry_high
                p['stop_loss'] = stop_loss; p['target1'] = target1; p['target2'] = target2
                p['rr1'] = rr1; p['rr2'] = rr2
            except Exception:
                pass
            narrative = _format_breakout_setup(p)
            setups.append(SetupItem(
                ticker=p['ticker'],
                headline=headline,
                narrative=narrative,
                price=p['last_price'],
                score=p.get('score'),
                entry_low=entry_low,
                entry_high=entry_high,
                stop_loss=stop_loss,
                target1=target1,
                target2=target2,
                rr1=rr1,
                rr2=rr2,
                as_of=p.get('as_of'),
                data_mode=p.get('data_mode'),
                company_name=p.get('company_name'),
                rsi14=p.get('rsi14'),
                atr14=p.get('atr14'),
                breakout_level=p.get('breakout_level'),
                sma20=p.get('sma20'),
                sma50=p.get('sma50'),
                range_pct=p.get('range_pct'),
                gap_pct=p.get('gap_pct'),
                macd=p.get('macd'),
                macd_signal=p.get('macd_signal'),
                sources=_setup_sources_for(p['ticker'])
            ))
        return SetupResponse(count=len(setups), setups=setups)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating setups: {e}")
        raise HTTPException(status_code=500, detail="Error generating setups")

# ---------------- Agent Endpoints ----------------
@api_router.get("/search")
async def search_sources_endpoint(q: str, top_n: int = 6):
    """Return a list of web sources for a query, e.g. titles + URLs.
    Example: /api/search?q=Nasdaq%20market%20activity&top_n=6
    """
    try:
        items = await web_search.search_sources(q, top_n=top_n)
    except Exception as e:
        logger.warning(f"search_sources failed: {e}")
        items = []
    return {"query": q, "sources": items}

@api_router.get("/url/meta")
async def url_meta(url: str):
    """Fetch basic page metadata for a URL: title, description, site_name, favicon.
    Favicon falls back to /favicon.ico on origin when rel icon not found.
    """
    import urllib.parse, re, html as htmlmod
    from typing import Optional
    try:
        parsed = urllib.parse.urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else None
    except Exception:
        parsed = None
        origin = None
    text: Optional[str] = None
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
        }) as cli:
            r = await cli.get(url)
            if 200 <= r.status_code < 300:
                text = r.text
    except Exception:
        text = None
    title = None; desc = None; site = None; icon = None
    if text:
        try:
            m = re.search(r"<title[^>]*>(.*?)</title>", text, re.IGNORECASE | re.DOTALL)
            if m: title = htmlmod.unescape(re.sub(r"\s+", " ", m.group(1)).strip())
        except Exception:
            pass
        def _meta(name):
            try:
                mm = re.search(rf"<meta[^>]*name=[\"']{name}[\"'][^>]*content=[\"'](.*?)[\"']", text, re.IGNORECASE | re.DOTALL)
                if mm: return htmlmod.unescape(re.sub(r"\s+", " ", mm.group(1)).strip())
            except Exception:
                return None
            return None
        def _prop(prop):
            try:
                mm = re.search(rf"<meta[^>]*property=[\"']{prop}[\"'][^>]*content=[\"'](.*?)[\"']", text, re.IGNORECASE | re.DOTALL)
                if mm: return htmlmod.unescape(re.sub(r"\s+", " ", mm.group(1)).strip())
            except Exception:
                return None
            return None
        desc = _meta('description') or _prop('og:description')
        site = _prop('og:site_name')
        # icon rel
        try:
            im = re.search(r"<link[^>]*rel=[\"'](?:icon|shortcut icon|apple-touch-icon)[\"'][^>]*href=[\"'](.*?)[\"']", text, re.IGNORECASE)
            if im:
                href = im.group(1)
                href = htmlmod.unescape(href)
                if origin and href.startswith('/'):
                    icon = origin + href
                elif href.startswith('http://') or href.startswith('https://'):
                    icon = href
        except Exception:
            pass
    if not icon and origin:
        icon = origin + '/favicon.ico'
    host = parsed.hostname if parsed else None
    return {"url": url, "title": title, "description": desc, "site_name": site, "favicon": icon, "domain": host}

# Ensure availability via direct app aliases (in case router inclusion order changes)
@app.get("/api/url/meta")
async def _alias_url_meta(url: str):
    return await url_meta(url)

@app.get("/api/search")
async def _alias_search(q: str, top_n: int = 6):
    return await search_sources_endpoint(q, top_n)

# ----------------------
# FIN-C stock endpoints (compat with top-level UI)
# ----------------------
from .database import Database as _DBClass
import json as _json
import time as _time
import pandas as _pd
import yfinance as _yf
from .stock_service import enrich as _enrich

# Define the data directory
_DATA_DIR = Path("/mnt/c/Users/Admin/OneDrive/Documents/Pur-New/data")

# Ensure other references to _DATA_DIR are valid
logger.debug(f"Using data directory: {_DATA_DIR}")

# Update database path to use absolute path
from pathlib import Path

DATABASE_PATH = str(Path("data/stock.db").resolve())
logger.info("Using database at: %s", DATABASE_PATH)

# Verify if the stock_narratives table exists
import sqlite3
conn = sqlite3.connect(DATABASE_PATH)
cursor = conn.cursor()
cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='stock_narratives';")
if cursor.fetchone() is None:
    logger.error("Table 'stock_narratives' does not exist in the database.")
else:
    logger.info("Table 'stock_narratives' exists in the database.")
    # Example: fetch narratives to verify schema
    cursor.execute("SELECT stock_symbol,timeframe,narrative,stats_json,updated_at FROM stock_narratives")
conn.close()

_db = _DBClass(str(DB_PATH))
try:
    _db.init_db()
except Exception:
    pass

_TRACKED_FILE = _DATA_DIR / "tracked_stocks.json"
if not _TRACKED_FILE.exists():
    try:
        _TRACKED_FILE.write_text(_json.dumps({"tickers": []}))
    except Exception:
        pass

def _tracked_load():
    try:
        return _json.loads(_TRACKED_FILE.read_text())
    except Exception:
        return {"tickers": []}

def _tracked_save(d):
    try:
        _TRACKED_FILE.write_text(_json.dumps(d, indent=2))
    except Exception:
        pass

def _tracked_add(ticker: str):
    d = _tracked_load()
    t = ticker.upper()
    if t not in d.get("tickers", []):
        d.setdefault("tickers", []).append(t)
        _tracked_save(d)

def _tracked_remove(ticker: str):
    d = _tracked_load()
    t = ticker.upper()
    if t in d.get("tickers", []):
        d["tickers"] = [x for x in d.get("tickers", []) if x != t]
        _tracked_save(d)

def _upsert_candles(ticker: str, df: _pd.DataFrame):
    if df.empty:
        return 0
    with _db.get_conn() as conn:
        cur = conn.cursor()

    # ----------------------
    # Top-10 Bullish/Bearish (percent change today)
    # ----------------------
    _NASDAQ100_UNIVERSE = [
        "AAPL","MSFT","AMZN","NVDA","META","GOOGL","GOOG","TSLA","AVGO","COST",
        "PEP","ADBE","NFLX","AMD","INTC","QCOM","CSCO","TXN","AMAT","SBUX",
        "ISRG","PDD","AMGN","INTU","MU","REGN","LRCX","ADI","VRTX","BKNG",
        "MRVL","MDLZ","GILD","PANW","ADP","ATVI","KLAC","AEP","SNPS","ADI",
        "TEAM","CRWD","CDNS","CTAS","NXPI","CSX","WDAY","ORLY","MAR","KDP",
        "FTNT","PAYX","ROST","ODFL","CHTR","IDXX","MCHP","PCAR","EA","EXC",
        "KHC","AZN","XEL","ALGN","EBAY","ANSS","CEG","VRSK","DXCM","MSCI",
        "SIRI","SPLK","ZS","DOCU","DDOG","ABNB","LCID","RIVN","BIDU","NTES",
        "JD","MRNA","PYPL","SHOP","SGEN","OKTA","MDB","MNST","CTSH","VRSN",
        "AFL","A"  
    ]

    def _load_universe(limit: int | None = None) -> list[str]:
        use_fixed = str(os.environ.get("TOP10_USE_FIXED","1")).strip().lower() in ("1","true","yes")
        try:
            tickers: list[str]
            if use_fixed:
                tickers = _NASDAQ100_UNIVERSE.copy()
            else:
                csv_path = Path(__file__).resolve().parents[1] / "data" / "tickers.csv"
                if csv_path.exists():
                    rows = (csv_path.read_text("utf-8").splitlines())
                    tickers = []
                    for r in rows:
                        r = r.strip()
                        if not r or r.lower().startswith("symbol"):
                            continue
                        parts = r.split(',')
                        t = (parts[0] or '').strip().upper()
                        if t:
                            tickers.append(t)
                else:
                    tickers = _NASDAQ100_UNIVERSE.copy()
            if limit:
                tickers = tickers[:limit]
            return tickers
        except Exception:
            base = _NASDAQ100_UNIVERSE.copy()
            if limit:
                base = base[:limit]
            return base

    def _compute_top10(limit: int = 10) -> dict:
        universe = _load_universe(limit=200)  # cap for performance
        if not universe:
            return {"bullish": [], "bearish": []}
        try:
            # Fetch last 2 days to compute today's percent change
            df = _yf.download(universe, period="2d", interval="1d", group_by='ticker', threads=True, progress=False)
            results = []
            now = int(_time.time())
            for t in universe:
                try:
                    sub = df[t]
                    if sub is None or sub.empty:
                        continue
                    # Expect rows for two days
                    closes = sub['Close'] if 'Close' in sub.columns else sub.get('close')
                    if closes is None or len(closes) < 2:
                        continue
                    prev, cur = float(closes.iloc[-2]), float(closes.iloc[-1])
                    if prev <= 0:
                        continue
                    pct = round((cur - prev) / prev * 100.0, 3)
                    results.append({"ticker": t, "prev_close": prev, "close": cur, "pct_change": pct, "ts": now})
                except Exception:
                    continue
            # Sort
            bullish = sorted(results, key=lambda x: x["pct_change"], reverse=True)[:limit]
            bearish = sorted(results, key=lambda x: x["pct_change"])[:limit]
            return {"bullish": bullish, "bearish": bearish}
        except Exception:
            # Fallback synthetic list
            base = [
                {"ticker": t, "prev_close": 100.0, "close": 100.0 + (i%15-7), "pct_change": round(((i%15-7)/100.0)*100, 3), "ts": int(_time.time())}
                for i, t in enumerate(universe)
            ]
            bullish = sorted(base, key=lambda x: x["pct_change"], reverse=True)[:limit]
            bearish = sorted(base, key=lambda x: x["pct_change"])[:limit]
            return {"bullish": bullish, "bearish": bearish}

    _TOP10_CACHE: dict[str, any] = {"ts": 0.0, "data": None}
    _TOP10_CACHE_TTL = int(os.environ.get("TOP10_CACHE_SEC", "60"))

    def _get_top10_cached(limit: int = 10):
        now = _time.time()
        base_limit = 200
        data = _TOP10_CACHE.get("data")
        ts = float(_TOP10_CACHE.get("ts") or 0.0)
        if data and (now - ts) < _TOP10_CACHE_TTL:
            bull = (data.get("bullish") or [])[:limit]
            bear = (data.get("bearish") or [])[:limit]
            return {"bullish": bull, "bearish": bear}
        fresh = _compute_top10(limit=base_limit)
        _TOP10_CACHE["ts"] = now
        _TOP10_CACHE["data"] = fresh
        bull = (fresh.get("bullish") or [])[:limit]
        bear = (fresh.get("bearish") or [])[:limit]
        return {"bullish": bull, "bearish": bear}

    @api_router.get("/stock/top10")
    async def stock_top10(limit: int = 10):
        data = _get_top10_cached(limit=limit)
        now = _time.time()
        ts = float(_TOP10_CACHE.get("ts") or now)
        age = int(now - ts)
        gen_iso = datetime.utcfromtimestamp(ts).isoformat() + "Z"
        return {
            "limit": limit,
            **data,
            "generated_at": gen_iso,
            "cache_age_sec": age,
            "cache_ttl_sec": _TOP10_CACHE_TTL,
        }

    # App-level alias
    @app.get("/api/stock/top10")
    async def _alias_stock_top10(limit: int = 10):
        data = _get_top10_cached(limit=limit)
        now = _time.time()
        ts = float(_TOP10_CACHE.get("ts") or now)
        age = int(now - ts)
        gen_iso = datetime.utcfromtimestamp(ts).isoformat() + "Z"
        return {
            "limit": limit,
            **data,
            "generated_at": gen_iso,
            "cache_age_sec": age,
            "cache_ttl_sec": _TOP10_CACHE_TTL,
        }

    # ----------------------
    # Background cache refresher (hourly)
    # ----------------------
    _TOP10_BG_TASK = None

    async def _top10_bg_runner():
        refresh_sec = int(os.environ.get("TOP10_BG_REFRESH_SEC","3600"))
        base_limit = 200
        while True:
            try:
                fresh = _compute_top10(limit=base_limit)
                _TOP10_CACHE["ts"] = _time.time()
                _TOP10_CACHE["data"] = fresh
            except Exception:
                pass
            await asyncio.sleep(refresh_sec)

    @app.on_event("startup")
    async def _top10_bg_start():
        global _TOP10_BG_TASK
        try:
            _TOP10_BG_TASK = asyncio.create_task(_top10_bg_runner())
        except Exception:
            _TOP10_BG_TASK = None

    @app.on_event("shutdown")
    async def _top10_bg_stop():
        try:
            t = _TOP10_BG_TASK
            if t:
                t.cancel()
        except Exception:
            pass
        rows = 0
        for ts, row in df.iterrows():
            cur.execute(
                """
                INSERT INTO stock_candles (ticker, ts, open, high, low, close, volume)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ticker.upper(),
                    int(_pd.Timestamp(ts).timestamp()),
                    float(row.get("Open", None) or row.get("open", 0.0)),
                    float(row.get("High", None) or row.get("high", 0.0)),
                    float(row.get("Low", None) or row.get("low", 0.0)),
                    float(row.get("Close", None) or row.get("close", 0.0)),
                    float(row.get("Volume", None) or row.get("volume", 0.0)),
                ),
            )
            rows += 1
        conn.commit()
        return rows

def _compute_predictions(ticker: str, df: _pd.DataFrame):
    if df.empty:
        return None
    edf = _enrich(df)
    last = edf.iloc[-1]
    last_close = float(last["Close"]) if "Close" in last else float(last.get("close", 0.0))
    prev_close = float(edf.iloc[-2]["Close"]) if len(edf) > 1 else last_close
    atr = float(last.get("ATR14", 0.0))
    sma = float(last.get("SMA20", last_close))
    ema = float(last.get("EMA20", last_close))
    rsi = float(last.get("RSI14", 50.0))
    pred_high = round(last_close + atr * 0.5, 4)
    pred_low = round(last_close - atr * 0.5, 4)
    entry = round(last_close, 4) if (ema > sma and 40 <= rsi <= 60) else None
    exit = round(last_close, 4) if (ema < sma or rsi >= 70) else None
    stop_loss = round(last_close - atr * 1.5, 4) if atr > 0 else None
    with _db.get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT OR REPLACE INTO stock_predictions (
                ticker, last_close, prev_close, pred_high, pred_low,
                entry, exit, stop_loss, rsi14, atr14, err_high, err_low,
                mae_high, mae_low, err_count, pred_for_ts, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ticker.upper(), last_close, prev_close, pred_high, pred_low,
                entry, exit, stop_loss, rsi, atr, None, None,
                None, None, 0, int(_time.time()) + 24*3600,
                datetime.utcnow().isoformat(timespec="seconds")
            ),
        )
        conn.commit()
    return {
        "ticker": ticker.upper(),
        "last_close": last_close,
        "prev_close": prev_close,
        "pred_high": pred_high,
        "pred_low": pred_low,
        "entry": entry,
        "exit": exit,
        "stop_loss": stop_loss,
        "rsi14": rsi,
        "atr14": atr,
        "pred_for_ts": int(_time.time()) + 24*3600,
        "updated_at": datetime.utcnow().isoformat(timespec="seconds"),
    }

@api_router.get("/stock/latest")
async def stock_latest(ticker: str = "NVDA"):
    base = sum(ord(c) for c in ticker.upper()) % 100
    price = round(100 + base * 1.23, 2)
    change = round((base % 7 - 3) * 0.5, 2)
    return {"ticker": ticker.upper(), "price": price, "change": change}

@api_router.get("/stock/synthetic")
async def stock_synth(ticker: str = "NVDA"):
    base = sum(ord(c) for c in ticker.upper())
    series = [{"t": i, "p": round(100 + (base % 50) * 0.1 + i * 0.25, 2)} for i in range(60)]
    return {"ticker": ticker.upper(), "series": series}

@api_router.post("/stock/quote")
async def stock_quote(payload: dict):
    ticker = (payload or {}).get("ticker", "NVDA").upper()
    # Synthetic short-circuit (demo mode or when explicitly enabled)
    try:
        if str(os.environ.get("STOCK_SYNTHETIC","0")).strip().lower() in ("1","true","yes"):
            base = sum(ord(c) for c in ticker)
            cur = round(100 + (base % 50) * 0.1, 2)
            prev_close = round(cur * 0.99, 2)
            details = {
                "previous_close": prev_close,
                "open": None,
                "bid": None,
                "bid_size": None,
                "ask": None,
                "ask_size": None,
                "day_range": None,
                "year_range": None,
                "volume": None,
                "average_volume": None,
                "market_cap": None,
                "beta_5y": None,
                "pe_ratio_ttm": None,
                "eps_ttm": None,
                "earnings_date": None,
                "forward_dividend": None,
                "forward_yield": None,
                "ex_dividend_date": None,
                "target_mean_price": None,
            }
            return {
                "ticker": ticker,
                "currency": None,
                "current": cur,
                "details": details,
                "last_candle": None,
                "source": "synthetic"
            }
    except Exception:
        pass
    try:
        t = _yf.Ticker(ticker)
        try:
            fast = t.fast_info
        except Exception:
            fast = {}
        info = {}
        try:
            info = t.info if hasattr(t, "info") else {}
        except Exception:
            info = {}
        try:
            hist = t.history(period="1d", interval="1m")
        except Exception:
            hist = _pd.DataFrame()
        def _g(d, *keys, default=None):
            for k in keys:
                v = None
                if isinstance(d, dict):
                    v = d.get(k)
                else:
                    try:
                        v = getattr(d, k, None)
                    except Exception:
                        v = None
                if v is not None:
                    return v
            return default
        cur = float(_g(fast, "last_price", default=_g(info, "regularMarketPrice", default=0.0)) or 0.0)
        openp = float(_g(fast, "open", default=_g(info, "regularMarketOpen", default=0.0)) or 0.0)
        prev_close = float(_g(fast, "previous_close", default=_g(info, "regularMarketPreviousClose", default=0.0)) or 0.0)
        day_low = float(_g(fast, "day_low", default=_g(info, "dayLow", default=0.0)) or 0.0)
        day_high = float(_g(fast, "day_high", default=_g(info, "dayHigh", default=0.0)) or 0.0)
        year_low = float(_g(fast, "year_low", default=_g(info, "fiftyTwoWeekLow", default=0.0)) or 0.0)
        year_high = float(_g(fast, "year_high", default=_g(info, "fiftyTwoWeekHigh", default=0.0)) or 0.0)
        bid = float(_g(fast, "bid", default=_g(info, "bid", default=0.0)) or 0.0)
        ask = float(_g(fast, "ask", default=_g(info, "ask", default=0.0)) or 0.0)
        bid_size = int(_g(fast, "bid_size", default=_g(info, "bidSize", default=0)) or 0)
        ask_size = int(_g(fast, "ask_size", default=_g(info, "askSize", default=0)) or 0)
        volume = int(_g(fast, "volume", default=_g(info, "volume", default=0)) or 0)
        avg_volume = int(_g(fast, "average_volume", default=_g(info, "averageVolume", default=0)) or 0)
        mcap = int(_g(fast, "market_cap", default=_g(info, "marketCap", default=0)) or 0)
        beta = float(_g(info, "beta", default=None) or 0.0)
        pe_ratio = float(_g(info, "trailingPE", default=None) or 0.0)
        eps_ttm = float(_g(info, "epsTrailingTwelveMonths", default=None) or 0.0)
        earnings_date = _g(info, "earningsDate", default=None)
        fwd_div = _g(info, "dividendRate", default=None)
        fwd_yield = _g(info, "dividendYield", default=None)
        ex_div_date = _g(info, "exDividendDate", default=None)
        target_mean = float(_g(info, "targetMeanPrice", default=None) or 0.0)
        currency = _g(fast, "currency", default=_g(info, "currency", default=None))
        last_candle = hist.tail(1).to_dict(orient="records") if isinstance(hist, _pd.DataFrame) and not hist.empty else None
        details = {
            "previous_close": prev_close,
            "open": openp,
            "bid": bid,
            "bid_size": bid_size,
            "ask": ask,
            "ask_size": ask_size,
            "day_range": f"{day_low} - {day_high}",
            "year_range": f"{year_low} - {year_high}",
            "volume": volume,
            "average_volume": avg_volume,
            "market_cap": mcap,
            "beta_5y": beta,
            "pe_ratio_ttm": pe_ratio or None,
            "eps_ttm": eps_ttm or None,
            "earnings_date": earnings_date,
            "forward_dividend": fwd_div,
            "forward_yield": fwd_yield,
            "ex_dividend_date": ex_div_date,
            "target_mean_price": target_mean or None,
        }
        if cur > 0.0:
            return {
                "ticker": ticker,
                "currency": currency,
                "current": cur,
                "details": details,
                "last_candle": last_candle,
                "source": "yfinance"
            }
    except Exception:
        # fall through to DB/synthetic fallback
        pass
    # Fallback: pull last values from local cache/DB
    try:
        with _db.get_conn() as conn:
            c = conn.cursor()
            c.execute(
                "SELECT last_close, prev_close, rsi14, atr14, updated_at FROM stock_predictions WHERE ticker = ?",
                (ticker,)
            )
            row = c.fetchone()
            last_close = float(row[0]) if row and row[0] is not None else 0.0
            prev_db = float(row[1]) if row and row[1] is not None else last_close
            # Try last candle
            c.execute(
                "SELECT ts, open, high, low, close, volume FROM stock_candles WHERE ticker = ? ORDER BY ts DESC LIMIT 1",
                (ticker,)
            )
            crow = c.fetchone()
            last_candle = None
            if crow:
                last_candle = [{
                    "ts": int(crow[0] or 0),
                    "Open": float(crow[1] or 0.0),
                    "High": float(crow[2] or 0.0),
                    "Low": float(crow[3] or 0.0),
                    "Close": float(crow[4] or 0.0),
                    "Volume": float(crow[5] or 0.0),
                }]
            details_cache = {
                "previous_close": prev_db,
                "open": None,
                "bid": None,
                "bid_size": None,
                "ask": None,
                "ask_size": None,
                "day_range": None,
                "year_range": None,
                "volume": None,
                "average_volume": None,
                "market_cap": None,
                "beta_5y": None,
                "pe_ratio_ttm": None,
                "eps_ttm": None,
                "earnings_date": None,
                "forward_dividend": None,
                "forward_yield": None,
                "ex_dividend_date": None,
                "target_mean_price": None,
            }
            return {
                "ticker": ticker,
                "currency": currency,
                "current": last_close,
                "details": details_cache,
                "last_candle": last_candle,
                "source": "cache"
            }
    except Exception:
        # Final synthetic fallback if DB lacks entries
        base = sum(ord(c) for c in ticker)
        cur = round(100 + (base % 50) * 0.1, 2)
        prev_close = round(cur * 0.99, 2)
        details_syn = {
            "previous_close": prev_close,
            "open": None,
            "bid": None,
            "bid_size": None,
            "ask": None,
            "ask_size": None,
            "day_range": None,
            "year_range": None,
            "volume": None,
            "average_volume": None,
            "market_cap": None,
            "beta_5y": None,
            "pe_ratio_ttm": None,
            "eps_ttm": None,
            "earnings_date": None,
            "forward_dividend": None,
            "forward_yield": None,
            "ex_dividend_date": None,
            "target_mean_price": None,
        }
        return {
            "ticker": ticker,
            "currency": None,
            "current": cur,
            "details": details_syn,
            "last_candle": None,
            "source": "synthetic-fallback"
        }

@api_router.post("/stock/history")
async def stock_history(payload: dict):
    ticker = (payload or {}).get("ticker", "NVDA").upper()
    period = (payload or {}).get("period", "5d")
    interval = (payload or {}).get("interval", "1h")
    t = _yf.Ticker(ticker)
    try:
        df = t.history(period=period, interval=interval)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"yfinance error: {e}")
    out = df.reset_index()
    col = "Datetime" if "Datetime" in out.columns else "Date"
    out["ts"] = out[col].astype("int64") // 10**9
    return {
        "ticker": ticker,
        "period": period,
        "interval": interval,
        "candles": out[["ts", "Open", "High", "Low", "Close", "Volume"]].to_dict(orient="records"),
    }

@api_router.post("/stock/upsert")
async def stock_upsert(payload: dict):
    ticker = (payload or {}).get("ticker", "NVDA").upper()
    period = (payload or {}).get("period", "1mo")
    interval = (payload or {}).get("interval", "1d")
    t = _yf.Ticker(ticker)
    try:
        df = t.history(period=period, interval=interval)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"yfinance error: {e}")
    rows = _upsert_candles(ticker, df)
    preds = _compute_predictions(ticker, df)
    try:
        _tracked_add(ticker)
    except Exception:
        pass
    return {"ok": True, "upserted": rows, "predictions": preds}

@api_router.get("/stock/list")
async def stock_list():
    d = _tracked_load()
    items = []
    with _db.get_conn() as conn:
        cur = conn.cursor()
        for t in d.get('tickers', []):
            cur.execute(
                "SELECT last_close, prev_close, pred_high, pred_low, entry, exit, stop_loss, rsi14, atr14, updated_at FROM stock_predictions WHERE ticker = ?",
                (t.upper(),),
            )
            row = cur.fetchone()
            if row:
                last_close, prev_close, pred_high, pred_low, entry, exit, stop_loss, rsi14, atr14, updated_at = row
            else:
                last_close = prev_close = pred_high = pred_low = entry = exit = stop_loss = rsi14 = atr14 = updated_at = None
            items.append({
                'ticker': t,
                'last_close': last_close,
                'prev_close': prev_close,
                'pred_high': pred_high,
                'pred_low': pred_low,
                'entry': entry,
                'exit': exit,
                'stop_loss': stop_loss,
                'rsi14': rsi14,
                'atr14': atr14,
                'updated_at': updated_at,
            })
    return {'items': items, 'training': False, 'progress': {'total': 0, 'done': 0, 'percent': 0}}

@api_router.post('/stock/add')
async def stock_add(payload: dict):
    sym = (payload or {}).get('symbol') or (payload or {}).get('ticker')
    if not sym:
        raise HTTPException(status_code=400, detail='symbol required')
    try:
        _tracked_add(sym)
    except Exception:
        pass
    return {'ok': True, 'symbol': sym.upper()}

@api_router.post('/stock/remove')
async def stock_remove(payload: dict):
    sym = (payload or {}).get('symbol') or (payload or {}).get('ticker')
    if not sym:
        raise HTTPException(status_code=400, detail='symbol required')
    try:
        _tracked_remove(sym)
    except Exception:
        pass
    return {'ok': True, 'symbol': sym.upper()}

@api_router.post("/stock/forecast")
async def stock_forecast(payload: dict):
    ticker = (payload or {}).get("ticker", "NVDA").upper()
    period = (payload or {}).get("period", "1mo")
    interval = (payload or {}).get("interval", "1d")
    t = _yf.Ticker(ticker)
    try:
        df = t.history(period=period, interval=interval)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"yfinance error: {e}")
    preds = _compute_predictions(ticker, df)
    quote = await stock_quote({"ticker": ticker})
    return {"quote": quote, "predictions": preds, "sources": ["yfinance", "indicators"]}

# --- App-level aliases to ensure routes are present even if router inclusion is delayed ---
@app.get("/api/stock/latest")
async def _alias_stock_latest(ticker: str = "NVDA"):
    return await stock_latest(ticker)

@app.get("/api/stock/synthetic")
async def _alias_stock_synth(ticker: str = "NVDA"):
    return await stock_synth(ticker)

@app.post("/api/stock/quote")
async def _alias_stock_quote(payload: dict):
    try:
        return await stock_quote(payload)
    except Exception:
        # Last-resort fallback to keep FIN-C responsive
        tkr = (payload or {}).get("ticker", "NVDA").upper()
        base = sum(ord(c) for c in tkr)
        cur = round(100 + (base % 50) * 0.1, 2)
        prev_close = round(cur * 0.99, 2)
        details = {
            "previous_close": prev_close,
            "open": None,
            "bid": None,
            "bid_size": None,
            "ask": None,
            "ask_size": None,
            "day_range": None,
            "year_range": None,
            "volume": None,
            "average_volume": None,
            "market_cap": None,
            "beta_5y": None,
            "pe_ratio_ttm": None,
            "eps_ttm": None,
            "earnings_date": None,
            "forward_dividend": None,
            "forward_yield": None,
            "ex_dividend_date": None,
            "target_mean_price": None,
        }
        return {
            "ticker": tkr,
            "currency": None,
            "current": cur,
            "details": details,
            "last_candle": None,
            "source": "alias-fallback"
        }

@app.post("/api/stock/history")
async def _alias_stock_history(payload: dict):
    return await stock_history(payload)

@app.post("/api/stock/upsert")
async def _alias_stock_upsert(payload: dict):
    return await stock_upsert(payload)

@app.get("/api/stock/list")
async def _alias_stock_list():
    return await stock_list()

@app.post("/api/stock/add")
async def _alias_stock_add(payload: dict):
    return await stock_add(payload)

@app.post("/api/stock/remove")
async def _alias_stock_remove(payload: dict):
    return await stock_remove(payload)

@app.post("/api/stock/forecast")
async def _alias_stock_forecast(payload: dict):
    return await stock_forecast(payload)

# Ensure Top-10 alias is registered alongside other aliases
@app.get("/api/stock/top10")
async def _alias_stock_top10_fixed(limit: int = 10):
    try:
        logger.info("[routes] /api/stock/top10 alias invoked (limit=%s)", limit)
    except Exception:
        pass
    try:
        # Prefer cached computation if helpers are available
        data = _get_top10_cached(limit=limit)
        now = _time.time()
        ts = float(_TOP10_CACHE.get("ts") or now)
        age = int(now - ts)
        gen_iso = datetime.utcfromtimestamp(ts).isoformat() + "Z"
        return {
            "limit": limit,
            **data,
            "generated_at": gen_iso,
            "cache_age_sec": age,
            "cache_ttl_sec": _TOP10_CACHE_TTL,
        }
    except Exception:
        # Synthetic fallback
        universe = ["AAPL","MSFT","AMZN","NVDA","META","GOOGL","GOOG","TSLA","AVGO","COST"]
        now = int(_time.time())
        base = [
            {"ticker": t, "prev_close": 100.0, "close": 100.0 + (i%15-7), "pct_change": round(((i%15-7)/100.0)*100, 3), "ts": now}
            for i, t in enumerate(universe)
        ]
        bullish = sorted(base, key=lambda x: x["pct_change"], reverse=True)[:limit]
        bearish = sorted(base, key=lambda x: x["pct_change"])[:limit]
        gen_iso = datetime.utcfromtimestamp(now).isoformat() + "Z"
        return {
            "limit": limit,
            "bullish": bullish,
            "bearish": bearish,
            "generated_at": gen_iso,
            "cache_age_sec": 0,
            "cache_ttl_sec": int(os.environ.get("TOP10_CACHE_SEC","60")),
        }
# Lightweight health endpoints
@app.get("/health")
async def health():
    now = datetime.utcnow()
    uptime_sec = (now - _START_TIME).total_seconds()
    return {"status": "ok", "uptime_sec": int(uptime_sec), "time": now.isoformat() + "Z"}

@app.get("/api/health")
async def api_health():
    return await health()

# Also expose health on the API router (for consistency)
@api_router.get("/health")
async def api_router_health():
    return await health()

@api_router.post("/agents", response_model=Agent)
async def create_agent(req: AgentCreate):
    agent = Agent(name=req.name.strip(), description=req.description or None)
    await _store_agent(agent)
    return agent

@api_router.get("/agents", response_model=AgentListResponse)
async def list_agents():
    agents = await _list_agents()
    return AgentListResponse(agents=agents)

@api_router.post("/agents/{agent_id}/learn", response_model=AgentLearnResponse)
async def agent_learn(agent_id: str, body: AgentLearnRequest):
    agent = await _load_agent(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    topic = body.topic.strip()
    if not topic:
        raise HTTPException(status_code=400, detail="Topic required")
    # Detect if topic is a stock ticker directive like "TICKER: AAPL" or single uppercase word
    import re, json
    ticker_match = None
    if re.match(r'^[A-Z]{1,6}$', topic):
        ticker_match = topic
    else:
        m = re.match(r'^(?:TICKER|STOCK)[:\s]+([A-Z]{1,6})$', topic.upper())
        if m: ticker_match = m.group(1)
    chart_svg = None
    incremental_note = None
    if ticker_match:
        # Implement simple historical + incremental fetch using yfinance if available, else mock
        import datetime as _dt
        now = _dt.datetime.utcnow()
        # Attach a metadata field on agent description (lightweight) storing last fetch per ticker
        if not hasattr(agent, 'meta'):
            try:
                agent.meta = {}
            except Exception:
                pass
        last_key = f"hist_{ticker_match}"  # store ISO timestamp
        last_ts = None
        if getattr(agent, 'meta', None):
            last_ts = agent.meta.get(last_key)
        start = None
        full_fetch = last_ts is None
        if last_ts:
            try:
                start = _dt.datetime.fromisoformat(last_ts)
            except Exception:
                start = None
        import math
        candles = []
        try:
            import yfinance as yf  # type: ignore
            if full_fetch:
                df = yf.download(ticker_match, period='1y', interval='1d', progress=False, auto_adjust=False)
            else:
                # fetch recent 30 days for incremental, then filter > last_ts
                df = yf.download(ticker_match, period='30d', interval='1d', progress=False, auto_adjust=False)
            if hasattr(df, 'iterrows'):
                for idx, row in df.iterrows():
                    # idx can be Timestamp
                    try:
                        ts = idx.to_pydatetime() if hasattr(idx, 'to_pydatetime') else idx
                    except Exception:
                        ts = now
                    if start and ts <= start:
                        continue
                    o = float(row['Open']); h = float(row['High']); l = float(row['Low']); c = float(row['Close']); v = float(row['Volume']) if 'Volume' in row else 0.0
                    candles.append({"t": ts.isoformat(), "o": o, "h": h, "l": l, "c": c, "v": v})
            # If API returned empty (rate limit or no data), synthesize minimal series
            if not candles:
                base = 100.0
                for i in range(10):
                    o = base + i * 0.5
                    h = o + 1.0
                    l = o - 0.8
                    c = o + 0.3
                    candles.append({"t": (now - _dt.timedelta(days=10-i)).isoformat(), "o": o, "h": h, "l": l, "c": c, "v": 100000 + i*1000})
        except Exception:
            # fallback mock 5 candles
            base = 100.0
            for i in range(5):
                o = base + i
                h = o + 1.5
                l = o - 1.2
                c = o + 0.4
                candles.append({"t": (now - _dt.timedelta(days=5-i)).isoformat(), "o": o, "h": h, "l": l, "c": c, "v": 100000 + i*5000})
        if candles:
            # Merge candles into existing knowledge entry for ticker if exists (store as JSON in summary tail)
            incremental_note = "initial fetch" if full_fetch else f"incremental +{len(candles)}"
            agent.meta = getattr(agent, 'meta', {})
            agent.meta[last_key] = now.isoformat()
            # Build tiny SVG for last up to 60 candles
            recent = candles[-60:]
            if recent:
                # scale
                highs = [x['h'] for x in recent]; lows = [x['l'] for x in recent]
                hi = max(highs); lo = min(lows); span = hi - lo or 1.0
                W = max(300, len(recent)*6); H = 140
                parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}"><rect width="100%" height="100%" fill="var(--card,#111)"/>' ]
                for i, cd in enumerate(recent):
                    try:
                        x = 5 + i*6
                        y_high = (1 - (cd['h']-lo)/span) * (H-10) + 5
                        y_low = (1 - (cd['l']-lo)/span) * (H-10) + 5
                        y_open = (1 - (cd['o']-lo)/span) * (H-10) + 5
                        y_close = (1 - (cd['c']-lo)/span) * (H-10) + 5
                        color = '#10b981' if cd['c']>=cd['o'] else '#ef4444'
                        parts.append(f'<line x1="{x+2}" x2="{x+2}" y1="{y_high:.2f}" y2="{y_low:.2f}" stroke="{color}" stroke-width="1" />')
                        body_y = min(y_open, y_close)
                        body_h = max(2, abs(y_close - y_open))
                        parts.append(f'<rect x="{x}" y="{body_y:.2f}" width="4" height="{body_h:.2f}" fill="{color}" />')
                    except Exception:
                        continue
            # Represent candle data as a pseudo-source to keep existing schema untouched
            # Append a synthetic knowledge entry capturing this batch
            summary = f"{ticker_match} {incremental_note}: {len(candles)} candles captured."
            entry = KnowledgeEntry(topic=f"STOCK:{ticker_match}", summary=summary, sources=[], tokens=_tokenize(summary))
            agent.knowledge.append(entry)
            agent.updated_at = datetime.utcnow()
            await _store_agent(agent)
            # Return early with stock-specific response including raw candles (frontend will chart)
            return AgentLearnResponse(agent_id=agent.id, entry=entry, candles=candles)
    # Collect sources using existing web_search or fallback
    sources: List[Source] = []
    try:
        items = await web_search.search_sources(topic, top_n=body.max_sources or 6)
        for it in items:
            title = it.get('title') or it.get('url')
            url = it.get('url')
            if title and url:
                sources.append(Source(title=title, url=url))
    except Exception as e:
        logger.warning(f"agent learn search failed: {e}")
        if not sources:
            sources = generate_mock_sources(topic)
    # Build summary via LLM
    # Resolve per-agent LLM (fallback to global)
    def _agent_llm(a: Agent) -> LLMProvider:
        if not a.llm_provider:
            return llm
        prov = a.llm_provider.lower()
        if prov == 'mock':
            return MockLLM()
        if prov == 'openai':
            key = settings.openai_api_key
            if not key:
                return MockLLM()
            try:
                model_name = a.llm_model or settings.openai_model
                return OpenAILLM(api_key=key, model=model_name)
            except Exception:
                return MockLLM()
        return llm
    try:
        context_snippets = "\n".join([s.title for s in sources[:6]])
        base_system = (
            "You are a concise research assistant. Summarize the topic using bullet points, citing relevant concepts."
        )
        if agent.system_prompt:
            base_system = agent.system_prompt.strip() + "\n\n" + base_system
        answer = await _agent_llm(agent).chat(base_system, f"Topic: {topic}\nSources:\n{context_snippets}", temperature=0.4)
    except Exception:
        answer = f"Summary for {topic}: (fallback) " + ", ".join([s.title for s in sources[:3]])
    entry_tokens = _tokenize(topic + " " + answer)
    entry = KnowledgeEntry(topic=topic, summary=answer, sources=sources[:10], tokens=entry_tokens)
    # Append knowledge and persist
    agent.knowledge.append(entry)
    agent.updated_at = datetime.utcnow()
    await _store_agent(agent)
    return AgentLearnResponse(agent_id=agent.id, entry=entry)

@api_router.post("/agents/{agent_id}/query", response_model=AgentQueryResponse)
async def agent_query(agent_id: str, body: AgentQueryRequest):
    agent = await _load_agent(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    q = body.question.strip()
    if not q:
        raise HTTPException(status_code=400, detail="Question required")
    if not agent.knowledge:
        raise HTTPException(status_code=400, detail="Agent has no knowledge yet. Use learn endpoint first.")
    # Determine if embedding model available
    use_embeddings = False
    embed_fn = None
    try:
        if os.environ.get('ENABLE_AGENT_EMBEDDINGS', '1') != '0':
            from sentence_transformers import SentenceTransformer  # type: ignore
            # cache model globally
            global _agent_embed_model
            if '_agent_embed_model' not in globals():
                _agent_embed_model = SentenceTransformer(os.environ.get('AGENT_EMBED_MODEL', 'all-MiniLM-L6-v2'))
            model = _agent_embed_model
            def _embed(texts: List[str]):
                return model.encode(texts, normalize_embeddings=True).tolist()
            embed_fn = _embed
            use_embeddings = True
    except Exception:
        use_embeddings = False

    scored = []
    if use_embeddings and embed_fn:
        # Prepare embeddings for entries if missing
        to_compute = []
        idx_map = []
        for i, ent in enumerate(agent.knowledge):
            if not ent.embedding:
                to_compute.append(ent.topic + "\n" + ent.summary)
                idx_map.append(i)
        if to_compute:
            try:
                vectors = embed_fn(to_compute)
                for j, vec in enumerate(vectors):
                    agent.knowledge[idx_map[j]].embedding = vec
                # persist updated embeddings without altering timestamps heavily
                await _store_agent(agent)
            except Exception:
                use_embeddings = False
        if use_embeddings:
            # Embed query
            try:
                q_vec = embed_fn([q])[0]
                import math
                def dot(a,b):
                    return sum(x*y for x,y in zip(a,b))
                for ent in agent.knowledge:
                    if not ent.embedding:
                        continue
                    sim = dot(q_vec, ent.embedding)
                    scored.append((sim, ent))
            except Exception:
                scored.clear(); use_embeddings=False
    if not use_embeddings:
        # Fallback Jaccard
        q_tokens = set(_tokenize(q))
        for ent in agent.knowledge:
            if not ent.tokens:
                ent.tokens = _tokenize(ent.topic + " " + ent.summary)
            et = set(ent.tokens)
            inter = len(q_tokens & et)
            union = len(q_tokens | et) or 1
            sim = inter / union
            scored.append((sim, ent))
    scored.sort(key=lambda x: (x[0], x[1].created_at), reverse=True)
    k = body.top_k or 5
    used = [e for _, e in scored[:k]]
    context_blocks = []
    citations = []
    for idx, ent in enumerate(used, start=1):
        # collect up to first 2 source URLs for citation footnotes
        src_urls = [s.url for s in (ent.sources or [])][:2]
        for u in src_urls:
            citations.append(u)
        context_blocks.append(f"[Entry {idx}] Topic: {ent.topic}\nSummary: {ent.summary}")
    context_text = "\n\n".join(context_blocks)
    try:
        base_system = (
            "You are an agent answering questions strictly using provided knowledge context. If unsure, say you lack data."
        )
        if agent.system_prompt:
            base_system = agent.system_prompt.strip() + "\n\n" + base_system
        # Reuse helper defined earlier in file
        def _agent_llm(a: Agent) -> LLMProvider:
            if not a.llm_provider:
                return llm
            prov = a.llm_provider.lower()
            if prov == 'mock':
                return MockLLM()
            if prov == 'openai':
                key = settings.openai_api_key
                if not key:
                    return MockLLM()
                try:
                    model_name = a.llm_model or settings.openai_model
                    return OpenAILLM(api_key=key, model=model_name)
                except Exception:
                    return MockLLM()
            return llm
        answer = await _agent_llm(agent).chat(base_system, f"Context:\n{context_text}\n\nQuestion: {q}\nAnswer. When referencing a piece, use (Entry N).", temperature=0.3)
    except Exception:
        answer = "Temporary issue answering with knowledge context."
    return AgentQueryResponse(agent_id=agent.id, answer=answer, used_entries=used, citations=citations)

# ----------- Admin Endpoints -------------
class LLMUpdateRequest(BaseModel):
    provider: str  # 'openai' | 'mock'
    model: Optional[str] = None

@admin_router.post("/llm")
async def update_llm(req: LLMUpdateRequest):
    """Switch the LLM provider/model at runtime. Returns current status."""
    global llm
    try:
        prov = req.provider.lower()
        if prov == 'mock':
            llm = MockLLM()
        elif prov == 'openai':
            key = settings.openai_api_key
            if not key:
                raise HTTPException(status_code=400, detail="OPENAI_API_KEY not configured")
            model = req.model or settings.openai_model
            llm = OpenAILLM(api_key=key, model=model)
        else:
            raise HTTPException(status_code=400, detail="provider must be 'openai' or 'mock'")
        return {"provider": type(llm).__name__, "model": getattr(llm, 'model', None)}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update LLM: {e}")
        raise HTTPException(status_code=500, detail="Failed to update LLM")

class WeightsUpdateRequest(BaseModel):
    weights: dict

@admin_router.get("/weights")
async def get_weights():
    """Return current ranking weights used by the scanner."""
    try:
        return {"weights": scanner.get_weights()}
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to retrieve weights")

@admin_router.post("/weights")
async def update_weights(req: WeightsUpdateRequest):
    """Update ranking weights (partial or full). Unknown keys ignored."""
    try:
        if not isinstance(req.weights, dict):
            raise HTTPException(status_code=400, detail="weights must be an object")
        updated = scanner.update_weights(req.weights)
        return {"weights": updated}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to update weights")

# ---------------- Alerts feature (moved earlier so routes register before include_router) ----------------
from dataclasses import dataclass

@dataclass
class Alert:
    id: str
    symbol: str
    type: str  # price_cross | pct_change | atr_move
    params: dict
    created_at: datetime
    triggered_at: datetime | None = None
    last_value: float | None = None

ALERTS: dict[str, Alert] = {}

class CreateAlertRequest(BaseModel):
    symbol: str
    type: str
    params: dict

class AlertResponse(BaseModel):
    id: str
    symbol: str
    type: str
    params: dict
    created_at: datetime
    triggered_at: datetime | None
    last_value: float | None

    @staticmethod
    def from_alert(a: Alert):
        return AlertResponse(id=a.id, symbol=a.symbol, type=a.type, params=a.params, created_at=a.created_at, triggered_at=a.triggered_at, last_value=a.last_value)

PRICE_TYPES = { 'price_cross', 'pct_change', 'atr_move' }

def evaluate_alerts():  # unified evaluation
    if not ALERTS:
        return
    rows = { r['ticker']: r for r in STOCK_SERVICE.list_state() }
    # We may need ATR; attempt to fetch from internal data
    for a in ALERTS.values():
        sym = a.symbol
        row = rows.get(sym)
        if not row:
            continue
        price = row.get('last_close')
        if price is None:
            continue
        a.last_value = price
        if a.triggered_at:
            continue  # already triggered
        p = a.params or {}
        now = datetime.utcnow()
        try:
            if a.type == 'price_cross':
                target = float(p.get('target'))
                direction = p.get('direction', 'above')
                if direction == 'above' and price >= target:
                    a.triggered_at = now
                elif direction == 'below' and price <= target:
                    a.triggered_at = now
            elif a.type == 'pct_change':
                base = float(p.get('base'))
                pct = float(p.get('pct'))
                if base != 0:
                    change = abs((price - base) / base)
                    if change >= pct:
                        a.triggered_at = now
            elif a.type == 'atr_move':
                base = float(p.get('base'))
                atr_mult = float(p.get('atr_mult'))
                # Retrieve ATR14 from data if available
                df = STOCK_SERVICE.data.get(sym)
                atr_val = None
                if df is not None and not df.empty and 'ATR14' in df.columns:
                    atr_val = float(df['ATR14'].iloc[-1])
                if atr_val and atr_val > 0:
                    move = (price - base) / atr_val
                    direction = p.get('direction', 'up')
                    if direction == 'up' and move >= atr_mult:
                        a.triggered_at = now
                    elif direction == 'down' and (-move) >= atr_mult:
                        a.triggered_at = now
        except Exception:
            continue

# Legacy alerts helpers (provide minimal stubs for import compatibility)
class _AlertBM(BaseModel):
    condition: str
    value: float
    note: Optional[str] = None

_ALERTS: list[dict] = []

def _alerts_db_path():
    import os
    return os.path.join(os.path.dirname(__file__), "stock_data.db")

def _alerts_db_insert(rec):
    # no-op stub; alerts kept in memory via _ALERTS
    pass

def _alerts_db_update(alert_id, updates):
    # no-op stub for legacy endpoints
    pass

def _alerts_db_mark_triggered(alert_id, ts):
    # no-op stub for legacy endpoints
    pass

@api_router.post('/stock/alerts')
async def create_alert(req: CreateAlertRequest):
    sym = req.symbol.upper()
    if req.condition not in ('price_above','price_below','rsi_over','rsi_under'):
        raise HTTPException(status_code=400, detail='invalid condition')
    rec = {
        'id': 0,  # placeholder until DB insert assigns
        'symbol': sym,
        'condition': req.condition,
        'value': float(req.value),
        'note': req.note,
        'created_at': datetime.utcnow().isoformat()+'Z',
        'triggered_at': None
    }
    _alerts_db_insert(rec)
    _ALERTS.append(rec)
    return AlertResponse.from_alert(alert)

# Finally, include routers so all endpoints above are active
app.include_router(api_router)
app.include_router(admin_router)

# --- Ensure Top-10 route is registered at app-level (reliable visibility) ---
try:
    # Reuse existing cache + helpers if defined above
    _TOP10_CACHE
    _TOP10_CACHE_TTL
    def __top10_payload(limit: int = 10):
        data = _get_top10_cached(limit=limit)
        now = _time.time()
        ts = float(_TOP10_CACHE.get("ts") or now)
        age = int(now - ts)
        gen_iso = datetime.utcfromtimestamp(ts).isoformat() + "Z"
        return {
            "limit": limit,
            **data,
            "generated_at": gen_iso,
            "cache_age_sec": age,
            "cache_ttl_sec": _TOP10_CACHE_TTL,
        }

    @app.get("/api/stock/top10", include_in_schema=True)
    async def stock_top10_fixed(limit: int = 10):
        return __top10_payload(limit)
except Exception:
    # Fallback minimal implementation (synthetic only)
    @app.get("/api/stock/top10", include_in_schema=True)
    async def stock_top10_fixed(limit: int = 10):
        universe = ["AAPL","MSFT","AMZN","NVDA","META","GOOGL","GOOG","TSLA","AVGO","COST"]
        now = int(_time.time())
        base = [
            {"ticker": t, "prev_close": 100.0, "close": 100.0 + (i%15-7), "pct_change": round(((i%15-7)/100.0)*100, 3), "ts": now}
            for i, t in enumerate(universe)
        ]
        bullish = sorted(base, key=lambda x: x["pct_change"], reverse=True)[:limit]
        bearish = sorted(base, key=lambda x: x["pct_change"])[:limit]
        gen_iso = datetime.utcfromtimestamp(now).isoformat() + "Z"
        return {
            "limit": limit,
            "bullish": bullish,
            "bearish": bearish,
            "generated_at": gen_iso,
            "cache_age_sec": 0,
            "cache_ttl_sec": int(os.environ.get("TOP10_CACHE_SEC","60")),
        }

# --- Override quote route post-router inclusion to ensure robust fallback ---
@app.post("/api/stock/quote", include_in_schema=True)
async def _alias_stock_quote_override(payload: dict):
    try:
        return await stock_quote(payload)
    except Exception:
        tkr = (payload or {}).get("ticker", "NVDA").upper()
        base = sum(ord(c) for c in tkr)
        cur = round(100 + (base % 50) * 0.1, 2)
        prev_close = round(cur * 0.99, 2)
        details = {
            "previous_close": prev_close,
            "open": None,
            "bid": None,
            "bid_size": None,
            "ask": None,
            "ask_size": None,
            "day_range": None,
            "year_range": None,
            "volume": None,
            "average_volume": None,
            "market_cap": None,
            "beta_5y": None,
            "pe_ratio_ttm": None,
            "eps_ttm": None,
            "earnings_date": None,
            "forward_dividend": None,
            "forward_yield": None,
            "ex_dividend_date": None,
            "target_mean_price": None,
        }
        return {
            "ticker": tkr,
            "currency": None,
            "current": cur,
            "details": details,
            "last_candle": None,
            "source": "alias-override"
        }

@api_router.get('/stock/alerts')
async def list_alerts(include_inactive: bool = True):
    rows = _ALERTS if include_inactive else [a for a in _ALERTS if not a['triggered_at']]
    return {'alerts': rows}

@api_router.delete('/stock/alerts/{alert_id}')
async def delete_alert(alert_id: int):
    found = None
    for a in list(_ALERTS):
        if a.get('id') == alert_id:
            found = a; break
    if not found:
        raise HTTPException(status_code=404, detail='Alert not found')
    try:
        import sqlite3
        with sqlite3.connect(_alerts_db_path()) as conn:
            cur = conn.cursor()
            cur.execute('DELETE FROM stock_alerts WHERE id=?', (alert_id,))
            conn.commit()
    except Exception as e:
        logger.warning(f'Failed DB delete alert {alert_id}: {e}')
    try:
        _ALERTS.remove(found)
    except Exception:
        pass
    return {'deleted': True, 'id': alert_id}

class AlertEdit(_AlertBM):
    condition: str | None = None
    value: float | None = None
    note: str | None = None

@api_router.patch('/stock/alerts/{alert_id}')
async def edit_alert(alert_id: int, patch: AlertEdit):
    # locate alert
    target = None
    for a in _ALERTS:
        if a.get('id') == alert_id:
            target = a; break
    if not target:
        raise HTTPException(status_code=404, detail='alert not found')
    updates: dict = {}
    if patch.condition is not None:
        if patch.condition not in ('price_above','price_below','rsi_over','rsi_under'):
            raise HTTPException(status_code=400, detail='invalid condition')
        target['condition'] = patch.condition; updates['condition'] = patch.condition
    if patch.value is not None:
        try:
            fv = float(patch.value)
        except Exception:
            raise HTTPException(status_code=400, detail='invalid value')
        target['value'] = fv; updates['value'] = fv
    if patch.note is not None:
        target['note'] = patch.note; updates['note'] = patch.note
    if updates:
        _alerts_db_update(alert_id, updates)
    return {'updated': True, 'alert': target, 'fields': list(updates.keys())}

@api_router.get('/stock/alerts/poll')
async def poll_alerts():
    triggered = []
    for a in _ALERTS:
        if a['triggered_at']:
            continue
        if _evaluate_alert(a):
            ts = datetime.utcnow().isoformat()+'Z'
            a['triggered_at'] = ts
            triggered.append(a)
            if a.get('id'):
                _alerts_db_mark_triggered(a['id'], ts)
    return {'triggered': triggered, 'active': [x for x in _ALERTS if not x['triggered_at']]}

@api_router.websocket('/stock/alerts/ws')
async def alerts_ws(ws: WebSocket):  # pragma: no cover
    await ws.accept()
    _ALERT_WS_CONNECTIONS.append(ws)
    try:
        await ws.send_json({'type':'alerts.init','active':[a for a in _ALERTS if not a['triggered_at']]})
        while True:
            # No client messages required; keep connection alive
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        try:
            _ALERT_WS_CONNECTIONS.remove(ws)
        except Exception:
            pass

@api_router.get('/stock/backtest/{symbol}')
async def stock_backtest(symbol: str):
    return run_stock_backtest(symbol)

class StockIngestRequest(BaseModel):
    picks: List[dict]

@api_router.post('/stock/ingest_scan')
async def stock_ingest_scan(req: StockIngestRequest):
    # Allow passing the picks array from FIN-C scan or narrative setups to seed last_close/rsi/atr
    if not isinstance(req.picks, list) or not req.picks:
        raise HTTPException(status_code=400, detail='picks list required')
    STOCK_SERVICE.ingest_scan_snapshot(req.picks)
    return {'ingested': len(req.picks)}

@api_router.post("/search", response_model=SearchResponse)
async def search(request: SearchRequest, background_tasks: BackgroundTasks):
    """Perform AI-powered search"""
    try:
        # Create or get session
        session_id = request.session_id or str(uuid.uuid4())
        
        # Get conversation history for context
        conversation_history = []
        if request.session_id:
            if USE_IN_MEMORY:
                session_doc = in_memory_sessions.get(request.session_id)
                if session_doc:
                    conversation_history = [
                        f"Q: {search['question']}\nA: {search['answer'][:200]}..."
                        for search in session_doc.get('searches', [])[-3:]
                    ]
            else:
                session_doc = await db.sessions.find_one({"id": request.session_id})
                if session_doc:
                    conversation_history = [
                        f"Q: {search['question']}\nA: {search['answer'][:200]}..." 
                        for search in session_doc.get('searches', [])[-3:]  # Last 3 exchanges
                    ]
        
        # Optional per-request override of provider/model
        global llm
        old_llm = llm
        if request.llm_provider or request.model:
            try:
                if request.llm_provider and request.llm_provider.lower() == 'mock':
                    llm = MockLLM()
                elif request.llm_provider and request.llm_provider.lower() == 'openai':
                    key = settings.openai_api_key
                    model = request.model or settings.openai_model
                    if not key:
                        raise ValueError("OPENAI_API_KEY is not set")
                    llm = OpenAILLM(api_key=key, model=model)
                elif request.model:
                    # Change only the model for current provider if supported
                    if hasattr(llm, 'set_model'):
                        llm.set_model(request.model)  # type: ignore
            except Exception as _e:
                logger.warning(f"Per-request LLM override failed: {_e}; using existing provider")
        # Perform AI search (guarded: fall back to deterministic web search on failure)
        try:
            search_response = await perform_ai_search(request.query, session_id, conversation_history)
        except Exception as _e:
            logger.warning('perform_ai_search failed (%s); falling back to sync web search', _e)
            # fallback: lightweight sync search to provide results for UI
            try:
                sync_results = _sync_search(request.query, top_n=5)
                sources = [dict(title=r.get('title'), url=r.get('url'), snippet=r.get('snippet')) for r in sync_results]
                answer = '\n\n'.join([r.get('snippet','') for r in sync_results]) or f'No immediate results for {request.query}'
                search_response = SearchResponse(
                    question=request.query,
                    answer=answer,
                    sources=sources,
                    sources_summary=None,
                    follow_up_questions=[f'Explore {request.query} news', f'What is the investment thesis for {request.query}'],
                    session_id=session_id,
                )
            except Exception:
                # Last resort: minimal mock response
                search_response = SearchResponse(
                    question=request.query,
                    answer='No results available at this time.',
                    sources=[],
                    sources_summary=None,
                    follow_up_questions=[],
                    session_id=session_id,
                )
        # Restore provider after request-specific override
        llm = old_llm
        
        # Optionally summarize sources by fetching content and using OpenAI
        if request.summarize_sources:
            try:
                search_response.sources = await enrich_sources_with_summaries(
                    search_response.sources,
                    request.query
                )
                # Aggregate a combined sources summary
                search_response.sources_summary = await aggregate_sources_summary(
                    search_response.sources,
                    request.query,
                )
            except Exception:
                logger.warning("Source summarization failed; continuing without summaries.")
        
        # Save search result in background
        background_tasks.add_task(save_search_result, search_response, session_id)
        
        return search_response
        
    except Exception as e:
        logger.error(f"Error in search endpoint: {str(e)}")
        raise HTTPException(status_code=500, detail="Internal server error during search")

@api_router.post("/scan-stocks", response_model=StockScanResponse)
async def scan_stocks(req: StockScanRequest):
    """Scan a list of tickers for breakout, RSI, and volume criteria."""
    try:
        # Validate tickers: user sometimes pastes long natural-language text
        valid = []
        for t in req.tickers:
            s = t.strip().upper()
            if not s:
                continue
            # Accept common US ticker patterns up to 7 chars, letters/digits/.-
            if re.fullmatch(r"[A-Z][A-Z0-9\.\-]{0,6}", s):
                valid.append(s)
        if not valid:
            raise HTTPException(status_code=400, detail={
                "error": "No valid tickers found. Enter symbols like AAPL MSFT NVDA (space-separated).",
                "hint": "Use the 'Discover from web' box for natural-language screening, or paste a short list of symbols."
            })
        # Large lists: chunk to avoid overwhelming data source
        if len(valid) > settings.scan_max_tickers:
            raise HTTPException(status_code=400, detail={
                "error": f"Too many symbols (max {settings.scan_max_tickers}).",
                "hint": "Reduce the list or increase SCAN_MAX_TICKERS server setting."
            })
        # Inclusive defaults for quick scanner
        params = scanner.ScanParams(
            price_min=req.price_min if req.price_min is not None else 5.0,
            price_max=req.price_max if req.price_max is not None else 500.0,
            rsi_min=req.rsi_min if req.rsi_min is not None else 40.0,
            rsi_max=req.rsi_max if req.rsi_max is not None else 80.0,
            vol_factor_min=req.vol_factor_min if req.vol_factor_min is not None else 1.0,
            breakout_lookback=req.breakout_lookback if req.breakout_lookback is not None else 20,
            min_avg_volume=req.min_avg_volume if req.min_avg_volume is not None else 200_000,
            top_n=req.top_n if req.top_n is not None else 3,
            min_range_pct=req.min_range_pct if req.min_range_pct is not None else 0.04,
            require_breakout=False,
            require_vol_surge=False,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        if len(valid) <= settings.scan_batch_size:
            result = await scanner.scan_universe(valid, params)
        else:
            # Chunk and aggregate
            agg_picks = []
            for i in range(0, len(valid), settings.scan_batch_size):
                chunk = valid[i:i+settings.scan_batch_size]
                r = await scanner.scan_universe(chunk, params)
                if isinstance(r, dict) and r.get('picks'):
                    agg_picks.extend(r['picks'])
            # Sort and trim
            agg_picks.sort(key=lambda x: (x['volume'] / max(1, x['avg_volume_20'] or 1)), reverse=True)
            result = {"count": min(len(agg_picks), params.top_n), "picks": agg_picks[: params.top_n]}

        # If nothing matched, relax constraints and retry once so UI shows something actionable
        if not result.get('picks'):
            relaxed = scanner.ScanParams(
                price_min=min(5.0, params.price_min or 5.0),
                price_max=max(1000.0, params.price_max or 1000.0),
                rsi_min=35.0,
                rsi_max=85.0,
                vol_factor_min=0.8,
                breakout_lookback=10,
                min_avg_volume=max(150_000, params.min_avg_volume or 150_000),
                top_n=max(5, params.top_n or 5),
                period=params.period,
                interval=params.interval,
                min_range_pct=min(0.03, params.min_range_pct or 0.05),
                require_breakout=False,
                require_vol_surge=False,
                use_intraday=getattr(params, 'use_intraday', False),
            )
            if len(valid) <= settings.scan_batch_size:
                result = await scanner.scan_universe(valid, relaxed)
            else:
                agg_picks = []
                for i in range(0, len(valid), settings.scan_batch_size):
                    chunk = valid[i:i+settings.scan_batch_size]
                    r = await scanner.scan_universe(chunk, relaxed)
                    if isinstance(r, dict) and r.get('picks'):
                        agg_picks.extend(r['picks'])
                agg_picks.sort(key=lambda x: (x['volume'] / max(1, x['avg_volume_20'] or 1)), reverse=True)
                result = {"count": min(len(agg_picks), relaxed.top_n), "picks": agg_picks[: relaxed.top_n]}
        if 'error' in result:
            raise HTTPException(status_code=400, detail=result)
        # Ensure debug field is always present to satisfy response_model
        if 'debug' not in result:
            result['debug'] = {}
        return StockScanResponse(**result)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error scanning stocks: {e}")
        raise HTTPException(status_code=500, detail="Error scanning stocks")

@api_router.post("/discover-stocks", response_model=DiscoverStocksResponse)
async def discover_stocks(req: DiscoverStocksRequest):
    """Discover tickers from the web (Bing News) and scan them for the setup.

    Enhancement: If Bing is unavailable or returns no items, fall back to Nasdaq Market Activity
    (most active, top gainers/losers, retail top 5). This ensures the News page can still surface
    fresh tickers and a source link without external API keys.
    """
    try:
        items = []
        srcs: list[Source] = []
        tickers: list[str] = []
        bing_err = None
        # Try Bing first (if configured)
        try:
            items = await news_search.bing_news_search(req.query)
            tks, src_pairs = news_search.extract_tickers(items)
            tickers = tks
            srcs = [Source(title=s['title'], url=s['url']) for s in src_pairs[:10]]
        except Exception as e:
            bing_err = e
        # Fallback to Nasdaq Market Activity when Bing unavailable or yielded no tickers
        if not tickers:
            try:
                act = await nasdaq_activity()
                seen = set()
                for seq in (act.most_active, act.top_gainers, act.top_losers, act.retail_top5):
                    for it in (seq or []):
                        if it.ticker and it.ticker not in seen:
                            seen.add(it.ticker)
                            tickers.append(it.ticker)
                # Add a canonical source entry for transparency
                srcs.append(Source(title='Nasdaq Market Activity', url='https://www.nasdaq.com/market-activity'))
            except Exception:
                # If even fallback fails and Bing had an explicit error, surface it
                if bing_err:
                    raise HTTPException(status_code=400, detail={"error": str(bing_err), "hint": "Set BING_API_KEY env var."})
        if not tickers:
            # No sources; return empty but not an error
            return DiscoverStocksResponse(query=req.query, picks=[], sources=srcs)
        params = scanner.ScanParams(
            price_min=req.price_min or 10.0,
            price_max=req.price_max or 100.0,
            rsi_min=req.rsi_min or 50.0,
            rsi_max=req.rsi_max or 70.0,
            vol_factor_min=req.vol_factor_min or 1.2,
            breakout_lookback=req.breakout_lookback or 20,
            min_avg_volume=req.min_avg_volume or 500_000,
            top_n=req.top_n or 3,
            min_range_pct=req.min_range_pct or 0.05,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        scan = await scanner.scan_universe(tickers, params)
        picks = [StockPick(**p) for p in scan.get('picks', [])]
        # Merge any earlier discovered sources; de-dup by URL
        all_srcs: list[Source] = []
        seen_urls = set()
        for s in srcs:
            if s.url and s.url not in seen_urls:
                seen_urls.add(s.url)
                all_srcs.append(s)
        return DiscoverStocksResponse(query=req.query, picks=picks, sources=all_srcs)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error discovering stocks: {e}")
        raise HTTPException(status_code=500, detail="Error discovering stocks")

def _setup_sources_for(ticker: str) -> List[Source]:
    base = ticker.upper()
    return [
        Source(title=f"Chart overview for {base} (StockCharts)", url=f"https://stockcharts.com/h-sc/ui?s={base}"),
        Source(title=f"Yahoo Finance {base}", url=f"https://finance.yahoo.com/quote/{base}"),
        Source(title=f"Finviz {base}", url=f"https://finviz.com/quote.ashx?t={base}"),
    Source(title=f"ChartMill {base}", url=f"https://www.chartmill.com/stock/quote/{base}"),
    Source(title=f"StockInvest {base}", url=f"https://stockinvest.us/technical-analysis/{base}"),
    ]

def _format_breakout_setup(p: dict) -> str:
    price = p.get('last_price')
    rsi = p.get('rsi14')
    vol = p.get('volume')
    avgv = p.get('avg_volume_20')
    bo = p.get('breakout_level')
    atr = p.get('atr14')
    sma20 = p.get('sma20')
    sma50 = p.get('sma50')
    # Use provided plan levels if present (computed upstream)
    entry_low = p.get('entry_low')
    entry_high = p.get('entry_high')
    stop = p.get('stop_loss')
    t1 = p.get('target1')
    t2 = p.get('target2')
    rr1 = p.get('rr1')
    rr2 = p.get('rr2')

    parts = []
    if bo and price:
        parts.append(f"Broke above {bo:.2f} with price now ${price:.2f}.")
    if vol and avgv:
        parts.append(f"Today volume {vol:,} vs Avg20 {avgv:,} (surge {(vol/max(1,avgv)):.2f}×).")
    if rsi:
        parts.append(f"RSI14 {rsi:.1f} (50–70 constructive).")
    if sma20 and sma50 and price:
        trend = "above" if price > max(sma20, sma50) else "below"
        parts.append(f"Trend {trend} 20/50-DMA (SMA20 {sma20:.2f}, SMA50 {sma50:.2f}).")
    if atr:
        parts.append(f"ATR14 {atr:.2f} to size risk;")
    # Extra indicators
    rng = p.get('range_pct')
    if rng is not None:
        parts.append(f"Daily range {(rng*100):.1f}% (intraday opportunity).")
    gap = p.get('gap_pct')
    if gap is not None and abs(gap) >= 0.03:
        parts.append(f"Gap {(gap*100):.1f}% vs prior close (news/earnings catalyst).")
    macd = p.get('macd'); macds = p.get('macd_signal')
    if macd is not None and macds is not None:
        cross = "bullish" if macd > macds else "bearish"
        parts.append(f"MACD {cross} vs signal.")
    if entry_low and entry_high and stop and t1 and t2:
        parts.append(
            f"Plan: entry ${entry_low:.2f}–${entry_high:.2f}, stop ${stop:.2f}, targets ${t1:.2f}/${t2:.2f}."
            + (f" R:R ≈ {rr1:.1f}/{rr2:.1f}." if rr1 and rr2 else "")
        )
    return " ".join(parts)

# --------------------
# Levels and Admin endpoints (moved earlier to ensure registration)
# --------------------

 

class LevelsRequest(BaseModel):
    ticker: str
    use_intraday: Optional[bool] = None

class LevelsResponse(BaseModel):
    ticker: str
    last_price: float
    as_of: Optional[str] = None
    data_mode: Optional[str] = None
    breakout_level: Optional[float] = None
    atr14: Optional[float] = None
    rsi14: Optional[float] = None
    sma20: Optional[float] = None
    sma50: Optional[float] = None
    prev_high: Optional[float] = None
    prev_low: Optional[float] = None
    prev_close: Optional[float] = None
    pivot_p: Optional[float] = None
    pivot_r1: Optional[float] = None
    pivot_r2: Optional[float] = None
    pivot_s1: Optional[float] = None
    pivot_s2: Optional[float] = None
    swing_low_10: Optional[float] = None

@api_router.post("/levels", response_model=LevelsResponse)
async def get_levels(req: LevelsRequest):
    """Return raw technical levels for a single ticker for debugging alignment issues."""
    try:
        t = req.ticker.strip().upper()
        if not t or not re.fullmatch(r"[A-Z][A-Z0-9\.-]{0,6}", t):
            raise HTTPException(status_code=400, detail="Invalid ticker")
        params = scanner.ScanParams(
            price_min=0.0,
            price_max=1e9,
            rsi_min=0.0,
            rsi_max=100.0,
            vol_factor_min=0.0,
            breakout_lookback=20,
            min_avg_volume=0,
            top_n=1,
            min_range_pct=0.0,
            require_breakout=False,
            require_vol_surge=False,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        res = await scanner.scan_universe([t], params)
        picks = res.get('picks') or []
        if not picks:
            raise HTTPException(status_code=404, detail="No data for ticker")
        p = picks[0]
        return LevelsResponse(
            ticker=t,
            last_price=p.get('last_price'),
            as_of=p.get('as_of'),
            data_mode=p.get('data_mode'),
            breakout_level=p.get('breakout_level'),
            atr14=p.get('atr14'),
            rsi14=p.get('rsi14'),
            sma20=p.get('sma20'),
            sma50=p.get('sma50'),
            prev_high=p.get('prev_high'),
            prev_low=p.get('prev_low'),
            prev_close=p.get('prev_close'),
            pivot_p=p.get('pivot_p'),
            pivot_r1=p.get('pivot_r1'),
            pivot_r2=p.get('pivot_r2'),
            pivot_s1=p.get('pivot_s1'),
            pivot_s2=p.get('pivot_s2'),
            swing_low_10=p.get('swing_low_10'),
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting levels: {e}")
        raise HTTPException(status_code=500, detail="Error getting levels")

class LLMUpdateRequest(BaseModel):
    provider: str  # 'openai' | 'mock'
    model: Optional[str] = None

@admin_router.post("/llm")
async def update_llm(req: LLMUpdateRequest):
    """Switch the LLM provider/model at runtime. Returns current status."""
    global llm
    try:
        prov = req.provider.lower()
        if prov == 'mock':
            llm = MockLLM()
        elif prov == 'openai':
            key = settings.openai_api_key
            if not key:
                raise HTTPException(status_code=400, detail="OPENAI_API_KEY not configured")
            model = req.model or settings.openai_model
            llm = OpenAILLM(api_key=key, model=model)
        else:
            raise HTTPException(status_code=400, detail="provider must be 'openai' or 'mock'")
        return {"provider": type(llm).__name__, "model": getattr(llm, 'model', None)}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update LLM: {e}")
        raise HTTPException(status_code=500, detail="Failed to update LLM")

class WeightsUpdateRequest(BaseModel):
    weights: dict

@admin_router.get("/weights")
async def get_weights():
    """Return current ranking weights used by the scanner."""
    try:
        return {"weights": scanner.get_weights()}
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to retrieve weights")

@admin_router.post("/weights")
async def update_weights(req: WeightsUpdateRequest):
    """Update ranking weights (partial or full). Unknown keys ignored."""
    try:
        if not isinstance(req.weights, dict):
            raise HTTPException(status_code=400, detail="weights must be an object")
        updated = scanner.update_weights(req.weights)
        return {"weights": updated}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to update weights")

# ---------------- Alerts feature (moved earlier so routes register before include_router) ----------------
from dataclasses import dataclass

@dataclass
class Alert:
    id: str
    symbol: str
    type: str  # price_cross | pct_change | atr_move
    params: dict
    created_at: datetime
    triggered_at: datetime | None = None
    last_value: float | None = None

ALERTS: dict[str, Alert] = {}

class CreateAlertRequest(BaseModel):
    symbol: str
    type: str
    params: dict

class AlertResponse(BaseModel):
    id: str
    symbol: str
    type: str
    params: dict
    created_at: datetime
    triggered_at: datetime | None
    last_value: float | None

    @staticmethod
    def from_alert(a: Alert):
        return AlertResponse(id=a.id, symbol=a.symbol, type=a.type, params=a.params, created_at=a.created_at, triggered_at=a.triggered_at, last_value=a.last_value)

PRICE_TYPES = { 'price_cross', 'pct_change', 'atr_move' }

def evaluate_alerts():  # unified evaluation
    if not ALERTS:
        return
    rows = { r['ticker']: r for r in STOCK_SERVICE.list_state() }
    # We may need ATR; attempt to fetch from internal data
    for a in ALERTS.values():
        sym = a.symbol
        row = rows.get(sym)
        if not row:
            continue
        price = row.get('last_close')
        if price is None:
            continue
        a.last_value = price
        if a.triggered_at:
            continue  # already triggered
        p = a.params or {}
        now = datetime.utcnow()
        try:
            if a.type == 'price_cross':
                target = float(p.get('target'))
                direction = p.get('direction', 'above')
                if direction == 'above' and price >= target:
                    a.triggered_at = now
                elif direction == 'below' and price <= target:
                    a.triggered_at = now
            elif a.type == 'pct_change':
                base = float(p.get('base'))
                pct = float(p.get('pct'))
                if base != 0:
                    change = abs((price - base) / base)
                    if change >= pct:
                        a.triggered_at = now
            elif a.type == 'atr_move':
                base = float(p.get('base'))
                atr_mult = float(p.get('atr_mult'))
                # Retrieve ATR14 from data if available
                df = STOCK_SERVICE.data.get(sym)
                atr_val = None
                if df is not None and not df.empty and 'ATR14' in df.columns:
                    atr_val = float(df['ATR14'].iloc[-1])
                if atr_val and atr_val > 0:
                    move = (price - base) / atr_val
                    direction = p.get('direction', 'up')
                    if direction == 'up' and move >= atr_mult:
                        a.triggered_at = now
                    elif direction == 'down' and (-move) >= atr_mult:
                        a.triggered_at = now
        except Exception:
            continue

@api_router.post('/stock/alerts')
async def create_alert(req: CreateAlertRequest):
    sym = req.symbol.upper()
    if req.condition not in ('price_above','price_below','rsi_over','rsi_under'):
        raise HTTPException(status_code=400, detail='invalid condition')
    rec = {
        'id': 0,  # placeholder until DB insert assigns
        'symbol': sym,
        'condition': req.condition,
        'value': float(req.value),
        'note': req.note,
        'created_at': datetime.utcnow().isoformat()+'Z',
        'triggered_at': None
    }
    _alerts_db_insert(rec)
    _ALERTS.append(rec)
    return AlertResponse.from_alert(alert)

@api_router.get('/stock/alerts')
async def list_alerts(include_inactive: bool = True):
    rows = _ALERTS if include_inactive else [a for a in _ALERTS if not a['triggered_at']]
    return {'alerts': rows}

@api_router.delete('/stock/alerts/{alert_id}')
async def delete_alert(alert_id: int):
    found = None
    for a in list(_ALERTS):
        if a.get('id') == alert_id:
            found = a; break
    if not found:
        raise HTTPException(status_code=404, detail='Alert not found')
    try:
        import sqlite3
        with sqlite3.connect(_alerts_db_path()) as conn:
            cur = conn.cursor()
            cur.execute('DELETE FROM stock_alerts WHERE id=?', (alert_id,))
            conn.commit()
    except Exception as e:
        logger.warning(f'Failed DB delete alert {alert_id}: {e}')
    try:
        _ALERTS.remove(found)
    except Exception:
        pass
    return {'deleted': True, 'id': alert_id}

class AlertEdit(_AlertBM):
    condition: str | None = None
    value: float | None = None
    note: str | None = None

@api_router.patch('/stock/alerts/{alert_id}')
async def edit_alert(alert_id: int, patch: AlertEdit):
    # locate alert
    target = None
    for a in _ALERTS:
        if a.get('id') == alert_id:
            target = a; break
    if not target:
        raise HTTPException(status_code=404, detail='alert not found')
    updates: dict = {}
    if patch.condition is not None:
        if patch.condition not in ('price_above','price_below','rsi_over','rsi_under'):
            raise HTTPException(status_code=400, detail='invalid condition')
        target['condition'] = patch.condition; updates['condition'] = patch.condition
    if patch.value is not None:
        target['value'] = patch.value; updates['value'] = patch.value
    if patch.note is not None:
        target['note'] = patch.note; updates['note'] = patch.note
    if updates:
        _alerts_db_update(alert_id, updates)
    return {'updated': True, 'alert': target, 'fields': list(updates.keys())}

@api_router.get('/stock/alerts/poll')
async def poll_alerts():
    triggered = []
    for a in _ALERTS:
        if a['triggered_at']:
            continue
        if _evaluate_alert(a):
            ts = datetime.utcnow().isoformat()+'Z'
            a['triggered_at'] = ts
            triggered.append(a)
            if a.get('id'):
                _alerts_db_mark_triggered(a['id'], ts)
    return {'triggered': triggered, 'active': [x for x in _ALERTS if not x['triggered_at']]}

@api_router.websocket('/stock/alerts/ws')
async def alerts_ws(ws: WebSocket):  # pragma: no cover
    await ws.accept()
    _ALERT_WS_CONNECTIONS.append(ws)
    try:
        await ws.send_json({'type':'alerts.init','active':[a for a in _ALERTS if not a['triggered_at']]})
        while True:
            # No client messages required; keep connection alive
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        try:
            _ALERT_WS_CONNECTIONS.remove(ws)
        except Exception:
            pass

@api_router.get('/stock/backtest/{symbol}')
async def stock_backtest(symbol: str):
    return run_stock_backtest(symbol)

class StockIngestRequest(BaseModel):
    picks: List[dict]

@api_router.post('/stock/ingest_scan')
async def stock_ingest_scan(req: StockIngestRequest):
    # Allow passing the picks array from FIN-C scan or narrative setups to seed last_close/rsi/atr
    if not isinstance(req.picks, list) or not req.picks:
        raise HTTPException(status_code=400, detail='picks list required')
    STOCK_SERVICE.ingest_scan_snapshot(req.picks)
    return {'ingested': len(req.picks)}

@api_router.post("/search", response_model=SearchResponse)
async def search(request: SearchRequest, background_tasks: BackgroundTasks):
    """Perform AI-powered search"""
    try:
        # Create or get session
        session_id = request.session_id or str(uuid.uuid4())
        
        # Get conversation history for context
        conversation_history = []
        if request.session_id:
            if USE_IN_MEMORY:
                session_doc = in_memory_sessions.get(request.session_id)
                if session_doc:
                    conversation_history = [
                        f"Q: {search['question']}\nA: {search['answer'][:200]}..."
                        for search in session_doc.get('searches', [])[-3:]
                    ]
            else:
                session_doc = await db.sessions.find_one({"id": request.session_id})
                if session_doc:
                    conversation_history = [
                        f"Q: {search['question']}\nA: {search['answer'][:200]}..." 
                        for search in session_doc.get('searches', [])[-3:]  # Last 3 exchanges
                    ]
        
        # Optional per-request override of provider/model
        global llm
        old_llm = llm
        if request.llm_provider or request.model:
            try:
                if request.llm_provider and request.llm_provider.lower() == 'mock':
                    llm = MockLLM()
                elif request.llm_provider and request.llm_provider.lower() == 'openai':
                    key = settings.openai_api_key
                    model = request.model or settings.openai_model
                    if not key:
                        raise ValueError("OPENAI_API_KEY is not set")
                    llm = OpenAILLM(api_key=key, model=model)
                elif request.model:
                    # Change only the model for current provider if supported
                    if hasattr(llm, 'set_model'):
                        llm.set_model(request.model)  # type: ignore
            except Exception as _e:
                logger.warning(f"Per-request LLM override failed: {_e}; using existing provider")
        # Perform AI search
        search_response = await perform_ai_search(request.query, session_id, conversation_history)
        # Restore provider after request-specific override
        llm = old_llm
        
        # Optionally summarize sources by fetching content and using OpenAI
        if request.summarize_sources:
            try:
                search_response.sources = await enrich_sources_with_summaries(
                    search_response.sources,
                    request.query
                )
                # Aggregate a combined sources summary
                search_response.sources_summary = await aggregate_sources_summary(
                    search_response.sources,
                    request.query,
                )
            except Exception:
                logger.warning("Source summarization failed; continuing without summaries.")
        
        # Save search result in background
        background_tasks.add_task(save_search_result, search_response, session_id)
        
        return search_response
        
    except Exception as e:
        logger.error(f"Error in search endpoint: {str(e)}")
        raise HTTPException(status_code=500, detail="Internal server error during search")

@api_router.post("/scan-stocks", response_model=StockScanResponse)
async def scan_stocks(req: StockScanRequest):
    """Scan a list of tickers for breakout, RSI, and volume criteria."""
    try:
        # Validate tickers: user sometimes pastes long natural-language text
        valid = []
        for t in req.tickers:
            s = t.strip().upper()
            if not s:
                continue
            # Accept common US ticker patterns up to 7 chars, letters/digits/.-
            if re.fullmatch(r"[A-Z][A-Z0-9\.\-]{0,6}", s):
                valid.append(s)
        if not valid:
            raise HTTPException(status_code=400, detail={
                "error": "No valid tickers found. Enter symbols like AAPL MSFT NVDA (space-separated).",
                "hint": "Use the 'Discover from web' box for natural-language screening, or paste a short list of symbols."
            })
        # Large lists: chunk to avoid overwhelming data source
        if len(valid) > settings.scan_max_tickers:
            raise HTTPException(status_code=400, detail={
                "error": f"Too many symbols (max {settings.scan_max_tickers}).",
                "hint": "Reduce the list or increase SCAN_MAX_TICKERS server setting."
            })
        # Inclusive defaults for quick scanner
        params = scanner.ScanParams(
            price_min=req.price_min if req.price_min is not None else 5.0,
            price_max=req.price_max if req.price_max is not None else 500.0,
            rsi_min=req.rsi_min if req.rsi_min is not None else 40.0,
            rsi_max=req.rsi_max if req.rsi_max is not None else 70.0,
            vol_factor_min=req.vol_factor_min if req.vol_factor_min is not None else 1.0,
            breakout_lookback=req.breakout_lookback if req.breakout_lookback is not None else 20,
            min_avg_volume=req.min_avg_volume if req.min_avg_volume is not None else 200_000,
            top_n=req.top_n if req.top_n is not None else 3,
            min_range_pct=req.min_range_pct if req.min_range_pct is not None else 0.04,
            require_breakout=False,
            require_vol_surge=False,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        if len(valid) <= settings.scan_batch_size:
            result = await scanner.scan_universe(valid, params)
        else:
            # Chunk and aggregate
            agg_picks = []
            for i in range(0, len(valid), settings.scan_batch_size):
                chunk = valid[i:i+settings.scan_batch_size]
                r = await scanner.scan_universe(chunk, params)
                if isinstance(r, dict) and r.get('picks'):
                    agg_picks.extend(r['picks'])
            # Sort and trim
            agg_picks.sort(key=lambda x: (x['volume'] / max(1, x['avg_volume_20'] or 1)), reverse=True)
            result = {"count": min(len(agg_picks), params.top_n), "picks": agg_picks[: params.top_n]}

        # If nothing matched, relax constraints and retry once so UI shows something actionable
        if not result.get('picks'):
            relaxed = scanner.ScanParams(
                price_min=min(5.0, params.price_min or 5.0),
                price_max=max(1000.0, params.price_max or 1000.0),
                rsi_min=35.0,
                rsi_max=85.0,
                vol_factor_min=0.8,
                breakout_lookback=10,
                min_avg_volume=max(150_000, params.min_avg_volume or 150_000),
                top_n=max(5, params.top_n or 5),
                period=params.period,
                interval=params.interval,
                min_range_pct=min(0.03, params.min_range_pct or 0.05),
                require_breakout=False,
                require_vol_surge=False,
                use_intraday=getattr(params, 'use_intraday', False),
            )
            if len(valid) <= settings.scan_batch_size:
                result = await scanner.scan_universe(valid, relaxed)
            else:
                agg_picks = []
                for i in range(0, len(valid), settings.scan_batch_size):
                    chunk = valid[i:i+settings.scan_batch_size]
                    r = await scanner.scan_universe(chunk, relaxed)
                    if isinstance(r, dict) and r.get('picks'):
                        agg_picks.extend(r['picks'])
                agg_picks.sort(key=lambda x: (x['volume'] / max(1, x['avg_volume_20'] or 1)), reverse=True)
                result = {"count": min(len(agg_picks), relaxed.top_n), "picks": agg_picks[: relaxed.top_n]}
        if 'error' in result:
            raise HTTPException(status_code=400, detail=result)
        # Ensure debug field is always present to satisfy response_model
        if 'debug' not in result:
            result['debug'] = {}
        return StockScanResponse(**result)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error scanning stocks: {e}")
        raise HTTPException(status_code=500, detail="Error scanning stocks")

@api_router.post("/discover-stocks", response_model=DiscoverStocksResponse)
async def discover_stocks(req: DiscoverStocksRequest):
    """Discover tickers from the web (Bing News) and scan them for the setup.

    Enhancement: If Bing is unavailable or returns no items, fall back to Nasdaq Market Activity
    (most active, top gainers/losers, retail top 5). This ensures the News page can still surface
    fresh tickers and a source link without external API keys.
    """
    try:
        items = []
        srcs: list[Source] = []
        tickers: list[str] = []
        bing_err = None
        # Try Bing first (if configured)
        try:
            items = await news_search.bing_news_search(req.query)
            tks, src_pairs = news_search.extract_tickers(items)
            tickers = tks
            srcs = [Source(title=s['title'], url=s['url']) for s in src_pairs[:10]]
        except Exception as e:
            bing_err = e
        # Fallback to Nasdaq Market Activity when Bing unavailable or yielded no tickers
        if not tickers:
            try:
                act = await nasdaq_activity()
                seen = set()
                for seq in (act.most_active, act.top_gainers, act.top_losers, act.retail_top5):
                    for it in (seq or []):
                        if it.ticker and it.ticker not in seen:
                            seen.add(it.ticker)
                            tickers.append(it.ticker)
                # Add a canonical source entry for transparency
                srcs.append(Source(title='Nasdaq Market Activity', url='https://www.nasdaq.com/market-activity'))
            except Exception:
                # If even fallback fails and Bing had an explicit error, surface it
                if bing_err:
                    raise HTTPException(status_code=400, detail={"error": str(bing_err), "hint": "Set BING_API_KEY env var."})
        if not tickers:
            # No sources; return empty but not an error
            return DiscoverStocksResponse(query=req.query, picks=[], sources=srcs)
        params = scanner.ScanParams(
            price_min=req.price_min or 10.0,
            price_max=req.price_max or 100.0,
            rsi_min=req.rsi_min or 50.0,
            rsi_max=req.rsi_max or 70.0,
            vol_factor_min=req.vol_factor_min or 1.2,
            breakout_lookback=req.breakout_lookback or 20,
            min_avg_volume=req.min_avg_volume or 500_000,
            top_n=req.top_n or 3,
            min_range_pct=req.min_range_pct or 0.05,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        scan = await scanner.scan_universe(tickers, params)
        picks = [StockPick(**p) for p in scan.get('picks', [])]
        # Merge any earlier discovered sources; de-dup by URL
        all_srcs: list[Source] = []
        seen_urls = set()
        for s in srcs:
            if s.url and s.url not in seen_urls:
                seen_urls.add(s.url)
                all_srcs.append(s)
        return DiscoverStocksResponse(query=req.query, picks=picks, sources=all_srcs)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error discovering stocks: {e}")
        raise HTTPException(status_code=500, detail="Error discovering stocks")

def _setup_sources_for(ticker: str) -> List[Source]:
    base = ticker.upper()
    return [
        Source(title=f"Chart overview for {base} (StockCharts)", url=f"https://stockcharts.com/h-sc/ui?s={base}"),
        Source(title=f"Yahoo Finance {base}", url=f"https://finance.yahoo.com/quote/{base}"),
        Source(title=f"Finviz {base}", url=f"https://finviz.com/quote.ashx?t={base}"),
    Source(title=f"ChartMill {base}", url=f"https://www.chartmill.com/stock/quote/{base}"),
    Source(title=f"StockInvest {base}", url=f"https://stockinvest.us/technical-analysis/{base}"),
    ]

def _format_breakout_setup(p: dict) -> str:
    price = p.get('last_price')
    rsi = p.get('rsi14')
    vol = p.get('volume')
    avgv = p.get('avg_volume_20')
    bo = p.get('breakout_level')
    atr = p.get('atr14')
    sma20 = p.get('sma20')
    sma50 = p.get('sma50')
    # Use provided plan levels if present (computed upstream)
    entry_low = p.get('entry_low')
    entry_high = p.get('entry_high')
    stop = p.get('stop_loss')
    t1 = p.get('target1')
    t2 = p.get('target2')
    rr1 = p.get('rr1')
    rr2 = p.get('rr2')

    parts = []
    if bo and price:
        parts.append(f"Broke above {bo:.2f} with price now ${price:.2f}.")
    if vol and avgv:
        parts.append(f"Today volume {vol:,} vs Avg20 {avgv:,} (surge {(vol/max(1,avgv)):.2f}×).")
    if rsi:
        parts.append(f"RSI14 {rsi:.1f} (50–70 constructive).")
    if sma20 and sma50 and price:
        trend = "above" if price > max(sma20, sma50) else "below"
        parts.append(f"Trend {trend} 20/50-DMA (SMA20 {sma20:.2f}, SMA50 {sma50:.2f}).")
    if atr:
        parts.append(f"ATR14 {atr:.2f} to size risk;")
    # Extra indicators
    rng = p.get('range_pct')
    if rng is not None:
        parts.append(f"Daily range {(rng*100):.1f}% (intraday opportunity).")
    gap = p.get('gap_pct')
    if gap is not None and abs(gap) >= 0.03:
        parts.append(f"Gap {(gap*100):.1f}% vs prior close (news/earnings catalyst).")
    macd = p.get('macd'); macds = p.get('macd_signal')
    if macd is not None and macds is not None:
        cross = "bullish" if macd > macds else "bearish"
        parts.append(f"MACD {cross} vs signal.")
    if entry_low and entry_high and stop and t1 and t2:
        parts.append(
            f"Plan: entry ${entry_low:.2f}–${entry_high:.2f}, stop ${stop:.2f}, targets ${t1:.2f}/${t2:.2f}."
            + (f" R:R ≈ {rr1:.1f}/{rr2:.1f}." if rr1 and rr2 else "")
        )
    return " ".join(parts)

# --------------------
# Levels and Admin endpoints (moved earlier to ensure registration)
# --------------------

 

class LevelsRequest(BaseModel):
    ticker: str
    use_intraday: Optional[bool] = None

class LevelsResponse(BaseModel):
    ticker: str
    last_price: float
    as_of: Optional[str] = None
    data_mode: Optional[str] = None
    breakout_level: Optional[float] = None
    atr14: Optional[float] = None
    rsi14: Optional[float] = None
    sma20: Optional[float] = None
    sma50: Optional[float] = None
    prev_high: Optional[float] = None
    prev_low: Optional[float] = None
    prev_close: Optional[float] = None
    pivot_p: Optional[float] = None
    pivot_r1: Optional[float] = None
    pivot_r2: Optional[float] = None
    pivot_s1: Optional[float] = None
    pivot_s2: Optional[float] = None
    swing_low_10: Optional[float] = None

@api_router.post("/levels", response_model=LevelsResponse)
async def get_levels(req: LevelsRequest):
    """Return raw technical levels for a single ticker for debugging alignment issues."""
    try:
        t = req.ticker.strip().upper()
        if not t or not re.fullmatch(r"[A-Z][A-Z0-9\.-]{0,6}", t):
            raise HTTPException(status_code=400, detail="Invalid ticker")
        params = scanner.ScanParams(
            price_min=0.0,
            price_max=1e9,
            rsi_min=0.0,
            rsi_max=100.0,
            vol_factor_min=0.0,
            breakout_lookback=20,
            min_avg_volume=0,
            top_n=1,
            min_range_pct=0.0,
            require_breakout=False,
            require_vol_surge=False,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        res = await scanner.scan_universe([t], params)
        picks = res.get('picks') or []
        if not picks:
            raise HTTPException(status_code=404, detail="No data for ticker")
        p = picks[0]
        return LevelsResponse(
            ticker=t,
            last_price=p.get('last_price'),
            as_of=p.get('as_of'),
            data_mode=p.get('data_mode'),
            breakout_level=p.get('breakout_level'),
            atr14=p.get('atr14'),
            rsi14=p.get('rsi14'),
            sma20=p.get('sma20'),
            sma50=p.get('sma50'),
            prev_high=p.get('prev_high'),
            prev_low=p.get('prev_low'),
            prev_close=p.get('prev_close'),
            pivot_p=p.get('pivot_p'),
            pivot_r1=p.get('pivot_r1'),
            pivot_r2=p.get('pivot_r2'),
            pivot_s1=p.get('pivot_s1'),
            pivot_s2=p.get('pivot_s2'),
            swing_low_10=p.get('swing_low_10'),
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting levels: {e}")
        raise HTTPException(status_code=500, detail="Error getting levels")

class LLMUpdateRequest(BaseModel):
    provider: str  # 'openai' | 'mock'
    model: Optional[str] = None

@admin_router.post("/llm")
async def update_llm(req: LLMUpdateRequest):
    """Switch the LLM provider/model at runtime. Returns current status."""
    global llm
    try:
        prov = req.provider.lower()
        if prov == 'mock':
            llm = MockLLM()
        elif prov == 'openai':
            key = settings.openai_api_key
            if not key:
                raise HTTPException(status_code=400, detail="OPENAI_API_KEY not configured")
            model = req.model or settings.openai_model
            llm = OpenAILLM(api_key=key, model=model)
        else:
            raise HTTPException(status_code=400, detail="provider must be 'openai' or 'mock'")
        return {"provider": type(llm).__name__, "model": getattr(llm, 'model', None)}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update LLM: {e}")
        raise HTTPException(status_code=500, detail="Failed to update LLM")

class WeightsUpdateRequest(BaseModel):
    weights: dict

@admin_router.get("/weights")
async def get_weights():
    """Return current ranking weights used by the scanner."""
    try:
        return {"weights": scanner.get_weights()}
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to retrieve weights")

@admin_router.post("/weights")
async def update_weights(req: WeightsUpdateRequest):
    """Update ranking weights (partial or full). Unknown keys ignored."""
    try:
        if not isinstance(req.weights, dict):
            raise HTTPException(status_code=400, detail="weights must be an object")
        updated = scanner.update_weights(req.weights)
        return {"weights": updated}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to update weights")

# ---------------- Alerts feature (moved earlier so routes register before include_router) ----------------
from dataclasses import dataclass

@dataclass
class Alert:
    id: str
    symbol: str
    type: str  # price_cross | pct_change | atr_move
    params: dict
    created_at: datetime
    triggered_at: datetime | None = None
    last_value: float | None = None

ALERTS: dict[str, Alert] = {}

class CreateAlertRequest(BaseModel):
    symbol: str
    type: str
    params: dict

class AlertResponse(BaseModel):
    id: str
    symbol: str
    type: str
    params: dict
    created_at: datetime
    triggered_at: datetime | None
    last_value: float | None

    @staticmethod
    def from_alert(a: Alert):
        return AlertResponse(id=a.id, symbol=a.symbol, type=a.type, params=a.params, created_at=a.created_at, triggered_at=a.triggered_at, last_value=a.last_value)

PRICE_TYPES = { 'price_cross', 'pct_change', 'atr_move' }

def evaluate_alerts():  # unified evaluation
    if not ALERTS:
        return
    rows = { r['ticker']: r for r in STOCK_SERVICE.list_state() }
    # We may need ATR; attempt to fetch from internal data
    for a in ALERTS.values():
        sym = a.symbol
        row = rows.get(sym)
        if not row:
            continue
        price = row.get('last_close')
        if price is None:
            continue
        a.last_value = price
        if a.triggered_at:
            continue  # already triggered
        p = a.params or {}
        now = datetime.utcnow()
        try:
            if a.type == 'price_cross':
                target = float(p.get('target'))
                direction = p.get('direction', 'above')
                if direction == 'above' and price >= target:
                    a.triggered_at = now
                elif direction == 'below' and price <= target:
                    a.triggered_at = now
            elif a.type == 'pct_change':
                base = float(p.get('base'))
                pct = float(p.get('pct'))
                if base != 0:
                    change = abs((price - base) / base)
                    if change >= pct:
                        a.triggered_at = now
            elif a.type == 'atr_move':
                base = float(p.get('base'))
                atr_mult = float(p.get('atr_mult'))
                # Retrieve ATR14 from data if available
                df = STOCK_SERVICE.data.get(sym)
                atr_val = None
                if df is not None and not df.empty and 'ATR14' in df.columns:
                    atr_val = float(df['ATR14'].iloc[-1])
                if atr_val and atr_val > 0:
                    move = (price - base) / atr_val
                    direction = p.get('direction', 'up')
                    if direction == 'up' and move >= atr_mult:
                        a.triggered_at = now
                    elif direction == 'down' and (-move) >= atr_mult:
                        a.triggered_at = now
        except Exception:
            continue

@api_router.post('/stock/alerts')
async def create_alert(req: CreateAlertRequest):
    sym = req.symbol.upper()
    if req.condition not in ('price_above','price_below','rsi_over','rsi_under'):
        raise HTTPException(status_code=400, detail='invalid condition')
    rec = {
        'id': 0,  # placeholder until DB insert assigns
        'symbol': sym,
        'condition': req.condition,
        'value': float(req.value),
        'note': req.note,
        'created_at': datetime.utcnow().isoformat()+'Z',
        'triggered_at': None
    }
    _alerts_db_insert(rec)
    _ALERTS.append(rec)
    return AlertResponse.from_alert(alert)

@api_router.get('/stock/alerts')
async def list_alerts(include_inactive: bool = True):
    rows = _ALERTS if include_inactive else [a for a in _ALERTS if not a['triggered_at']]
    return {'alerts': rows}

@api_router.delete('/stock/alerts/{alert_id}')
async def delete_alert(alert_id: int):
    found = None
    for a in list(_ALERTS):
        if a.get('id') == alert_id:
            found = a; break
    if not found:
        raise HTTPException(status_code=404, detail='Alert not found')
    try:
        import sqlite3
        with sqlite3.connect(_alerts_db_path()) as conn:
            cur = conn.cursor()
            cur.execute('DELETE FROM stock_alerts WHERE id=?', (alert_id,))
            conn.commit()
    except Exception as e:
        logger.warning(f'Failed DB delete alert {alert_id}: {e}')
    try:
        _ALERTS.remove(found)
    except Exception:
        pass
    return {'deleted': True, 'id': alert_id}

class AlertEdit(_AlertBM):
    condition: str | None = None
    value: float | None = None
    note: str | None = None

@api_router.patch('/stock/alerts/{alert_id}')
async def edit_alert(alert_id: int, patch: AlertEdit):
    # locate alert
    target = None
    for a in _ALERTS:
        if a.get('id') == alert_id:
            target = a; break
    if not target:
        raise HTTPException(status_code=404, detail='alert not found')
    updates: dict = {}
    if patch.condition is not None:
        if patch.condition not in ('price_above','price_below','rsi_over','rsi_under'):
            raise HTTPException(status_code=400, detail='invalid condition')
        target['condition'] = patch.condition; updates['condition'] = patch.condition
    if patch.value is not None:
        target['value'] = patch.value; updates['value'] = patch.value
    if patch.note is not None:
        target['note'] = patch.note; updates['note'] = patch.note
    if updates:
        _alerts_db_update(alert_id, updates)
    return {'updated': True, 'alert': target, 'fields': list(updates.keys())}

@api_router.get('/stock/alerts/poll')
async def poll_alerts():
    triggered = []
    for a in _ALERTS:
        if a['triggered_at']:
            continue
        if _evaluate_alert(a):
            ts = datetime.utcnow().isoformat()+'Z'
            a['triggered_at'] = ts
            triggered.append(a)
            if a.get('id'):
                _alerts_db_mark_triggered(a['id'], ts)
    return {'triggered': triggered, 'active': [x for x in _ALERTS if not x['triggered_at']]}

@api_router.websocket('/stock/alerts/ws')
async def alerts_ws(ws: WebSocket):  # pragma: no cover
    await ws.accept()
    _ALERT_WS_CONNECTIONS.append(ws)
    try:
        await ws.send_json({'type':'alerts.init','active':[a for a in _ALERTS if not a['triggered_at']]})
        while True:
            # No client messages required; keep connection alive
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        try:
            _ALERT_WS_CONNECTIONS.remove(ws)
        except Exception:
            pass

@api_router.get('/stock/backtest/{symbol}')
async def stock_backtest(symbol: str):
    return run_stock_backtest(symbol)

class StockIngestRequest(BaseModel):
    picks: List[dict]

@api_router.post('/stock/ingest_scan')
async def stock_ingest_scan(req: StockIngestRequest):
    # Allow passing the picks array from FIN-C scan or narrative setups to seed last_close/rsi/atr
    if not isinstance(req.picks, list) or not req.picks:
        raise HTTPException(status_code=400, detail='picks list required')
    STOCK_SERVICE.ingest_scan_snapshot(req.picks)
    return {'ingested': len(req.picks)}

@api_router.post("/search", response_model=SearchResponse)
async def search(request: SearchRequest, background_tasks: BackgroundTasks):
    """Perform AI-powered search"""
    try:
        # Create or get session
        session_id = request.session_id or str(uuid.uuid4())
        
        # Get conversation history for context
        conversation_history = []
        if request.session_id:
            if USE_IN_MEMORY:
                session_doc = in_memory_sessions.get(request.session_id)
                if session_doc:
                    conversation_history = [
                        f"Q: {search['question']}\nA: {search['answer'][:200]}..."
                        for search in session_doc.get('searches', [])[-3:]
                    ]
            else:
                session_doc = await db.sessions.find_one({"id": request.session_id})
                if session_doc:
                    conversation_history = [
                        f"Q: {search['question']}\nA: {search['answer'][:200]}..." 
                        for search in session_doc.get('searches', [])[-3:]  # Last 3 exchanges
                    ]
        
        # Optional per-request override of provider/model
        global llm
        old_llm = llm
        if request.llm_provider or request.model:
            try:
                if request.llm_provider and request.llm_provider.lower() == 'mock':
                    llm = MockLLM()
                elif request.llm_provider and request.llm_provider.lower() == 'openai':
                    key = settings.openai_api_key
                    model = request.model or settings.openai_model
                    if not key:
                        raise ValueError("OPENAI_API_KEY is not set")
                    llm = OpenAILLM(api_key=key, model=model)
                elif request.model:
                    # Change only the model for current provider if supported
                    if hasattr(llm, 'set_model'):
                        llm.set_model(request.model)  # type: ignore
            except Exception as _e:
                logger.warning(f"Per-request LLM override failed: {_e}; using existing provider")
        # Perform AI search
        search_response = await perform_ai_search(request.query, session_id, conversation_history)
        # Restore provider after request-specific override
        llm = old_llm
        
        # Optionally summarize sources by fetching content and using OpenAI
        if request.summarize_sources:
            try:
                search_response.sources = await enrich_sources_with_summaries(
                    search_response.sources,
                    request.query
                )
                # Aggregate a combined sources summary
                search_response.sources_summary = await aggregate_sources_summary(
                    search_response.sources,
                    request.query,
                )
            except Exception:
                logger.warning("Source summarization failed; continuing without summaries.")
        
        # Save search result in background
        background_tasks.add_task(save_search_result, search_response, session_id)
        
        return search_response
        
    except Exception as e:
        logger.error(f"Error in search endpoint: {str(e)}")
        raise HTTPException(status_code=500, detail="Internal server error during search")

@api_router.post("/scan-stocks", response_model=StockScanResponse)
async def scan_stocks(req: StockScanRequest):
    """Scan a list of tickers for breakout, RSI, and volume criteria."""
    try:
        # Validate tickers: user sometimes pastes long natural-language text
        valid = []
        for t in req.tickers:
            s = t.strip().upper()
            if not s:
                continue
            # Accept common US ticker patterns up to 7 chars, letters/digits/.-
            if re.fullmatch(r"[A-Z][A-Z0-9\.\-]{0,6}", s):
                valid.append(s)
        if not valid:
            raise HTTPException(status_code=400, detail={
                "error": "No valid tickers found. Enter symbols like AAPL MSFT NVDA (space-separated).",
                "hint": "Use the 'Discover from web' box for natural-language screening, or paste a short list of symbols."
            })
        # Large lists: chunk to avoid overwhelming data source
        if len(valid) > settings.scan_max_tickers:
            raise HTTPException(status_code=400, detail={
                "error": f"Too many symbols (max {settings.scan_max_tickers}).",
                "hint": "Reduce the list or increase SCAN_MAX_TICKERS server setting."
            })
        # Inclusive defaults for quick scanner
        params = scanner.ScanParams(
            price_min=req.price_min if req.price_min is not None else 5.0,
            price_max=req.price_max if req.price_max is not None else 500.0,
            rsi_min=req.rsi_min if req.rsi_min is not None else 40.0,
            rsi_max=req.rsi_max if req.rsi_max is not None else 70.0,
            vol_factor_min=req.vol_factor_min if req.vol_factor_min is not None else 1.0,
            breakout_lookback=req.breakout_lookback if req.breakout_lookback is not None else 20,
            min_avg_volume=req.min_avg_volume if req.min_avg_volume is not None else 200_000,
            top_n=req.top_n if req.top_n is not None else 3,
            min_range_pct=req.min_range_pct if req.min_range_pct is not None else 0.04,
            require_breakout=False,
            require_vol_surge=False,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        if len(valid) <= settings.scan_batch_size:
            result = await scanner.scan_universe(valid, params)
        else:
            # Chunk and aggregate
            agg_picks = []
            for i in range(0, len(valid), settings.scan_batch_size):
                chunk = valid[i:i+settings.scan_batch_size]
                r = await scanner.scan_universe(chunk, params)
                if isinstance(r, dict) and r.get('picks'):
                    agg_picks.extend(r['picks'])
            # Sort and trim
            agg_picks.sort(key=lambda x: (x['volume'] / max(1, x['avg_volume_20'] or 1)), reverse=True)
            result = {"count": min(len(agg_picks), params.top_n), "picks": agg_picks[: params.top_n]}

        # If nothing matched, relax constraints and retry once so UI shows something actionable
        if not result.get('picks'):
            relaxed = scanner.ScanParams(
                price_min=min(5.0, params.price_min or 5.0),
                price_max=max(1000.0, params.price_max or 1000.0),
                rsi_min=35.0,
                rsi_max=85.0,
                vol_factor_min=0.8,
                breakout_lookback=10,
                min_avg_volume=max(150_000, params.min_avg_volume or 150_000),
                top_n=max(5, params.top_n or 5),
                period=params.period,
                interval=params.interval,
                min_range_pct=min(0.03, params.min_range_pct or 0.05),
                require_breakout=False,
                require_vol_surge=False,
                use_intraday=getattr(params, 'use_intraday', False),
            )
            if len(valid) <= settings.scan_batch_size:
                result = await scanner.scan_universe(valid, relaxed)
            else:
                agg_picks = []
                for i in range(0, len(valid), settings.scan_batch_size):
                    chunk = valid[i:i+settings.scan_batch_size]
                    r = await scanner.scan_universe(chunk, relaxed)
                    if isinstance(r, dict) and r.get('picks'):
                        agg_picks.extend(r['picks'])
                agg_picks.sort(key=lambda x: (x['volume'] / max(1, x['avg_volume_20'] or 1)), reverse=True)
                result = {"count": min(len(agg_picks), relaxed.top_n), "picks": agg_picks[: relaxed.top_n]}
        if 'error' in result:
            raise HTTPException(status_code=400, detail=result)
        # Ensure debug field is always present to satisfy response_model
        if 'debug' not in result:
            result['debug'] = {}
        return StockScanResponse(**result)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error scanning stocks: {e}")
        raise HTTPException(status_code=500, detail="Error scanning stocks")

@api_router.post("/discover-stocks", response_model=DiscoverStocksResponse)
async def discover_stocks(req: DiscoverStocksRequest):
    """Discover tickers from the web (Bing News) and scan them for the setup.

    Enhancement: If Bing is unavailable or returns no items, fall back to Nasdaq Market Activity
    (most active, top gainers/losers, retail top 5). This ensures the News page can still surface
    fresh tickers and a source link without external API keys.
    """
    try:
        items = []
        srcs: list[Source] = []
        tickers: list[str] = []
        bing_err = None
        # Try Bing first (if configured)
        try:
            items = await news_search.bing_news_search(req.query)
            tks, src_pairs = news_search.extract_tickers(items)
            tickers = tks
            srcs = [Source(title=s['title'], url=s['url']) for s in src_pairs[:10]]
        except Exception as e:
            bing_err = e
        # Fallback to Nasdaq Market Activity when Bing unavailable or yielded no tickers
        if not tickers:
            try:
                act = await nasdaq_activity()
                seen = set()
                for seq in (act.most_active, act.top_gainers, act.top_losers, act.retail_top5):
                    for it in (seq or []):
                        if it.ticker and it.ticker not in seen:
                            seen.add(it.ticker)
                            tickers.append(it.ticker)
                # Add a canonical source entry for transparency
                srcs.append(Source(title='Nasdaq Market Activity', url='https://www.nasdaq.com/market-activity'))
            except Exception:
                # If even fallback fails and Bing had an explicit error, surface it
                if bing_err:
                    raise HTTPException(status_code=400, detail={"error": str(bing_err), "hint": "Set BING_API_KEY env var."})
        if not tickers:
            # No sources; return empty but not an error
            return DiscoverStocksResponse(query=req.query, picks=[], sources=srcs)
        params = scanner.ScanParams(
            price_min=req.price_min or 10.0,
            price_max=req.price_max or 100.0,
            rsi_min=req.rsi_min or 50.0,
            rsi_max=req.rsi_max or 70.0,
            vol_factor_min=req.vol_factor_min or 1.2,
            breakout_lookback=req.breakout_lookback or 20,
            min_avg_volume=req.min_avg_volume or 500_000,
            top_n=req.top_n or 3,
            min_range_pct=req.min_range_pct or 0.05,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        scan = await scanner.scan_universe(tickers, params)
        picks = [StockPick(**p) for p in scan.get('picks', [])]
        # Merge any earlier discovered sources; de-dup by URL
        all_srcs: list[Source] = []
        seen_urls = set()
        for s in srcs:
            if s.url and s.url not in seen_urls:
                seen_urls.add(s.url)
                all_srcs.append(s)
        return DiscoverStocksResponse(query=req.query, picks=picks, sources=all_srcs)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error discovering stocks: {e}")
        raise HTTPException(status_code=500, detail="Error discovering stocks")

def _setup_sources_for(ticker: str) -> List[Source]:
    base = ticker.upper()
    return [
        Source(title=f"Chart overview for {base} (StockCharts)", url=f"https://stockcharts.com/h-sc/ui?s={base}"),
        Source(title=f"Yahoo Finance {base}", url=f"https://finance.yahoo.com/quote/{base}"),
        Source(title=f"Finviz {base}", url=f"https://finviz.com/quote.ashx?t={base}"),
    Source(title=f"ChartMill {base}", url=f"https://www.chartmill.com/stock/quote/{base}"),
    Source(title=f"StockInvest {base}", url=f"https://stockinvest.us/technical-analysis/{base}"),
    ]

def _format_breakout_setup(p: dict) -> str:
    price = p.get('last_price')
    rsi = p.get('rsi14')
    vol = p.get('volume')
    avgv = p.get('avg_volume_20')
    bo = p.get('breakout_level')
    atr = p.get('atr14')
    sma20 = p.get('sma20')
    sma50 = p.get('sma50')
    # Use provided plan levels if present (computed upstream)
    entry_low = p.get('entry_low')
    entry_high = p.get('entry_high')
    stop = p.get('stop_loss')
    t1 = p.get('target1')
    t2 = p.get('target2')
    rr1 = p.get('rr1')
    rr2 = p.get('rr2')

    parts = []
    if bo and price:
        parts.append(f"Broke above {bo:.2f} with price now ${price:.2f}.")
    if vol and avgv:
        parts.append(f"Today volume {vol:,} vs Avg20 {avgv:,} (surge {(vol/max(1,avgv)):.2f}×).")
    if rsi:
        parts.append(f"RSI14 {rsi:.1f} (50–70 constructive).")
    if sma20 and sma50 and price:
        trend = "above" if price > max(sma20, sma50) else "below"
        parts.append(f"Trend {trend} 20/50-DMA (SMA20 {sma20:.2f}, SMA50 {sma50:.2f}).")
    if atr:
        parts.append(f"ATR14 {atr:.2f} to size risk;")
    # Extra indicators
    rng = p.get('range_pct')
    if rng is not None:
        parts.append(f"Daily range {(rng*100):.1f}% (intraday opportunity).")
    gap = p.get('gap_pct')
    if gap is not None and abs(gap) >= 0.03:
        parts.append(f"Gap {(gap*100):.1f}% vs prior close (news/earnings catalyst).")
    macd = p.get('macd'); macds = p.get('macd_signal')
    if macd is not None and macds is not None:
        cross = "bullish" if macd > macds else "bearish"
        parts.append(f"MACD {cross} vs signal.")
    if entry_low and entry_high and stop and t1 and t2:
        parts.append(
            f"Plan: entry ${entry_low:.2f}–${entry_high:.2f}, stop ${stop:.2f}, targets ${t1:.2f}/${t2:.2f}."
            + (f" R:R ≈ {rr1:.1f}/{rr2:.1f}." if rr1 and rr2 else "")
        )
    return " ".join(parts)

# --------------------
# Levels and Admin endpoints (moved earlier to ensure registration)
# --------------------

 

class LevelsRequest(BaseModel):
    ticker: str
    use_intraday: Optional[bool] = None

class LevelsResponse(BaseModel):
    ticker: str
    last_price: float
    as_of: Optional[str] = None
    data_mode: Optional[str] = None
    breakout_level: Optional[float] = None
    atr14: Optional[float] = None
    rsi14: Optional[float] = None
    sma20: Optional[float] = None
    sma50: Optional[float] = None
    prev_high: Optional[float] = None
    prev_low: Optional[float] = None
    prev_close: Optional[float] = None
    pivot_p: Optional[float] = None
    pivot_r1: Optional[float] = None
    pivot_r2: Optional[float] = None
    pivot_s1: Optional[float] = None
    pivot_s2: Optional[float] = None
    swing_low_10: Optional[float] = None

@api_router.post("/levels", response_model=LevelsResponse)
async def get_levels(req: LevelsRequest):
    """Return raw technical levels for a single ticker for debugging alignment issues."""
    try:
        t = req.ticker.strip().upper()
        if not t or not re.fullmatch(r"[A-Z][A-Z0-9\.-]{0,6}", t):
            raise HTTPException(status_code=400, detail="Invalid ticker")
        params = scanner.ScanParams(
            price_min=0.0,
            price_max=1e9,
            rsi_min=0.0,
            rsi_max=100.0,
            vol_factor_min=0.0,
            breakout_lookback=20,
            min_avg_volume=0,
            top_n=1,
            min_range_pct=0.0,
            require_breakout=False,
            require_vol_surge=False,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        res = await scanner.scan_universe([t], params)
        picks = res.get('picks') or []
        if not picks:
            raise HTTPException(status_code=404, detail="No data for ticker")
        p = picks[0]
        return LevelsResponse(
            ticker=t,
            last_price=p.get('last_price'),
            as_of=p.get('as_of'),
            data_mode=p.get('data_mode'),
            breakout_level=p.get('breakout_level'),
            atr14=p.get('atr14'),
            rsi14=p.get('rsi14'),
            sma20=p.get('sma20'),
            sma50=p.get('sma50'),
            prev_high=p.get('prev_high'),
            prev_low=p.get('prev_low'),
            prev_close=p.get('prev_close'),
            pivot_p=p.get('pivot_p'),
            pivot_r1=p.get('pivot_r1'),
            pivot_r2=p.get('pivot_r2'),
            pivot_s1=p.get('pivot_s1'),
            pivot_s2=p.get('pivot_s2'),
            swing_low_10=p.get('swing_low_10'),
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting levels: {e}")
        raise HTTPException(status_code=500, detail="Error getting levels")

class LLMUpdateRequest(BaseModel):
    provider: str  # 'openai' | 'mock'
    model: Optional[str] = None

@admin_router.post("/llm")
async def update_llm(req: LLMUpdateRequest):
    """Switch the LLM provider/model at runtime. Returns current status."""
    global llm
    try:
        prov = req.provider.lower()
        if prov == 'mock':
            llm = MockLLM()
        elif prov == 'openai':
            key = settings.openai_api_key
            if not key:
                raise HTTPException(status_code=400, detail="OPENAI_API_KEY not configured")
            model = req.model or settings.openai_model
            llm = OpenAILLM(api_key=key, model=model)
        else:
            raise HTTPException(status_code=400, detail="provider must be 'openai' or 'mock'")
        return {"provider": type(llm).__name__, "model": getattr(llm, 'model', None)}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update LLM: {e}")
        raise HTTPException(status_code=500, detail="Failed to update LLM")

class WeightsUpdateRequest(BaseModel):
    weights: dict

@admin_router.get("/weights")
async def get_weights():
    """Return current ranking weights used by the scanner."""
    try:
        return {"weights": scanner.get_weights()}
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to retrieve weights")

@admin_router.post("/weights")
async def update_weights(req: WeightsUpdateRequest):
    """Update ranking weights (partial or full). Unknown keys ignored."""
    try:
        if not isinstance(req.weights, dict):
            raise HTTPException(status_code=400, detail="weights must be an object")
        updated = scanner.update_weights(req.weights)
        return {"weights": updated}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to update weights")

# ---------------- Alerts feature (moved earlier so routes register before include_router) ----------------
from dataclasses import dataclass

@dataclass
class Alert:
    id: str
    symbol: str
    type: str  # price_cross | pct_change | atr_move
    params: dict
    created_at: datetime
    triggered_at: datetime | None = None
    last_value: float | None = None

ALERTS: dict[str, Alert] = {}

class CreateAlertRequest(BaseModel):
    symbol: str
    type: str
    params: dict

class AlertResponse(BaseModel):
    id: str
    symbol: str
    type: str
    params: dict
    created_at: datetime
    triggered_at: datetime | None
    last_value: float | None

    @staticmethod
    def from_alert(a: Alert):
        return AlertResponse(id=a.id, symbol=a.symbol, type=a.type, params=a.params, created_at=a.created_at, triggered_at=a.triggered_at, last_value=a.last_value)

PRICE_TYPES = { 'price_cross', 'pct_change', 'atr_move' }

def evaluate_alerts():  # unified evaluation
    if not ALERTS:
        return
    rows = { r['ticker']: r for r in STOCK_SERVICE.list_state() }
    # We may need ATR; attempt to fetch from internal data
    for a in ALERTS.values():
        sym = a.symbol
        row = rows.get(sym)
        if not row:
            continue
        price = row.get('last_close')
        if price is None:
            continue
        a.last_value = price
        if a.triggered_at:
            continue  # already triggered
        p = a.params or {}
        now = datetime.utcnow()
        try:
            if a.type == 'price_cross':
                target = float(p.get('target'))
                direction = p.get('direction', 'above')
                if direction == 'above' and price >= target:
                    a.triggered_at = now
                elif direction == 'below' and price <= target:
                    a.triggered_at = now
            elif a.type == 'pct_change':
                base = float(p.get('base'))
                pct = float(p.get('pct'))
                if base != 0:
                    change = abs((price - base) / base)
                    if change >= pct:
                        a.triggered_at = now
            elif a.type == 'atr_move':
                base = float(p.get('base'))
                atr_mult = float(p.get('atr_mult'))
                # Retrieve ATR14 from data if available
                df = STOCK_SERVICE.data.get(sym)
                atr_val = None
                if df is not None and not df.empty and 'ATR14' in df.columns:
                    atr_val = float(df['ATR14'].iloc[-1])
                if atr_val and atr_val > 0:
                    move = (price - base) / atr_val
                    direction = p.get('direction', 'up')
                    if direction == 'up' and move >= atr_mult:
                        a.triggered_at = now
                    elif direction == 'down' and (-move) >= atr_mult:
                        a.triggered_at = now
        except Exception:
            continue

@api_router.post('/stock/alerts')
async def create_alert(req: CreateAlertRequest):
    sym = req.symbol.upper()
    if req.condition not in ('price_above','price_below','rsi_over','rsi_under'):
        raise HTTPException(status_code=400, detail='invalid condition')
    rec = {
        'id': 0,  # placeholder until DB insert assigns
        'symbol': sym,
        'condition': req.condition,
        'value': float(req.value),
        'note': req.note,
        'created_at': datetime.utcnow().isoformat()+'Z',
        'triggered_at': None
    }
    _alerts_db_insert(rec)
    _ALERTS.append(rec)
    return AlertResponse.from_alert(alert)

@api_router.get('/stock/alerts')
async def list_alerts(include_inactive: bool = True):
    rows = _ALERTS if include_inactive else [a for a in _ALERTS if not a['triggered_at']]
    return {'alerts': rows}

@api_router.delete('/stock/alerts/{alert_id}')
async def delete_alert(alert_id: int):
    found = None
    for a in list(_ALERTS):
        if a.get('id') == alert_id:
            found = a; break
    if not found:
        raise HTTPException(status_code=404, detail='Alert not found')
    try:
        import sqlite3
        with sqlite3.connect(_alerts_db_path()) as conn:
            cur = conn.cursor()
            cur.execute('DELETE FROM stock_alerts WHERE id=?', (alert_id,))
            conn.commit()
    except Exception as e:
        logger.warning(f'Failed DB delete alert {alert_id}: {e}')
    try:
        _ALERTS.remove(found)
    except Exception:
        pass
    return {'deleted': True, 'id': alert_id}

class AlertEdit(_AlertBM):
    condition: str | None = None
    value: float | None = None
    note: str | None = None

@api_router.patch('/stock/alerts/{alert_id}')
async def edit_alert(alert_id: int, patch: AlertEdit):
    # locate alert
    target = None
    for a in _ALERTS:
        if a.get('id') == alert_id:
            target = a; break
    if not target:
        raise HTTPException(status_code=404, detail='alert not found')
    updates: dict = {}
    if patch.condition is not None:
        if patch.condition not in ('price_above','price_below','rsi_over','rsi_under'):
            raise HTTPException(status_code=400, detail='invalid condition')
        target['condition'] = patch.condition; updates['condition'] = patch.condition
    if patch.value is not None:
        target['value'] = patch.value; updates['value'] = patch.value
    if patch.note is not None:
        target['note'] = patch.note; updates['note'] = patch.note
    if updates:
        _alerts_db_update(alert_id, updates)
    return {'updated': True, 'alert': target, 'fields': list(updates.keys())}

@api_router.get('/stock/alerts/poll')
async def poll_alerts():
    triggered = []
    for a in _ALERTS:
        if a['triggered_at']:
            continue
        if _evaluate_alert(a):
            ts = datetime.utcnow().isoformat()+'Z'
            a['triggered_at'] = ts
            triggered.append(a)
            if a.get('id'):
                _alerts_db_mark_triggered(a['id'], ts)
    return {'triggered': triggered, 'active': [x for x in _ALERTS if not x['triggered_at']]}

@api_router.websocket('/stock/alerts/ws')
async def alerts_ws(ws: WebSocket):  # pragma: no cover
    await ws.accept()
    _ALERT_WS_CONNECTIONS.append(ws)
    try:
        await ws.send_json({'type':'alerts.init','active':[a for a in _ALERTS if not a['triggered_at']]})
        while True:
            # No client messages required; keep connection alive
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        try:
            _ALERT_WS_CONNECTIONS.remove(ws)
        except Exception:
            pass

@api_router.get('/stock/backtest/{symbol}')
async def stock_backtest(symbol: str):
    return run_stock_backtest(symbol)

class StockIngestRequest(BaseModel):
    picks: List[dict]

@api_router.post('/stock/ingest_scan')
async def stock_ingest_scan(req: StockIngestRequest):
    # Allow passing the picks array from FIN-C scan or narrative setups to seed last_close/rsi/atr
    if not isinstance(req.picks, list) or not req.picks:
        raise HTTPException(status_code=400, detail='picks list required')
    STOCK_SERVICE.ingest_scan_snapshot(req.picks)
    return {'ingested': len(req.picks)}

@api_router.post("/search", response_model=SearchResponse)
async def search(request: SearchRequest, background_tasks: BackgroundTasks):
    """Perform AI-powered search"""
    try:
        # Create or get session
        session_id = request.session_id or str(uuid.uuid4())
        
        # Get conversation history for context
        conversation_history = []
        if request.session_id:
            if USE_IN_MEMORY:
                session_doc = in_memory_sessions.get(request.session_id)
                if session_doc:
                    conversation_history = [
                        f"Q: {search['question']}\nA: {search['answer'][:200]}..."
                        for search in session_doc.get('searches', [])[-3:]
                    ]
            else:
                session_doc = await db.sessions.find_one({"id": request.session_id})
                if session_doc:
                    conversation_history = [
                        f"Q: {search['question']}\nA: {search['answer'][:200]}..." 
                        for search in session_doc.get('searches', [])[-3:]  # Last 3 exchanges
                    ]
        
        # Optional per-request override of provider/model
        global llm
        old_llm = llm
        if request.llm_provider or request.model:
            try:
                if request.llm_provider and request.llm_provider.lower() == 'mock':
                    llm = MockLLM()
                elif request.llm_provider and request.llm_provider.lower() == 'openai':
                    key = settings.openai_api_key
                    model = request.model or settings.openai_model
                    if not key:
                        raise ValueError("OPENAI_API_KEY is not set")
                    llm = OpenAILLM(api_key=key, model=model)
                elif request.model:
                    # Change only the model for current provider if supported
                    if hasattr(llm, 'set_model'):
                        llm.set_model(request.model)  # type: ignore
            except Exception as _e:
                logger.warning(f"Per-request LLM override failed: {_e}; using existing provider")
        # Perform AI search
        search_response = await perform_ai_search(request.query, session_id, conversation_history)
        # Restore provider after request-specific override
        llm = old_llm
        
        # Optionally summarize sources by fetching content and using OpenAI
        if request.summarize_sources:
            try:
                search_response.sources = await enrich_sources_with_summaries(
                    search_response.sources,
                    request.query
                )
                # Aggregate a combined sources summary
                search_response.sources_summary = await aggregate_sources_summary(
                    search_response.sources,
                    request.query,
                )
            except Exception:
                logger.warning("Source summarization failed; continuing without summaries.")
        
        # Save search result in background
        background_tasks.add_task(save_search_result, search_response, session_id)
        
        return search_response
        
    except Exception as e:
        logger.error(f"Error in search endpoint: {str(e)}")
        raise HTTPException(status_code=500, detail="Internal server error during search")

@api_router.post("/scan-stocks", response_model=StockScanResponse)
async def scan_stocks(req: StockScanRequest):
    """Scan a list of tickers for breakout, RSI, and volume criteria."""
    try:
        # Validate tickers: user sometimes pastes long natural-language text
        valid = []
        for t in req.tickers:
            s = t.strip().upper()
            if not s:
                continue
            # Accept common US ticker patterns up to 7 chars, letters/digits/.-
            if re.fullmatch(r"[A-Z][A-Z0-9\.\-]{0,6}", s):
                valid.append(s)
        if not valid:
            raise HTTPException(status_code=400, detail={
                "error": "No valid tickers found. Enter symbols like AAPL MSFT NVDA (space-separated).",
                "hint": "Use the 'Discover from web' box for natural-language screening, or paste a short list of symbols."
            })
        # Large lists: chunk to avoid overwhelming data source
        if len(valid) > settings.scan_max_tickers:
            raise HTTPException(status_code=400, detail={
                "error": f"Too many symbols (max {settings.scan_max_tickers}).",
                "hint": "Reduce the list or increase SCAN_MAX_TICKERS server setting."
            })
        # Inclusive defaults for quick scanner
        params = scanner.ScanParams(
            price_min=req.price_min if req.price_min is not None else 5.0,
            price_max=req.price_max if req.price_max is not None else 500.0,
            rsi_min=req.rsi_min if req.rsi_min is not None else 40.0,
            rsi_max=req.rsi_max if req.rsi_max is not None else 70.0,
            vol_factor_min=req.vol_factor_min if req.vol_factor_min is not None else 1.0,
            breakout_lookback=req.breakout_lookback if req.breakout_lookback is not None else 20,
            min_avg_volume=req.min_avg_volume if req.min_avg_volume is not None else 200_000,
            top_n=req.top_n if req.top_n is not None else 3,
            min_range_pct=req.min_range_pct if req.min_range_pct is not None else 0.04,
            require_breakout=False,
            require_vol_surge=False,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        if len(valid) <= settings.scan_batch_size:
            result = await scanner.scan_universe(valid, params)
        else:
            # Chunk and aggregate
            agg_picks = []
            for i in range(0, len(valid), settings.scan_batch_size):
                chunk = valid[i:i+settings.scan_batch_size]
                r = await scanner.scan_universe(chunk, params)
                if isinstance(r, dict) and r.get('picks'):
                    agg_picks.extend(r['picks'])
            # Sort and trim
            agg_picks.sort(key=lambda x: (x['volume'] / max(1, x['avg_volume_20'] or 1)), reverse=True)
            result = {"count": min(len(agg_picks), params.top_n), "picks": agg_picks[: params.top_n]}

        # If nothing matched, relax constraints and retry once so UI shows something actionable
        if not result.get('picks'):
            relaxed = scanner.ScanParams(
                price_min=min(5.0, params.price_min or 5.0),
                price_max=max(1000.0, params.price_max or 1000.0),
                rsi_min=35.0,
                rsi_max=85.0,
                vol_factor_min=0.8,
                breakout_lookback=10,
                min_avg_volume=max(150_000, params.min_avg_volume or 150_000),
                top_n=max(5, params.top_n or 5),
                period=params.period,
                interval=params.interval,
                min_range_pct=min(0.03, params.min_range_pct or 0.05),
                require_breakout=False,
                require_vol_surge=False,
                use_intraday=getattr(params, 'use_intraday', False),
            )
            if len(valid) <= settings.scan_batch_size:
                result = await scanner.scan_universe(valid, relaxed)
            else:
                agg_picks = []
                for i in range(0, len(valid), settings.scan_batch_size):
                    chunk = valid[i:i+settings.scan_batch_size]
                    r = await scanner.scan_universe(chunk, relaxed)
                    if isinstance(r, dict) and r.get('picks'):
                        agg_picks.extend(r['picks'])
                agg_picks.sort(key=lambda x: (x['volume'] / max(1, x['avg_volume_20'] or 1)), reverse=True)
                result = {"count": min(len(agg_picks), relaxed.top_n), "picks": agg_picks[: relaxed.top_n]}
        if 'error' in result:
            raise HTTPException(status_code=400, detail=result)
        # Ensure debug field is always present to satisfy response_model
        if 'debug' not in result:
            result['debug'] = {}
        return StockScanResponse(**result)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error scanning stocks: {e}")
        raise HTTPException(status_code=500, detail="Error scanning stocks")

@api_router.post("/discover-stocks", response_model=DiscoverStocksResponse)
async def discover_stocks(req: DiscoverStocksRequest):
    """Discover tickers from the web (Bing News) and scan them for the setup.

    Enhancement: If Bing is unavailable or returns no items, fall back to Nasdaq Market Activity
    (most active, top gainers/losers, retail top 5). This ensures the News page can still surface
    fresh tickers and a source link without external API keys.
    """
    try:
        items = []
        srcs: list[Source] = []
        tickers: list[str] = []
        bing_err = None
        # Try Bing first (if configured)
        try:
            items = await news_search.bing_news_search(req.query)
            tks, src_pairs = news_search.extract_tickers(items)
            tickers = tks
            srcs = [Source(title=s['title'], url=s['url']) for s in src_pairs[:10]]
        except Exception as e:
            bing_err = e
        # Fallback to Nasdaq Market Activity when Bing unavailable or yielded no tickers
        if not tickers:
            try:
                act = await nasdaq_activity()
                seen = set()
                for seq in (act.most_active, act.top_gainers, act.top_losers, act.retail_top5):
                    for it in (seq or []):
                        if it.ticker and it.ticker not in seen:
                            seen.add(it.ticker)
                            tickers.append(it.ticker)
                # Add a canonical source entry for transparency
                srcs.append(Source(title='Nasdaq Market Activity', url='https://www.nasdaq.com/market-activity'))
            except Exception:
                # If even fallback fails and Bing had an explicit error, surface it
                if bing_err:
                    raise HTTPException(status_code=400, detail={"error": str(bing_err), "hint": "Set BING_API_KEY env var."})
        if not tickers:
            # No sources; return empty but not an error
            return DiscoverStocksResponse(query=req.query, picks=[], sources=srcs)
        params = scanner.ScanParams(
            price_min=req.price_min or 10.0,
            price_max=req.price_max or 100.0,
            rsi_min=req.rsi_min or 50.0,
            rsi_max=req.rsi_max or 70.0,
            vol_factor_min=req.vol_factor_min or 1.2,
            breakout_lookback=req.breakout_lookback or 20,
            min_avg_volume=req.min_avg_volume or 500_000,
            top_n=req.top_n or 3,
            min_range_pct=req.min_range_pct or 0.05,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        scan = await scanner.scan_universe(tickers, params)
        picks = [StockPick(**p) for p in scan.get('picks', [])]
        # Merge any earlier discovered sources; de-dup by URL
        all_srcs: list[Source] = []
        seen_urls = set()
        for s in srcs:
            if s.url and s.url not in seen_urls:
                seen_urls.add(s.url)
                all_srcs.append(s)
        return DiscoverStocksResponse(query=req.query, picks=picks, sources=all_srcs)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error discovering stocks: {e}")
        raise HTTPException(status_code=500, detail="Error discovering stocks")

def _setup_sources_for(ticker: str) -> List[Source]:
    base = ticker.upper()
    return [
        Source(title=f"Chart overview for {base} (StockCharts)", url=f"https://stockcharts.com/h-sc/ui?s={base}"),
        Source(title=f"Yahoo Finance {base}", url=f"https://finance.yahoo.com/quote/{base}"),
        Source(title=f"Finviz {base}", url=f"https://finviz.com/quote.ashx?t={base}"),
    Source(title=f"ChartMill {base}", url=f"https://www.chartmill.com/stock/quote/{base}"),
    Source(title=f"StockInvest {base}", url=f"https://stockinvest.us/technical-analysis/{base}"),
    ]

def _format_breakout_setup(p: dict) -> str:
    price = p.get('last_price')
    rsi = p.get('rsi14')
    vol = p.get('volume')
    avgv = p.get('avg_volume_20')
    bo = p.get('breakout_level')
    atr = p.get('atr14')
    sma20 = p.get('sma20')
    sma50 = p.get('sma50')
    # Use provided plan levels if present (computed upstream)
    entry_low = p.get('entry_low')
    entry_high = p.get('entry_high')
    stop = p.get('stop_loss')
    t1 = p.get('target1')
    t2 = p.get('target2')
    rr1 = p.get('rr1')
    rr2 = p.get('rr2')

    parts = []
    if bo and price:
        parts.append(f"Broke above {bo:.2f} with price now ${price:.2f}.")
    if vol and avgv:
        parts.append(f"Today volume {vol:,} vs Avg20 {avgv:,} (surge {(vol/max(1,avgv)):.2f}×).")
    if rsi:
        parts.append(f"RSI14 {rsi:.1f} (50–70 constructive).")
    if sma20 and sma50 and price:
        trend = "above" if price > max(sma20, sma50) else "below"
        parts.append(f"Trend {trend} 20/50-DMA (SMA20 {sma20:.2f}, SMA50 {sma50:.2f}).")
    if atr:
        parts.append(f"ATR14 {atr:.2f} to size risk;")
    # Extra indicators
    rng = p.get('range_pct')
    if rng is not None:
        parts.append(f"Daily range {(rng*100):.1f}% (intraday opportunity).")
    gap = p.get('gap_pct')
    if gap is not None and abs(gap) >= 0.03:
        parts.append(f"Gap {(gap*100):.1f}% vs prior close (news/earnings catalyst).")
    macd = p.get('macd'); macds = p.get('macd_signal')
    if macd is not None and macds is not None:
        cross = "bullish" if macd > macds else "bearish"
        parts.append(f"MACD {cross} vs signal.")
    if entry_low and entry_high and stop and t1 and t2:
        parts.append(
            f"Plan: entry ${entry_low:.2f}–${entry_high:.2f}, stop ${stop:.2f}, targets ${t1:.2f}/${t2:.2f}."
            + (f" R:R ≈ {rr1:.1f}/{rr2:.1f}." if rr1 and rr2 else "")
        )
    return " ".join(parts)

# --------------------
# Levels and Admin endpoints (moved earlier to ensure registration)
# --------------------

 

class LevelsRequest(BaseModel):
    ticker: str
    use_intraday: Optional[bool] = None

class LevelsResponse(BaseModel):
    ticker: str
    last_price: float
    as_of: Optional[str] = None
    data_mode: Optional[str] = None
    breakout_level: Optional[float] = None
    atr14: Optional[float] = None
    rsi14: Optional[float] = None
    sma20: Optional[float] = None
    sma50: Optional[float] = None
    prev_high: Optional[float] = None
    prev_low: Optional[float] = None
    prev_close: Optional[float] = None
    pivot_p: Optional[float] = None
    pivot_r1: Optional[float] = None
    pivot_r2: Optional[float] = None
    pivot_s1: Optional[float] = None
    pivot_s2: Optional[float] = None
    swing_low_10: Optional[float] = None

@api_router.post("/levels", response_model=LevelsResponse)
async def get_levels(req: LevelsRequest):
    """Return raw technical levels for a single ticker for debugging alignment issues."""
    try:
        t = req.ticker.strip().upper()
        if not t or not re.fullmatch(r"[A-Z][A-Z0-9\.-]{0,6}", t):
            raise HTTPException(status_code=400, detail="Invalid ticker")
        params = scanner.ScanParams(
            price_min=0.0,
            price_max=1e9,
            rsi_min=0.0,
            rsi_max=100.0,
            vol_factor_min=0.0,
            breakout_lookback=20,
            min_avg_volume=0,
            top_n=1,
            min_range_pct=0.0,
            require_breakout=False,
            require_vol_surge=False,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        res = await scanner.scan_universe([t], params)
        picks = res.get('picks') or []
        if not picks:
            raise HTTPException(status_code=404, detail="No data for ticker")
        p = picks[0]
        return LevelsResponse(
            ticker=t,
            last_price=p.get('last_price'),
            as_of=p.get('as_of'),
            data_mode=p.get('data_mode'),
            breakout_level=p.get('breakout_level'),
            atr14=p.get('atr14'),
            rsi14=p.get('rsi14'),
            sma20=p.get('sma20'),
            sma50=p.get('sma50'),
            prev_high=p.get('prev_high'),
            prev_low=p.get('prev_low'),
            prev_close=p.get('prev_close'),
            pivot_p=p.get('pivot_p'),
            pivot_r1=p.get('pivot_r1'),
            pivot_r2=p.get('pivot_r2'),
            pivot_s1=p.get('pivot_s1'),
            pivot_s2=p.get('pivot_s2'),
            swing_low_10=p.get('swing_low_10'),
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting levels: {e}")
        raise HTTPException(status_code=500, detail="Error getting levels")

class LLMUpdateRequest(BaseModel):
    provider: str  # 'openai' | 'mock'
    model: Optional[str] = None

@admin_router.post("/llm")
async def update_llm(req: LLMUpdateRequest):
    """Switch the LLM provider/model at runtime. Returns current status."""
    global llm
    try:
        prov = req.provider.lower()
        if prov == 'mock':
            llm = MockLLM()
        elif prov == 'openai':
            key = settings.openai_api_key
            if not key:
                raise HTTPException(status_code=400, detail="OPENAI_API_KEY not configured")
            model = req.model or settings.openai_model
            llm = OpenAILLM(api_key=key, model=model)
        else:
            raise HTTPException(status_code=400, detail="provider must be 'openai' or 'mock'")
        return {"provider": type(llm).__name__, "model": getattr(llm, 'model', None)}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update LLM: {e}")
        raise HTTPException(status_code=500, detail="Failed to update LLM")

class WeightsUpdateRequest(BaseModel):
    weights: dict

@admin_router.get("/weights")
async def get_weights():
    """Return current ranking weights used by the scanner."""
    try:
        return {"weights": scanner.get_weights()}
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to retrieve weights")

@admin_router.post("/weights")
async def update_weights(req: WeightsUpdateRequest):
    """Update ranking weights (partial or full). Unknown keys ignored."""
    try:
        if not isinstance(req.weights, dict):
            raise HTTPException(status_code=400, detail="weights must be an object")
        updated = scanner.update_weights(req.weights)
        return {"weights": updated}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to update weights")

# ---------------- Alerts feature (moved earlier so routes register before include_router) ----------------
from dataclasses import dataclass

@dataclass
class Alert:
    id: str
    symbol: str
    type: str  # price_cross | pct_change | atr_move
    params: dict
    created_at: datetime
    triggered_at: datetime | None = None
    last_value: float | None = None

ALERTS: dict[str, Alert] = {}

class CreateAlertRequest(BaseModel):
    symbol: str
    type: str
    params: dict

class AlertResponse(BaseModel):
    id: str
    symbol: str
    type: str
    params: dict
    created_at: datetime
    triggered_at: datetime | None
    last_value: float | None

    @staticmethod
    def from_alert(a: Alert):
        return AlertResponse(id=a.id, symbol=a.symbol, type=a.type, params=a.params, created_at=a.created_at, triggered_at=a.triggered_at, last_value=a.last_value)

PRICE_TYPES = { 'price_cross', 'pct_change', 'atr_move' }

def evaluate_alerts():  # unified evaluation
    if not ALERTS:
        return
    rows = { r['ticker']: r for r in STOCK_SERVICE.list_state() }
    # We may need ATR; attempt to fetch from internal data
    for a in ALERTS.values():
        sym = a.symbol
        row = rows.get(sym)
        if not row:
            continue
        price = row.get('last_close')
        if price is None:
            continue
        a.last_value = price
        if a.triggered_at:
            continue  # already triggered
        p = a.params or {}
        now = datetime.utcnow()
        try:
            if a.type == 'price_cross':
                target = float(p.get('target'))
                direction = p.get('direction', 'above')
                if direction == 'above' and price >= target:
                    a.triggered_at = now
                elif direction == 'below' and price <= target:
                    a.triggered_at = now
            elif a.type == 'pct_change':
                base = float(p.get('base'))
                pct = float(p.get('pct'))
                if base != 0:
                    change = abs((price - base) / base)
                    if change >= pct:
                        a.triggered_at = now
            elif a.type == 'atr_move':
                base = float(p.get('base'))
                atr_mult = float(p.get('atr_mult'))
                # Retrieve ATR14 from data if available
                df = STOCK_SERVICE.data.get(sym)
                atr_val = None
                if df is not None and not df.empty and 'ATR14' in df.columns:
                    atr_val = float(df['ATR14'].iloc[-1])
                if atr_val and atr_val > 0:
                    move = (price - base) / atr_val
                    direction = p.get('direction', 'up')
                    if direction == 'up' and move >= atr_mult:
                        a.triggered_at = now
                    elif direction == 'down' and (-move) >= atr_mult:
                        a.triggered_at = now
        except Exception:
            continue

@api_router.post('/stock/alerts')
async def create_alert(req: CreateAlertRequest):
    sym = req.symbol.upper()
    if req.condition not in ('price_above','price_below','rsi_over','rsi_under'):
        raise HTTPException(status_code=400, detail='invalid condition')
    rec = {
        'id': 0,  # placeholder until DB insert assigns
        'symbol': sym,
        'condition': req.condition,
        'value': float(req.value),
        'note': req.note,
        'created_at': datetime.utcnow().isoformat()+'Z',
        'triggered_at': None
    }
    _alerts_db_insert(rec)
    _ALERTS.append(rec)
    return AlertResponse.from_alert(alert)

@api_router.get('/stock/alerts')
async def list_alerts(include_inactive: bool = True):
    rows = _ALERTS if include_inactive else [a for a in _ALERTS if not a['triggered_at']]
    return {'alerts': rows}

@api_router.delete('/stock/alerts/{alert_id}')
async def delete_alert(alert_id: int):
    found = None
    for a in list(_ALERTS):
        if a.get('id') == alert_id:
            found = a; break
    if not found:
        raise HTTPException(status_code=404, detail='Alert not found')
    try:
        import sqlite3
        with sqlite3.connect(_alerts_db_path()) as conn:
            cur = conn.cursor()
            cur.execute('DELETE FROM stock_alerts WHERE id=?', (alert_id,))
            conn.commit()
    except Exception as e:
        logger.warning(f'Failed DB delete alert {alert_id}: {e}')
    try:
        _ALERTS.remove(found)
    except Exception:
        pass
    return {'deleted': True, 'id': alert_id}

class AlertEdit(_AlertBM):
    condition: str | None = None
    value: float | None = None
    note: str | None = None

@api_router.patch('/stock/alerts/{alert_id}')
async def edit_alert(alert_id: int, patch: AlertEdit):
    # locate alert
    target = None
    for a in _ALERTS:
        if a.get('id') == alert_id:
            target = a; break
    if not target:
        raise HTTPException(status_code=404, detail='alert not found')
    updates: dict = {}
    if patch.condition is not None:
        if patch.condition not in ('price_above','price_below','rsi_over','rsi_under'):
            raise HTTPException(status_code=400, detail='invalid condition')
        target['condition'] = patch.condition; updates['condition'] = patch.condition
    if patch.value is not None:
        target['value'] = patch.value; updates['value'] = patch.value
    if patch.note is not None:
        target['note'] = patch.note; updates['note'] = patch.note
    if updates:
        _alerts_db_update(alert_id, updates)
    return {'updated': True, 'alert': target, 'fields': list(updates.keys())}

@api_router.get('/stock/alerts/poll')
async def poll_alerts():
    triggered = []
    for a in _ALERTS:
        if a['triggered_at']:
            continue
        if _evaluate_alert(a):
            ts = datetime.utcnow().isoformat()+'Z'
            a['triggered_at'] = ts
            triggered.append(a)
            if a.get('id'):
                _alerts_db_mark_triggered(a['id'], ts)
    return {'triggered': triggered, 'active': [x for x in _ALERTS if not x['triggered_at']]}

@api_router.websocket('/stock/alerts/ws')
async def alerts_ws(ws: WebSocket):  # pragma: no cover
    await ws.accept()
    _ALERT_WS_CONNECTIONS.append(ws)
    try:
        await ws.send_json({'type':'alerts.init','active':[a for a in _ALERTS if not a['triggered_at']]})
        while True:
            # No client messages required; keep connection alive
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        try:
            _ALERT_WS_CONNECTIONS.remove(ws)
        except Exception:
            pass

@api_router.get('/stock/backtest/{symbol}')
async def stock_backtest(symbol: str):
    return run_stock_backtest(symbol)

class StockIngestRequest(BaseModel):
    picks: List[dict]

@api_router.post('/stock/ingest_scan')
async def stock_ingest_scan(req: StockIngestRequest):
    # Allow passing the picks array from FIN-C scan or narrative setups to seed last_close/rsi/atr
    if not isinstance(req.picks, list) or not req.picks:
        raise HTTPException(status_code=400, detail='picks list required')
    STOCK_SERVICE.ingest_scan_snapshot(req.picks)
    return {'ingested': len(req.picks)}

@api_router.post("/search", response_model=SearchResponse)
async def search(request: SearchRequest, background_tasks: BackgroundTasks):
    """Perform AI-powered search"""
    try:
        # Create or get session
        session_id = request.session_id or str(uuid.uuid4())
        
        # Get conversation history for context
        conversation_history = []
        if request.session_id:
            if USE_IN_MEMORY:
                session_doc = in_memory_sessions.get(request.session_id)
                if session_doc:
                    conversation_history = [
                        f"Q: {search['question']}\nA: {search['answer'][:200]}..."
                        for search in session_doc.get('searches', [])[-3:]
                    ]
            else:
                session_doc = await db.sessions.find_one({"id": request.session_id})
                if session_doc:
                    conversation_history = [
                        f"Q: {search['question']}\nA: {search['answer'][:200]}..." 
                        for search in session_doc.get('searches', [])[-3:]  # Last 3 exchanges
                    ]
        
        # Optional per-request override of provider/model
        global llm
        old_llm = llm
        if request.llm_provider or request.model:
            try:
                if request.llm_provider and request.llm_provider.lower() == 'mock':
                    llm = MockLLM()
                elif request.llm_provider and request.llm_provider.lower() == 'openai':
                    key = settings.openai_api_key
                    model = request.model or settings.openai_model
                    if not key:
                        raise ValueError("OPENAI_API_KEY is not set")
                    llm = OpenAILLM(api_key=key, model=model)
                elif request.model:
                    # Change only the model for current provider if supported
                    if hasattr(llm, 'set_model'):
                        llm.set_model(request.model)  # type: ignore
            except Exception as _e:
                logger.warning(f"Per-request LLM override failed: {_e}; using existing provider")
        # Perform AI search
        search_response = await perform_ai_search(request.query, session_id, conversation_history)
        # Restore provider after request-specific override
        llm = old_llm
        
        # Optionally summarize sources by fetching content and using OpenAI
        if request.summarize_sources:
            try:
                search_response.sources = await enrich_sources_with_summaries(
                    search_response.sources,
                    request.query
                )
                # Aggregate a combined sources summary
                search_response.sources_summary = await aggregate_sources_summary(
                    search_response.sources,
                    request.query,
                )
            except Exception:
                logger.warning("Source summarization failed; continuing without summaries.")
        
        # Save search result in background
        background_tasks.add_task(save_search_result, search_response, session_id)
        
        return search_response
        
    except Exception as e:
        logger.error(f"Error in search endpoint: {str(e)}")
        raise HTTPException(status_code=500, detail="Internal server error during search")

@api_router.post("/scan-stocks", response_model=StockScanResponse)
async def scan_stocks(req: StockScanRequest):
    """Scan a list of tickers for breakout, RSI, and volume criteria."""
    try:
        # Validate tickers: user sometimes pastes long natural-language text
        valid = []
        for t in req.tickers:
            s = t.strip().upper()
            if not s:
                continue
            # Accept common US ticker patterns up to 7 chars, letters/digits/.-
            if re.fullmatch(r"[A-Z][A-Z0-9\.\-]{0,6}", s):
                valid.append(s)
        if not valid:
            raise HTTPException(status_code=400, detail={
                "error": "No valid tickers found. Enter symbols like AAPL MSFT NVDA (space-separated).",
                "hint": "Use the 'Discover from web' box for natural-language screening, or paste a short list of symbols."
            })
        # Large lists: chunk to avoid overwhelming data source
        if len(valid) > settings.scan_max_tickers:
            raise HTTPException(status_code=400, detail={
                "error": f"Too many symbols (max {settings.scan_max_tickers}).",
                "hint": "Reduce the list or increase SCAN_MAX_TICKERS server setting."
            })
        # Inclusive defaults for quick scanner
        params = scanner.ScanParams(
            price_min=req.price_min if req.price_min is not None else 5.0,
            price_max=req.price_max if req.price_max is not None else 500.0,
            rsi_min=req.rsi_min if req.rsi_min is not None else 40.0,
            rsi_max=req.rsi_max if req.rsi_max is not None else 70.0,
            vol_factor_min=req.vol_factor_min if req.vol_factor_min is not None else 1.0,
            breakout_lookback=req.breakout_lookback if req.breakout_lookback is not None else 20,
            min_avg_volume=req.min_avg_volume if req.min_avg_volume is not None else 200_000,
            top_n=req.top_n if req.top_n is not None else 3,
            min_range_pct=req.min_range_pct if req.min_range_pct is not None else 0.04,
            require_breakout=False,
            require_vol_surge=False,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        if len(valid) <= settings.scan_batch_size:
            result = await scanner.scan_universe(valid, params)
        else:
            # Chunk and aggregate
            agg_picks = []
            for i in range(0, len(valid), settings.scan_batch_size):
                chunk = valid[i:i+settings.scan_batch_size]
                r = await scanner.scan_universe(chunk, params)
                if isinstance(r, dict) and r.get('picks'):
                    agg_picks.extend(r['picks'])
            # Sort and trim
            agg_picks.sort(key=lambda x: (x['volume'] / max(1, x['avg_volume_20'] or 1)), reverse=True)
            result = {"count": min(len(agg_picks), params.top_n), "picks": agg_picks[: params.top_n]}

        # If nothing matched, relax constraints and retry once so UI shows something actionable
        if not result.get('picks'):
            relaxed = scanner.ScanParams(
                price_min=min(5.0, params.price_min or 5.0),
                price_max=max(1000.0, params.price_max or 1000.0),
                rsi_min=35.0,
                rsi_max=85.0,
                vol_factor_min=0.8,
                breakout_lookback=10,
                min_avg_volume=max(150_000, params.min_avg_volume or 150_000),
                top_n=max(5, params.top_n or 5),
                period=params.period,
                interval=params.interval,
                min_range_pct=min(0.03, params.min_range_pct or 0.05),
                require_breakout=False,
                require_vol_surge=False,
                use_intraday=getattr(params, 'use_intraday', False),
            )
            if len(valid) <= settings.scan_batch_size:
                result = await scanner.scan_universe(valid, relaxed)
            else:
                agg_picks = []
                for i in range(0, len(valid), settings.scan_batch_size):
                    chunk = valid[i:i+settings.scan_batch_size]
                    r = await scanner.scan_universe(chunk, relaxed)
                    if isinstance(r, dict) and r.get('picks'):
                        agg_picks.extend(r['picks'])
                agg_picks.sort(key=lambda x: (x['volume'] / max(1, x['avg_volume_20'] or 1)), reverse=True)
                result = {"count": min(len(agg_picks), relaxed.top_n), "picks": agg_picks[: relaxed.top_n]}
        if 'error' in result:
            raise HTTPException(status_code=400, detail=result)
        # Ensure debug field is always present to satisfy response_model
        if 'debug' not in result:
            result['debug'] = {}
        return StockScanResponse(**result)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error scanning stocks: {e}")
        raise HTTPException(status_code=500, detail="Error scanning stocks")

@api_router.post("/discover-stocks", response_model=DiscoverStocksResponse)
async def discover_stocks(req: DiscoverStocksRequest):
    """Discover tickers from the web (Bing News) and scan them for the setup.

    Enhancement: If Bing is unavailable or returns no items, fall back to Nasdaq Market Activity
    (most active, top gainers/losers, retail top 5). This ensures the News page can still surface
    fresh tickers and a source link without external API keys.
    """
    try:
        items = []
        srcs: list[Source] = []
        tickers: list[str] = []
        bing_err = None
        # Try Bing first (if configured)
        try:
            items = await news_search.bing_news_search(req.query)
            tks, src_pairs = news_search.extract_tickers(items)
            tickers = tks
            srcs = [Source(title=s['title'], url=s['url']) for s in src_pairs[:10]]
        except Exception as e:
            bing_err = e
        # Fallback to Nasdaq Market Activity when Bing unavailable or yielded no tickers
        if not tickers:
            try:
                act = await nasdaq_activity()
                seen = set()
                for seq in (act.most_active, act.top_gainers, act.top_losers, act.retail_top5):
                    for it in (seq or []):
                        if it.ticker and it.ticker not in seen:
                            seen.add(it.ticker)
                            tickers.append(it.ticker)
                # Add a canonical source entry for transparency
                srcs.append(Source(title='Nasdaq Market Activity', url='https://www.nasdaq.com/market-activity'))
            except Exception:
                # If even fallback fails and Bing had an explicit error, surface it
                if bing_err:
                    raise HTTPException(status_code=400, detail={"error": str(bing_err), "hint": "Set BING_API_KEY env var."})
        if not tickers:
            # No sources; return empty but not an error
            return DiscoverStocksResponse(query=req.query, picks=[], sources=srcs)
        params = scanner.ScanParams(
            price_min=req.price_min or 10.0,
            price_max=req.price_max or 100.0,
            rsi_min=req.rsi_min or 50.0,
            rsi_max=req.rsi_max or 70.0,
            vol_factor_min=req.vol_factor_min or 1.2,
            breakout_lookback=req.breakout_lookback or 20,
            min_avg_volume=req.min_avg_volume or 500_000,
            top_n=req.top_n or 3,
            min_range_pct=req.min_range_pct or 0.05,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        scan = await scanner.scan_universe(tickers, params)
        picks = [StockPick(**p) for p in scan.get('picks', [])]
        # Merge any earlier discovered sources; de-dup by URL
        all_srcs: list[Source] = []
        seen_urls = set()
        for s in srcs:
            if s.url and s.url not in seen_urls:
                seen_urls.add(s.url)
                all_srcs.append(s)
        return DiscoverStocksResponse(query=req.query, picks=picks, sources=all_srcs)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error discovering stocks: {e}")
        raise HTTPException(status_code=500, detail="Error discovering stocks")

def _setup_sources_for(ticker: str) -> List[Source]:
    base = ticker.upper()
    return [
        Source(title=f"Chart overview for {base} (StockCharts)", url=f"https://stockcharts.com/h-sc/ui?s={base}"),
        Source(title=f"Yahoo Finance {base}", url=f"https://finance.yahoo.com/quote/{base}"),
        Source(title=f"Finviz {base}", url=f"https://finviz.com/quote.ashx?t={base}"),
    Source(title=f"ChartMill {base}", url=f"https://www.chartmill.com/stock/quote/{base}"),
    Source(title=f"StockInvest {base}", url=f"https://stockinvest.us/technical-analysis/{base}"),
    ]

def _format_breakout_setup(p: dict) -> str:
    price = p.get('last_price')
    rsi = p.get('rsi14')
    vol = p.get('volume')
    avgv = p.get('avg_volume_20')
    bo = p.get('breakout_level')
    atr = p.get('atr14')
    sma20 = p.get('sma20')
    sma50 = p.get('sma50')
    # Use provided plan levels if present (computed upstream)
    entry_low = p.get('entry_low')
    entry_high = p.get('entry_high')
    stop = p.get('stop_loss')
    t1 = p.get('target1')
    t2 = p.get('target2')
    rr1 = p.get('rr1')
    rr2 = p.get('rr2')

    parts = []
    if bo and price:
        parts.append(f"Broke above {bo:.2f} with price now ${price:.2f}.")
    if vol and avgv:
        parts.append(f"Today volume {vol:,} vs Avg20 {avgv:,} (surge {(vol/max(1,avgv)):.2f}×).")
    if rsi:
        parts.append(f"RSI14 {rsi:.1f} (50–70 constructive).")
    if sma20 and sma50 and price:
        trend = "above" if price > max(sma20, sma50) else "below"
        parts.append(f"Trend {trend} 20/50-DMA (SMA20 {sma20:.2f}, SMA50 {sma50:.2f}).")
    if atr:
        parts.append(f"ATR14 {atr:.2f} to size risk;")
    # Extra indicators
    rng = p.get('range_pct')
    if rng is not None:
        parts.append(f"Daily range {(rng*100):.1f}% (intraday opportunity).")
    gap = p.get('gap_pct')
    if gap is not None and abs(gap) >= 0.03:
        parts.append(f"Gap {(gap*100):.1f}% vs prior close (news/earnings catalyst).")
    macd = p.get('macd'); macds = p.get('macd_signal')
    if macd is not None and macds is not None:
        cross = "bullish" if macd > macds else "bearish"
        parts.append(f"MACD {cross} vs signal.")
    if entry_low and entry_high and stop and t1 and t2:
        parts.append(
            f"Plan: entry ${entry_low:.2f}–${entry_high:.2f}, stop ${stop:.2f}, targets ${t1:.2f}/${t2:.2f}."
            + (f" R:R ≈ {rr1:.1f}/{rr2:.1f}." if rr1 and rr2 else "")
        )
    return " ".join(parts)

# --------------------
# Levels and Admin endpoints (moved earlier to ensure registration)
# --------------------

 

class LevelsRequest(BaseModel):
    ticker: str
    use_intraday: Optional[bool] = None

class LevelsResponse(BaseModel):
    ticker: str
    last_price: float
    as_of: Optional[str] = None
    data_mode: Optional[str] = None
    breakout_level: Optional[float] = None
    atr14: Optional[float] = None
    rsi14: Optional[float] = None
    sma20: Optional[float] = None
    sma50: Optional[float] = None
    prev_high: Optional[float] = None
    prev_low: Optional[float] = None
    prev_close: Optional[float] = None
    pivot_p: Optional[float] = None
    pivot_r1: Optional[float] = None
    pivot_r2: Optional[float] = None
    pivot_s1: Optional[float] = None
    pivot_s2: Optional[float] = None
    swing_low_10: Optional[float] = None

@api_router.post("/levels", response_model=LevelsResponse)
async def get_levels(req: LevelsRequest):
    """Return raw technical levels for a single ticker for debugging alignment issues."""
    try:
        t = req.ticker.strip().upper()
        if not t or not re.fullmatch(r"[A-Z][A-Z0-9\.-]{0,6}", t):
            raise HTTPException(status_code=400, detail="Invalid ticker")
        params = scanner.ScanParams(
            price_min=0.0,
            price_max=1e9,
            rsi_min=0.0,
            rsi_max=100.0,
            vol_factor_min=0.0,
            breakout_lookback=20,
            min_avg_volume=0,
            top_n=1,
            min_range_pct=0.0,
            require_breakout=False,
            require_vol_surge=False,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        res = await scanner.scan_universe([t], params)
        picks = res.get('picks') or []
        if not picks:
            raise HTTPException(status_code=404, detail="No data for ticker")
        p = picks[0]
        return LevelsResponse(
            ticker=t,
            last_price=p.get('last_price'),
            as_of=p.get('as_of'),
            data_mode=p.get('data_mode'),
            breakout_level=p.get('breakout_level'),
            atr14=p.get('atr14'),
            rsi14=p.get('rsi14'),
            sma20=p.get('sma20'),
            sma50=p.get('sma50'),
            prev_high=p.get('prev_high'),
            prev_low=p.get('prev_low'),
            prev_close=p.get('prev_close'),
            pivot_p=p.get('pivot_p'),
            pivot_r1=p.get('pivot_r1'),
            pivot_r2=p.get('pivot_r2'),
            pivot_s1=p.get('pivot_s1'),
            pivot_s2=p.get('pivot_s2'),
            swing_low_10=p.get('swing_low_10'),
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting levels: {e}")
        raise HTTPException(status_code=500, detail="Error getting levels")

class LLMUpdateRequest(BaseModel):
    provider: str  # 'openai' | 'mock'
    model: Optional[str] = None

@admin_router.post("/llm")
async def update_llm(req: LLMUpdateRequest):
    """Switch the LLM provider/model at runtime. Returns current status."""
    global llm
    try:
        prov = req.provider.lower()
        if prov == 'mock':
            llm = MockLLM()
        elif prov == 'openai':
            key = settings.openai_api_key
            if not key:
                raise HTTPException(status_code=400, detail="OPENAI_API_KEY not configured")
            model = req.model or settings.openai_model
            llm = OpenAILLM(api_key=key, model=model)
        else:
            raise HTTPException(status_code=400, detail="provider must be 'openai' or 'mock'")
        return {"provider": type(llm).__name__, "model": getattr(llm, 'model', None)}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update LLM: {e}")
        raise HTTPException(status_code=500, detail="Failed to update LLM")

class WeightsUpdateRequest(BaseModel):
    weights: dict

@admin_router.get("/weights")
async def get_weights():
    """Return current ranking weights used by the scanner."""
    try:
        return {"weights": scanner.get_weights()}
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to retrieve weights")

@admin_router.post("/weights")
async def update_weights(req: WeightsUpdateRequest):
    """Update ranking weights (partial or full). Unknown keys ignored."""
    try:
        if not isinstance(req.weights, dict):
            raise HTTPException(status_code=400, detail="weights must be an object")
        updated = scanner.update_weights(req.weights)
        return {"weights": updated}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to update weights")

# ---------------- Alerts feature (moved earlier so routes register before include_router) ----------------
from dataclasses import dataclass

@dataclass
class Alert:
    id: str
    symbol: str
    type: str  # price_cross | pct_change | atr_move
    params: dict
    created_at: datetime
    triggered_at: datetime | None = None
    last_value: float | None = None

ALERTS: dict[str, Alert] = {}

class CreateAlertRequest(BaseModel):
    symbol: str
    type: str
    params: dict

class AlertResponse(BaseModel):
    id: str
    symbol: str
    type: str
    params: dict
    created_at: datetime
    triggered_at: datetime | None
    last_value: float | None

    @staticmethod
    def from_alert(a: Alert):
        return AlertResponse(id=a.id, symbol=a.symbol, type=a.type, params=a.params, created_at=a.created_at, triggered_at=a.triggered_at, last_value=a.last_value)

PRICE_TYPES = { 'price_cross', 'pct_change', 'atr_move' }

def evaluate_alerts():  # unified evaluation
    if not ALERTS:
        return
    rows = { r['ticker']: r for r in STOCK_SERVICE.list_state() }
    # We may need ATR; attempt to fetch from internal data
    for a in ALERTS.values():
        sym = a.symbol
        row = rows.get(sym)
        if not row:
            continue
        price = row.get('last_close')
        if price is None:
            continue
        a.last_value = price
        if a.triggered_at:
            continue  # already triggered
        p = a.params or {}
        now = datetime.utcnow()
        try:
            if a.type == 'price_cross':
                target = float(p.get('target'))
                direction = p.get('direction', 'above')
                if direction == 'above' and price >= target:
                    a.triggered_at = now
                elif direction == 'below' and price <= target:
                    a.triggered_at = now
            elif a.type == 'pct_change':
                base = float(p.get('base'))
                pct = float(p.get('pct'))
                if base != 0:
                    change = abs((price - base) / base)
                    if change >= pct:
                        a.triggered_at = now
            elif a.type == 'atr_move':
                base = float(p.get('base'))
                atr_mult = float(p.get('atr_mult'))
                # Retrieve ATR14 from data if available
                df = STOCK_SERVICE.data.get(sym)
                atr_val = None
                if df is not None and not df.empty and 'ATR14' in df.columns:
                    atr_val = float(df['ATR14'].iloc[-1])
                if atr_val and atr_val > 0:
                    move = (price - base) / atr_val
                    direction = p.get('direction', 'up')
                    if direction == 'up' and move >= atr_mult:
                        a.triggered_at = now
                    elif direction == 'down' and (-move) >= atr_mult:
                        a.triggered_at = now
        except Exception:
            continue

@api_router.post('/stock/alerts')
async def create_alert(req: CreateAlertRequest):
    sym = req.symbol.upper()
    if req.condition not in ('price_above','price_below','rsi_over','rsi_under'):
        raise HTTPException(status_code=400, detail='invalid condition')
    rec = {
        'id': 0,  # placeholder until DB insert assigns
        'symbol': sym,
        'condition': req.condition,
        'value': float(req.value),
        'note': req.note,
        'created_at': datetime.utcnow().isoformat()+'Z',
        'triggered_at': None
    }
    _alerts_db_insert(rec)
    _ALERTS.append(rec)
    return AlertResponse.from_alert(alert)

@api_router.get('/stock/alerts')
async def list_alerts(include_inactive: bool = True):
    rows = _ALERTS if include_inactive else [a for a in _ALERTS if not a['triggered_at']]
    return {'alerts': rows}

@api_router.delete('/stock/alerts/{alert_id}')
async def delete_alert(alert_id: int):
    found = None
    for a in list(_ALERTS):
        if a.get('id') == alert_id:
            found = a; break
    if not found:
        raise HTTPException(status_code=404, detail='Alert not found')
    try:
        import sqlite3
        with sqlite3.connect(_alerts_db_path()) as conn:
            cur = conn.cursor()
            cur.execute('DELETE FROM stock_alerts WHERE id=?', (alert_id,))
            conn.commit()
    except Exception as e:
        logger.warning(f'Failed DB delete alert {alert_id}: {e}')
    try:
        _ALERTS.remove(found)
    except Exception:
        pass
    return {'deleted': True, 'id': alert_id}

class AlertEdit(_AlertBM):
    condition: str | None = None
    value: float | None = None
    note: str | None = None

@api_router.patch('/stock/alerts/{alert_id}')
async def edit_alert(alert_id: int, patch: AlertEdit):
    # locate alert
    target = None
    for a in _ALERTS:
        if a.get('id') == alert_id:
            target = a; break
    if not target:
        raise HTTPException(status_code=404, detail='alert not found')
    updates: dict = {}
    if patch.condition is not None:
        if patch.condition not in ('price_above','price_below','rsi_over','rsi_under'):
            raise HTTPException(status_code=400, detail='invalid condition')
        target['condition'] = patch.condition; updates['condition'] = patch.condition
    if patch.value is not None:
        target['value'] = patch.value; updates['value'] = patch.value
    if patch.note is not None:
        target['note'] = patch.note; updates['note'] = patch.note
    if updates:
        _alerts_db_update(alert_id, updates)
    return {'updated': True, 'alert': target, 'fields': list(updates.keys())}

@api_router.get('/stock/alerts/poll')
async def poll_alerts():
    triggered = []
    for a in _ALERTS:
        if a['triggered_at']:
            continue
        if _evaluate_alert(a):
            ts = datetime.utcnow().isoformat()+'Z'
            a['triggered_at'] = ts
            triggered.append(a)
            if a.get('id'):
                _alerts_db_mark_triggered(a['id'], ts)
    return {'triggered': triggered, 'active': [x for x in _ALERTS if not x['triggered_at']]}

@api_router.websocket('/stock/alerts/ws')
async def alerts_ws(ws: WebSocket):  # pragma: no cover
    await ws.accept()
    _ALERT_WS_CONNECTIONS.append(ws)
    try:
        await ws.send_json({'type':'alerts.init','active':[a for a in _ALERTS if not a['triggered_at']]})
        while True:
            # No client messages required; keep connection alive
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        try:
            _ALERT_WS_CONNECTIONS.remove(ws)
        except Exception:
            pass

@api_router.get('/stock/backtest/{symbol}')
async def stock_backtest(symbol: str):
    return run_stock_backtest(symbol)

class StockIngestRequest(BaseModel):
    picks: List[dict]

@api_router.post('/stock/ingest_scan')
async def stock_ingest_scan(req: StockIngestRequest):
    # Allow passing the picks array from FIN-C scan or narrative setups to seed last_close/rsi/atr
    if not isinstance(req.picks, list) or not req.picks:
        raise HTTPException(status_code=400, detail='picks list required')
    STOCK_SERVICE.ingest_scan_snapshot(req.picks)
    return {'ingested': len(req.picks)}

@api_router.post("/search", response_model=SearchResponse)
async def search(request: SearchRequest, background_tasks: BackgroundTasks):
    """Perform AI-powered search"""
    try:
        # Create or get session
        session_id = request.session_id or str(uuid.uuid4())
        
        # Get conversation history for context
        conversation_history = []
        if request.session_id:
            if USE_IN_MEMORY:
                session_doc = in_memory_sessions.get(request.session_id)
                if session_doc:
                    conversation_history = [
                        f"Q: {search['question']}\nA: {search['answer'][:200]}..."
                        for search in session_doc.get('searches', [])[-3:]
                    ]
            else:
                session_doc = await db.sessions.find_one({"id": request.session_id})
                if session_doc:
                    conversation_history = [
                        f"Q: {search['question']}\nA: {search['answer'][:200]}..." 
                        for search in session_doc.get('searches', [])[-3:]  # Last 3 exchanges
                    ]
        
        # Optional per-request override of provider/model
        global llm
        old_llm = llm
        if request.llm_provider or request.model:
            try:
                if request.llm_provider and request.llm_provider.lower() == 'mock':
                    llm = MockLLM()
                elif request.llm_provider and request.llm_provider.lower() == 'openai':
                    key = settings.openai_api_key
                    model = request.model or settings.openai_model
                    if not key:
                        raise ValueError("OPENAI_API_KEY is not set")
                    llm = OpenAILLM(api_key=key, model=model)
                elif request.model:
                    # Change only the model for current provider if supported
                    if hasattr(llm, 'set_model'):
                        llm.set_model(request.model)  # type: ignore
            except Exception as _e:
                logger.warning(f"Per-request LLM override failed: {_e}; using existing provider")
        # Perform AI search
        search_response = await perform_ai_search(request.query, session_id, conversation_history)
        # Restore provider after request-specific override
        llm = old_llm
        
        # Optionally summarize sources by fetching content and using OpenAI
        if request.summarize_sources:
            try:
                search_response.sources = await enrich_sources_with_summaries(
                    search_response.sources,
                    request.query
                )
                # Aggregate a combined sources summary
                search_response.sources_summary = await aggregate_sources_summary(
                    search_response.sources,
                    request.query,
                )
            except Exception:
                logger.warning("Source summarization failed; continuing without summaries.")
        
        # Save search result in background
        background_tasks.add_task(save_search_result, search_response, session_id)
        
        return search_response
        
    except Exception as e:
        logger.error(f"Error in search endpoint: {str(e)}")
        raise HTTPException(status_code=500, detail="Internal server error during search")

@api_router.post("/scan-stocks", response_model=StockScanResponse)
async def scan_stocks(req: StockScanRequest):
    """Scan a list of tickers for breakout, RSI, and volume criteria."""
    try:
        # Validate tickers: user sometimes pastes long natural-language text
        valid = []
        for t in req.tickers:
            s = t.strip().upper()
            if not s:
                continue
            # Accept common US ticker patterns up to 7 chars, letters/digits/.-
            if re.fullmatch(r"[A-Z][A-Z0-9\.\-]{0,6}", s):
                valid.append(s)
        if not valid:
            raise HTTPException(status_code=400, detail={
                "error": "No valid tickers found. Enter symbols like AAPL MSFT NVDA (space-separated).",
                "hint": "Use the 'Discover from web' box for natural-language screening, or paste a short list of symbols."
            })
        # Large lists: chunk to avoid overwhelming data source
        if len(valid) > settings.scan_max_tickers:
            raise HTTPException(status_code=400, detail={
                "error": f"Too many symbols (max {settings.scan_max_tickers}).",
                "hint": "Reduce the list or increase SCAN_MAX_TICKERS server setting."
            })
        # Inclusive defaults for quick scanner
        params = scanner.ScanParams(
            price_min=req.price_min if req.price_min is not None else 5.0,
            price_max=req.price_max if req.price_max is not None else 500.0,
            rsi_min=req.rsi_min if req.rsi_min is not None else 40.0,
            rsi_max=req.rsi_max if req.rsi_max is not None else 70.0,
            vol_factor_min=req.vol_factor_min if req.vol_factor_min is not None else 1.0,
            breakout_lookback=req.breakout_lookback if req.breakout_lookback is not None else 20,
            min_avg_volume=req.min_avg_volume if req.min_avg_volume is not None else 200_000,
            top_n=req.top_n if req.top_n is not None else 3,
            min_range_pct=req.min_range_pct if req.min_range_pct is not None else 0.04,
            require_breakout=False,
            require_vol_surge=False,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        if len(valid) <= settings.scan_batch_size:
            result = await scanner.scan_universe(valid, params)
        else:
            # Chunk and aggregate
            agg_picks = []
            for i in range(0, len(valid), settings.scan_batch_size):
                chunk = valid[i:i+settings.scan_batch_size]
                r = await scanner.scan_universe(chunk, params)
                if isinstance(r, dict) and r.get('picks'):
                    agg_picks.extend(r['picks'])
            # Sort and trim
            agg_picks.sort(key=lambda x: (x['volume'] / max(1, x['avg_volume_20'] or 1)), reverse=True)
            result = {"count": min(len(agg_picks), params.top_n), "picks": agg_picks[: params.top_n]}

        # If nothing matched, relax constraints and retry once so UI shows something actionable
        if not result.get('picks'):
            relaxed = scanner.ScanParams(
                price_min=min(5.0, params.price_min or 5.0),
                price_max=max(1000.0, params.price_max or 1000.0),
                rsi_min=35.0,
                rsi_max=85.0,
                vol_factor_min=0.8,
                breakout_lookback=10,
                min_avg_volume=max(150_000, params.min_avg_volume or 150_000),
                top_n=max(5, params.top_n or 5),
                period=params.period,
                interval=params.interval,
                min_range_pct=min(0.03, params.min_range_pct or 0.05),
                require_breakout=False,
                require_vol_surge=False,
                use_intraday=getattr(params, 'use_intraday', False),
            )
            if len(valid) <= settings.scan_batch_size:
                result = await scanner.scan_universe(valid, relaxed)
            else:
                agg_picks = []
                for i in range(0, len(valid), settings.scan_batch_size):
                    chunk = valid[i:i+settings.scan_batch_size]
                    r = await scanner.scan_universe(chunk, relaxed)
                    if isinstance(r, dict) and r.get('picks'):
                        agg_picks.extend(r['picks'])
                agg_picks.sort(key=lambda x: (x['volume'] / max(1, x['avg_volume_20'] or 1)), reverse=True)
                result = {"count": min(len(agg_picks), relaxed.top_n), "picks": agg_picks[: relaxed.top_n]}
        if 'error' in result:
            raise HTTPException(status_code=400, detail=result)
        # Ensure debug field is always present to satisfy response_model
        if 'debug' not in result:
            result['debug'] = {}
        return StockScanResponse(**result)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error scanning stocks: {e}")
        raise HTTPException(status_code=500, detail="Error scanning stocks")

@api_router.post("/discover-stocks", response_model=DiscoverStocksResponse)
async def discover_stocks(req: DiscoverStocksRequest):
    """Discover tickers from the web (Bing News) and scan them for the setup.

    Enhancement: If Bing is unavailable or returns no items, fall back to Nasdaq Market Activity
    (most active, top gainers/losers, retail top 5). This ensures the News page can still surface
    fresh tickers and a source link without external API keys.
    """
    try:
        items = []
        srcs: list[Source] = []
        tickers: list[str] = []
        bing_err = None
        # Try Bing first (if configured)
        try:
            items = await news_search.bing_news_search(req.query)
            tks, src_pairs = news_search.extract_tickers(items)
            tickers = tks
            srcs = [Source(title=s['title'], url=s['url']) for s in src_pairs[:10]]
        except Exception as e:
            bing_err = e
        # Fallback to Nasdaq Market Activity when Bing unavailable or yielded no tickers
        if not tickers:
            try:
                act = await nasdaq_activity()
                seen = set()
                for seq in (act.most_active, act.top_gainers, act.top_losers, act.retail_top5):
                    for it in (seq or []):
                        if it.ticker and it.ticker not in seen:
                            seen.add(it.ticker)
                            tickers.append(it.ticker)
                # Add a canonical source entry for transparency
                srcs.append(Source(title='Nasdaq Market Activity', url='https://www.nasdaq.com/market-activity'))
            except Exception:
                # If even fallback fails and Bing had an explicit error, surface it
                if bing_err:
                    raise HTTPException(status_code=400, detail={"error": str(bing_err), "hint": "Set BING_API_KEY env var."})
        if not tickers:
            # No sources; return empty but not an error
            return DiscoverStocksResponse(query=req.query, picks=[], sources=srcs)
        params = scanner.ScanParams(
            price_min=req.price_min or 10.0,
            price_max=req.price_max or 100.0,
            rsi_min=req.rsi_min or 50.0,
            rsi_max=req.rsi_max or 70.0,
            vol_factor_min=req.vol_factor_min or 1.2,
            breakout_lookback=req.breakout_lookback or 20,
            min_avg_volume=req.min_avg_volume or 500_000,
            top_n=req.top_n or 3,
            min_range_pct=req.min_range_pct or 0.05,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        scan = await scanner.scan_universe(tickers, params)
        picks = [StockPick(**p) for p in scan.get('picks', [])]
        # Merge any earlier discovered sources; de-dup by URL
        all_srcs: list[Source] = []
        seen_urls = set()
        for s in srcs:
            if s.url and s.url not in seen_urls:
                seen_urls.add(s.url)
                all_srcs.append(s)
        return DiscoverStocksResponse(query=req.query, picks=picks, sources=all_srcs)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error discovering stocks: {e}")
        raise HTTPException(status_code=500, detail="Error discovering stocks")

def _setup_sources_for(ticker: str) -> List[Source]:
    base = ticker.upper()
    return [
        Source(title=f"Chart overview for {base} (StockCharts)", url=f"https://stockcharts.com/h-sc/ui?s={base}"),
        Source(title=f"Yahoo Finance {base}", url=f"https://finance.yahoo.com/quote/{base}"),
        Source(title=f"Finviz {base}", url=f"https://finviz.com/quote.ashx?t={base}"),
    Source(title=f"ChartMill {base}", url=f"https://www.chartmill.com/stock/quote/{base}"),
    Source(title=f"StockInvest {base}", url=f"https://stockinvest.us/technical-analysis/{base}"),
    ]

def _format_breakout_setup(p: dict) -> str:
    price = p.get('last_price')
    rsi = p.get('rsi14')
    vol = p.get('volume')
    avgv = p.get('avg_volume_20')
    bo = p.get('breakout_level')
    atr = p.get('atr14')
    sma20 = p.get('sma20')
    sma50 = p.get('sma50')
    # Use provided plan levels if present (computed upstream)
    entry_low = p.get('entry_low')
    entry_high = p.get('entry_high')
    stop = p.get('stop_loss')
    t1 = p.get('target1')
    t2 = p.get('target2')
    rr1 = p.get('rr1')
    rr2 = p.get('rr2')

    parts = []
    if bo and price:
        parts.append(f"Broke above {bo:.2f} with price now ${price:.2f}.")
    if vol and avgv:
        parts.append(f"Today volume {vol:,} vs Avg20 {avgv:,} (surge {(vol/max(1,avgv)):.2f}×).")
    if rsi:
        parts.append(f"RSI14 {rsi:.1f} (50–70 constructive).")
    if sma20 and sma50 and price:
        trend = "above" if price > max(sma20, sma50) else "below"
        parts.append(f"Trend {trend} 20/50-DMA (SMA20 {sma20:.2f}, SMA50 {sma50:.2f}).")
    if atr:
        parts.append(f"ATR14 {atr:.2f} to size risk;")
    # Extra indicators
    rng = p.get('range_pct')
    if rng is not None:
        parts.append(f"Daily range {(rng*100):.1f}% (intraday opportunity).")
    gap = p.get('gap_pct')
    if gap is not None and abs(gap) >= 0.03:
        parts.append(f"Gap {(gap*100):.1f}% vs prior close (news/earnings catalyst).")
    macd = p.get('macd'); macds = p.get('macd_signal')
    if macd is not None and macds is not None:
        cross = "bullish" if macd > macds else "bearish"
        parts.append(f"MACD {cross} vs signal.")
    if entry_low and entry_high and stop and t1 and t2:
        parts.append(
            f"Plan: entry ${entry_low:.2f}–${entry_high:.2f}, stop ${stop:.2f}, targets ${t1:.2f}/${t2:.2f}."
            + (f" R:R ≈ {rr1:.1f}/{rr2:.1f}." if rr1 and rr2 else "")
        )
    return " ".join(parts)

# --------------------
# Levels and Admin endpoints (moved earlier to ensure registration)
# --------------------

 

class LevelsRequest(BaseModel):
    ticker: str
    use_intraday: Optional[bool] = None

class LevelsResponse(BaseModel):
    ticker: str
    last_price: float
    as_of: Optional[str] = None
    data_mode: Optional[str] = None
    breakout_level: Optional[float] = None
    atr14: Optional[float] = None
    rsi14: Optional[float] = None
    sma20: Optional[float] = None
    sma50: Optional[float] = None
    prev_high: Optional[float] = None
    prev_low: Optional[float] = None
    prev_close: Optional[float] = None
    pivot_p: Optional[float] = None
    pivot_r1: Optional[float] = None
    pivot_r2: Optional[float] = None
    pivot_s1: Optional[float] = None
    pivot_s2: Optional[float] = None
    swing_low_10: Optional[float] = None

@api_router.post("/levels", response_model=LevelsResponse)
async def get_levels(req: LevelsRequest):
    """Return raw technical levels for a single ticker for debugging alignment issues."""
    try:
        t = req.ticker.strip().upper()
        if not t or not re.fullmatch(r"[A-Z][A-Z0-9\.-]{0,6}", t):
            raise HTTPException(status_code=400, detail="Invalid ticker")
        params = scanner.ScanParams(
            price_min=0.0,
            price_max=1e9,
            rsi_min=0.0,
            rsi_max=100.0,
            vol_factor_min=0.0,
            breakout_lookback=20,
            min_avg_volume=0,
            top_n=1,
            min_range_pct=0.0,
            require_breakout=False,
            require_vol_surge=False,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        res = await scanner.scan_universe([t], params)
        picks = res.get('picks') or []
        if not picks:
            raise HTTPException(status_code=404, detail="No data for ticker")
        p = picks[0]
        return LevelsResponse(
            ticker=t,
            last_price=p.get('last_price'),
            as_of=p.get('as_of'),
            data_mode=p.get('data_mode'),
            breakout_level=p.get('breakout_level'),
            atr14=p.get('atr14'),
            rsi14=p.get('rsi14'),
            sma20=p.get('sma20'),
            sma50=p.get('sma50'),
            prev_high=p.get('prev_high'),
            prev_low=p.get('prev_low'),
            prev_close=p.get('prev_close'),
            pivot_p=p.get('pivot_p'),
            pivot_r1=p.get('pivot_r1'),
            pivot_r2=p.get('pivot_r2'),
            pivot_s1=p.get('pivot_s1'),
            pivot_s2=p.get('pivot_s2'),
            swing_low_10=p.get('swing_low_10'),
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting levels: {e}")
        raise HTTPException(status_code=500, detail="Error getting levels")

class LLMUpdateRequest(BaseModel):
    provider: str  # 'openai' | 'mock'
    model: Optional[str] = None

@admin_router.post("/llm")
async def update_llm(req: LLMUpdateRequest):
    """Switch the LLM provider/model at runtime. Returns current status."""
    global llm
    try:
        prov = req.provider.lower()
        if prov == 'mock':
            llm = MockLLM()
        elif prov == 'openai':
            key = settings.openai_api_key
            if not key:
                raise HTTPException(status_code=400, detail="OPENAI_API_KEY not configured")
            model = req.model or settings.openai_model
            llm = OpenAILLM(api_key=key, model=model)
        else:
            raise HTTPException(status_code=400, detail="provider must be 'openai' or 'mock'")
        return {"provider": type(llm).__name__, "model": getattr(llm, 'model', None)}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update LLM: {e}")
        raise HTTPException(status_code=500, detail="Failed to update LLM")

class WeightsUpdateRequest(BaseModel):
    weights: dict

@admin_router.get("/weights")
async def get_weights():
    """Return current ranking weights used by the scanner."""
    try:
        return {"weights": scanner.get_weights()}
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to retrieve weights")

@admin_router.post("/weights")
async def update_weights(req: WeightsUpdateRequest):
    """Update ranking weights (partial or full). Unknown keys ignored."""
    try:
        if not isinstance(req.weights, dict):
            raise HTTPException(status_code=400, detail="weights must be an object")
        updated = scanner.update_weights(req.weights)
        return {"weights": updated}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to update weights")

# ---------------- Alerts feature (moved earlier so routes register before include_router) ----------------
from dataclasses import dataclass

@dataclass
class Alert:
    id: str
    symbol: str
    type: str  # price_cross | pct_change | atr_move
    params: dict
    created_at: datetime
    triggered_at: datetime | None = None
    last_value: float | None = None

ALERTS: dict[str, Alert] = {}

class CreateAlertRequest(BaseModel):
    symbol: str
    type: str
    params: dict

class AlertResponse(BaseModel):
    id: str
    symbol: str
    type: str
    params: dict
    created_at: datetime
    triggered_at: datetime | None
    last_value: float | None

    @staticmethod
    def from_alert(a: Alert):
        return AlertResponse(id=a.id, symbol=a.symbol, type=a.type, params=a.params, created_at=a.created_at, triggered_at=a.triggered_at, last_value=a.last_value)

PRICE_TYPES = { 'price_cross', 'pct_change', 'atr_move' }

def evaluate_alerts():  # unified evaluation
    if not ALERTS:
        return
    rows = { r['ticker']: r for r in STOCK_SERVICE.list_state() }
    # We may need ATR; attempt to fetch from internal data
    for a in ALERTS.values():
        sym = a.symbol
        row = rows.get(sym)
        if not row:
            continue
        price = row.get('last_close')
        if price is None:
            continue
        a.last_value = price
        if a.triggered_at:
            continue  # already triggered
        p = a.params or {}
        now = datetime.utcnow()
        try:
            if a.type == 'price_cross':
                target = float(p.get('target'))
                direction = p.get('direction', 'above')
                if direction == 'above' and price >= target:
                    a.triggered_at = now
                elif direction == 'below' and price <= target:
                    a.triggered_at = now
            elif a.type == 'pct_change':
                base = float(p.get('base'))
                pct = float(p.get('pct'))
                if base != 0:
                    change = abs((price - base) / base)
                    if change >= pct:
                        a.triggered_at = now
            elif a.type == 'atr_move':
                base = float(p.get('base'))
                atr_mult = float(p.get('atr_mult'))
                # Retrieve ATR14 from data if available
                df = STOCK_SERVICE.data.get(sym)
                atr_val = None
                if df is not None and not df.empty and 'ATR14' in df.columns:
                    atr_val = float(df['ATR14'].iloc[-1])
                if atr_val and atr_val > 0:
                    move = (price - base) / atr_val
                    direction = p.get('direction', 'up')
                    if direction == 'up' and move >= atr_mult:
                        a.triggered_at = now
                    elif direction == 'down' and (-move) >= atr_mult:
                        a.triggered_at = now
        except Exception:
            continue

@api_router.post('/stock/alerts')
async def create_alert(req: CreateAlertRequest):
    sym = req.symbol.upper()
    if req.condition not in ('price_above','price_below','rsi_over','rsi_under'):
        raise HTTPException(status_code=400, detail='invalid condition')
    rec = {
        'id': 0,  # placeholder until DB insert assigns
        'symbol': sym,
        'condition': req.condition,
        'value': float(req.value),
        'note': req.note,
        'created_at': datetime.utcnow().isoformat()+'Z',
        'triggered_at': None
    }
    _alerts_db_insert(rec)
    _ALERTS.append(rec)
    return AlertResponse.from_alert(alert)

@api_router.get('/stock/alerts')
async def list_alerts(include_inactive: bool = True):
    rows = _ALERTS if include_inactive else [a for a in _ALERTS if not a['triggered_at']]
    return {'alerts': rows}

@api_router.delete('/stock/alerts/{alert_id}')
async def delete_alert(alert_id: int):
    found = None
    for a in list(_ALERTS):
        if a.get('id') == alert_id:
            found = a; break
    if not found:
        raise HTTPException(status_code=404, detail='Alert not found')
    try:
        import sqlite3
        with sqlite3.connect(_alerts_db_path()) as conn:
            cur = conn.cursor()
            cur.execute('DELETE FROM stock_alerts WHERE id=?', (alert_id,))
            conn.commit()
    except Exception as e:
        logger.warning(f'Failed DB delete alert {alert_id}: {e}')
    try:
        _ALERTS.remove(found)
    except Exception:
        pass
    return {'deleted': True, 'id': alert_id}

class AlertEdit(_AlertBM):
    condition: str | None = None
    value: float | None = None
    note: str | None = None

@api_router.patch('/stock/alerts/{alert_id}')
async def edit_alert(alert_id: int, patch: AlertEdit):
    # locate alert
    target = None
    for a in _ALERTS:
        if a.get('id') == alert_id:
            target = a; break
    if not target:
        raise HTTPException(status_code=404, detail='alert not found')
    updates: dict = {}
    if patch.condition is not None:
        if patch.condition not in ('price_above','price_below','rsi_over','rsi_under'):
            raise HTTPException(status_code=400, detail='invalid condition')
        target['condition'] = patch.condition; updates['condition'] = patch.condition
    if patch.value is not None:
        target['value'] = patch.value; updates['value'] = patch.value
    if patch.note is not None:
        target['note'] = patch.note; updates['note'] = patch.note
    if updates:
        _alerts_db_update(alert_id, updates)
    return {'updated': True, 'alert': target, 'fields': list(updates.keys())}

@api_router.get('/stock/alerts/poll')
async def poll_alerts():
    triggered = []
    for a in _ALERTS:
        if a['triggered_at']:
            continue
        if _evaluate_alert(a):
            ts = datetime.utcnow().isoformat()+'Z'
            a['triggered_at'] = ts
            triggered.append(a)
            if a.get('id'):
                _alerts_db_mark_triggered(a['id'], ts)
    return {'triggered': triggered, 'active': [x for x in _ALERTS if not x['triggered_at']]}

@api_router.websocket('/stock/alerts/ws')
async def alerts_ws(ws: WebSocket):  # pragma: no cover
    await ws.accept()
    _ALERT_WS_CONNECTIONS.append(ws)
    try:
        await ws.send_json({'type':'alerts.init','active':[a for a in _ALERTS if not a['triggered_at']]})
        while True:
            # No client messages required; keep connection alive
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        try:
            _ALERT_WS_CONNECTIONS.remove(ws)
        except Exception:
            pass

@api_router.get('/stock/backtest/{symbol}')
async def stock_backtest(symbol: str):
    return run_stock_backtest(symbol)

class StockIngestRequest(BaseModel):
    picks: List[dict]

@api_router.post('/stock/ingest_scan')
async def stock_ingest_scan(req: StockIngestRequest):
    # Allow passing the picks array from FIN-C scan or narrative setups to seed last_close/rsi/atr
    if not isinstance(req.picks, list) or not req.picks:
        raise HTTPException(status_code=400, detail='picks list required')
    STOCK_SERVICE.ingest_scan_snapshot(req.picks)
    return {'ingested': len(req.picks)}

@api_router.post("/search", response_model=SearchResponse)
async def search(request: SearchRequest, background_tasks: BackgroundTasks):
    """Perform AI-powered search"""
    try:
        # Create or get session
        session_id = request.session_id or str(uuid.uuid4())
        
        # Get conversation history for context
        conversation_history = []
        if request.session_id:
            if USE_IN_MEMORY:
                session_doc = in_memory_sessions.get(request.session_id)
                if session_doc:
                    conversation_history = [
                        f"Q: {search['question']}\nA: {search['answer'][:200]}..."
                        for search in session_doc.get('searches', [])[-3:]
                    ]
            else:
                session_doc = await db.sessions.find_one({"id": request.session_id})
                if session_doc:
                    conversation_history = [
                        f"Q: {search['question']}\nA: {search['answer'][:200]}..." 
                        for search in session_doc.get('searches', [])[-3:]  # Last 3 exchanges
                    ]
        
        # Optional per-request override of provider/model
        global llm
        old_llm = llm
        if request.llm_provider or request.model:
            try:
                if request.llm_provider and request.llm_provider.lower() == 'mock':
                    llm = MockLLM()
                elif request.llm_provider and request.llm_provider.lower() == 'openai':
                    key = settings.openai_api_key
                    model = request.model or settings.openai_model
                    if not key:
                        raise ValueError("OPENAI_API_KEY is not set")
                    llm = OpenAILLM(api_key=key, model=model)
                elif request.model:
                    # Change only the model for current provider if supported
                    if hasattr(llm, 'set_model'):
                        llm.set_model(request.model)  # type: ignore
            except Exception as _e:
                logger.warning(f"Per-request LLM override failed: {_e}; using existing provider")
        # Perform AI search
        search_response = await perform_ai_search(request.query, session_id, conversation_history)
        # Restore provider after request-specific override
        llm = old_llm
        
        # Optionally summarize sources by fetching content and using OpenAI
        if request.summarize_sources:
            try:
                search_response.sources = await enrich_sources_with_summaries(
                    search_response.sources,
                    request.query
                )
                # Aggregate a combined sources summary
                search_response.sources_summary = await aggregate_sources_summary(
                    search_response.sources,
                    request.query,
                )
            except Exception:
                logger.warning("Source summarization failed; continuing without summaries.")
        
        # Save search result in background
        background_tasks.add_task(save_search_result, search_response, session_id)
        
        return search_response
        
    except Exception as e:
        logger.error(f"Error in search endpoint: {str(e)}")
        raise HTTPException(status_code=500, detail="Internal server error during search")

@api_router.post("/scan-stocks", response_model=StockScanResponse)
async def scan_stocks(req: StockScanRequest):
    """Scan a list of tickers for breakout, RSI, and volume criteria."""
    try:
        # Validate tickers: user sometimes pastes long natural-language text
        valid = []
        for t in req.tickers:
            s = t.strip().upper()
            if not s:
                continue
            # Accept common US ticker patterns up to 7 chars, letters/digits/.-
            if re.fullmatch(r"[A-Z][A-Z0-9\.\-]{0,6}", s):
                valid.append(s)
        if not valid:
            raise HTTPException(status_code=400, detail={
                "error": "No valid tickers found. Enter symbols like AAPL MSFT NVDA (space-separated).",
                "hint": "Use the 'Discover from web' box for natural-language screening, or paste a short list of symbols."
            })
        # Large lists: chunk to avoid overwhelming data source
        if len(valid) > settings.scan_max_tickers:
            raise HTTPException(status_code=400, detail={
                "error": f"Too many symbols (max {settings.scan_max_tickers}).",
                "hint": "Reduce the list or increase SCAN_MAX_TICKERS server setting."
            })
        # Inclusive defaults for quick scanner
        params = scanner.ScanParams(
            price_min=req.price_min if req.price_min is not None else 5.0,
            price_max=req.price_max if req.price_max is not None else 500.0,
            rsi_min=req.rsi_min if req.rsi_min is not None else 40.0,
            rsi_max=req.rsi_max if req.rsi_max is not None else 70.0,
            vol_factor_min=req.vol_factor_min if req.vol_factor_min is not None else 1.0,
            breakout_lookback=req.breakout_lookback if req.breakout_lookback is not None else 20,
            min_avg_volume=req.min_avg_volume if req.min_avg_volume is not None else 200_000,
            top_n=req.top_n if req.top_n is not None else 3,
            min_range_pct=req.min_range_pct if req.min_range_pct is not None else 0.04,
            require_breakout=False,
            require_vol_surge=False,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        if len(valid) <= settings.scan_batch_size:
            result = await scanner.scan_universe(valid, params)
        else:
            # Chunk and aggregate
            agg_picks = []
            for i in range(0, len(valid), settings.scan_batch_size):
                chunk = valid[i:i+settings.scan_batch_size]
                r = await scanner.scan_universe(chunk, params)
                if isinstance(r, dict) and r.get('picks'):
                    agg_picks.extend(r['picks'])
            # Sort and trim
            agg_picks.sort(key=lambda x: (x['volume'] / max(1, x['avg_volume_20'] or 1)), reverse=True)
            result = {"count": min(len(agg_picks), params.top_n), "picks": agg_picks[: params.top_n]}

        # If nothing matched, relax constraints and retry once so UI shows something actionable
        if not result.get('picks'):
            relaxed = scanner.ScanParams(
                price_min=min(5.0, params.price_min or 5.0),
                price_max=max(1000.0, params.price_max or 1000.0),
                rsi_min=35.0,
                rsi_max=85.0,
                vol_factor_min=0.8,
                breakout_lookback=10,
                min_avg_volume=max(150_000, params.min_avg_volume or 150_000),
                top_n=max(5, params.top_n or 5),
                period=params.period,
                interval=params.interval,
                min_range_pct=min(0.03, params.min_range_pct or 0.05),
                require_breakout=False,
                require_vol_surge=False,
                use_intraday=getattr(params, 'use_intraday', False),
            )
            if len(valid) <= settings.scan_batch_size:
                result = await scanner.scan_universe(valid, relaxed)
            else:
                agg_picks = []
                for i in range(0, len(valid), settings.scan_batch_size):
                    chunk = valid[i:i+settings.scan_batch_size]
                    r = await scanner.scan_universe(chunk, relaxed)
                    if isinstance(r, dict) and r.get('picks'):
                        agg_picks.extend(r['picks'])
                agg_picks.sort(key=lambda x: (x['volume'] / max(1, x['avg_volume_20'] or 1)), reverse=True)
                result = {"count": min(len(agg_picks), relaxed.top_n), "picks": agg_picks[: relaxed.top_n]}
        if 'error' in result:
            raise HTTPException(status_code=400, detail=result)
        # Ensure debug field is always present to satisfy response_model
        if 'debug' not in result:
            result['debug'] = {}
        return StockScanResponse(**result)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error scanning stocks: {e}")
        raise HTTPException(status_code=500, detail="Error scanning stocks")

@api_router.post("/discover-stocks", response_model=DiscoverStocksResponse)
async def discover_stocks(req: DiscoverStocksRequest):
    """Discover tickers from the web (Bing News) and scan them for the setup.

    Enhancement: If Bing is unavailable or returns no items, fall back to Nasdaq Market Activity
    (most active, top gainers/losers, retail top 5). This ensures the News page can still surface
    fresh tickers and a source link without external API keys.
    """
    try:
        items = []
        srcs: list[Source] = []
        tickers: list[str] = []
        bing_err = None
        # Try Bing first (if configured)
        try:
            items = await news_search.bing_news_search(req.query)
            tks, src_pairs = news_search.extract_tickers(items)
            tickers = tks
            srcs = [Source(title=s['title'], url=s['url']) for s in src_pairs[:10]]
        except Exception as e:
            bing_err = e
        # Fallback to Nasdaq Market Activity when Bing unavailable or yielded no tickers
        if not tickers:
            try:
                act = await nasdaq_activity()
                seen = set()
                for seq in (act.most_active, act.top_gainers, act.top_losers, act.retail_top5):
                    for it in (seq or []):
                        if it.ticker and it.ticker not in seen:
                            seen.add(it.ticker)
                            tickers.append(it.ticker)
                # Add a canonical source entry for transparency
                srcs.append(Source(title='Nasdaq Market Activity', url='https://www.nasdaq.com/market-activity'))
            except Exception:
                # If even fallback fails and Bing had an explicit error, surface it
                if bing_err:
                    raise HTTPException(status_code=400, detail={"error": str(bing_err), "hint": "Set BING_API_KEY env var."})
        if not tickers:
            # No sources; return empty but not an error
            return DiscoverStocksResponse(query=req.query, picks=[], sources=srcs)
        params = scanner.ScanParams(
            price_min=req.price_min or 10.0,
            price_max=req.price_max or 100.0,
            rsi_min=req.rsi_min or 50.0,
            rsi_max=req.rsi_max or 70.0,
            vol_factor_min=req.vol_factor_min or 1.2,
            breakout_lookback=req.breakout_lookback or 20,
            min_avg_volume=req.min_avg_volume or 500_000,
            top_n=req.top_n or 3,
            min_range_pct=req.min_range_pct or 0.05,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        scan = await scanner.scan_universe(tickers, params)
        picks = [StockPick(**p) for p in scan.get('picks', [])]
        # Merge any earlier discovered sources; de-dup by URL
        all_srcs: list[Source] = []
        seen_urls = set()
        for s in srcs:
            if s.url and s.url not in seen_urls:
                seen_urls.add(s.url)
                all_srcs.append(s)
        return DiscoverStocksResponse(query=req.query, picks=picks, sources=all_srcs)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error discovering stocks: {e}")
        raise HTTPException(status_code=500, detail="Error discovering stocks")

def _setup_sources_for(ticker: str) -> List[Source]:
    base = ticker.upper()
    return [
        Source(title=f"Chart overview for {base} (StockCharts)", url=f"https://stockcharts.com/h-sc/ui?s={base}"),
        Source(title=f"Yahoo Finance {base}", url=f"https://finance.yahoo.com/quote/{base}"),
        Source(title=f"Finviz {base}", url=f"https://finviz.com/quote.ashx?t={base}"),
    Source(title=f"ChartMill {base}", url=f"https://www.chartmill.com/stock/quote/{base}"),
    Source(title=f"StockInvest {base}", url=f"https://stockinvest.us/technical-analysis/{base}"),
    ]

def _format_breakout_setup(p: dict) -> str:
    price = p.get('last_price')
    rsi = p.get('rsi14')
    vol = p.get('volume')
    avgv = p.get('avg_volume_20')
    bo = p.get('breakout_level')
    atr = p.get('atr14')
    sma20 = p.get('sma20')
    sma50 = p.get('sma50')
    # Use provided plan levels if present (computed upstream)
    entry_low = p.get('entry_low')
    entry_high = p.get('entry_high')
    stop = p.get('stop_loss')
    t1 = p.get('target1')
    t2 = p.get('target2')
    rr1 = p.get('rr1')
    rr2 = p.get('rr2')

    parts = []
    if bo and price:
        parts.append(f"Broke above {bo:.2f} with price now ${price:.2f}.")
    if vol and avgv:
        parts.append(f"Today volume {vol:,} vs Avg20 {avgv:,} (surge {(vol/max(1,avgv)):.2f}×).")
    if rsi:
        parts.append(f"RSI14 {rsi:.1f} (50–70 constructive).")
    if sma20 and sma50 and price:
        trend = "above" if price > max(sma20, sma50) else "below"
        parts.append(f"Trend {trend} 20/50-DMA (SMA20 {sma20:.2f}, SMA50 {sma50:.2f}).")
    if atr:
        parts.append(f"ATR14 {atr:.2f} to size risk;")
    # Extra indicators
    rng = p.get('range_pct')
    if rng is not None:
        parts.append(f"Daily range {(rng*100):.1f}% (intraday opportunity).")
    gap = p.get('gap_pct')
    if gap is not None and abs(gap) >= 0.03:
        parts.append(f"Gap {(gap*100):.1f}% vs prior close (news/earnings catalyst).")
    macd = p.get('macd'); macds = p.get('macd_signal')
    if macd is not None and macds is not None:
        cross = "bullish" if macd > macds else "bearish"
        parts.append(f"MACD {cross} vs signal.")
    if entry_low and entry_high and stop and t1 and t2:
        parts.append(
            f"Plan: entry ${entry_low:.2f}–${entry_high:.2f}, stop ${stop:.2f}, targets ${t1:.2f}/${t2:.2f}."
            + (f" R:R ≈ {rr1:.1f}/{rr2:.1f}." if rr1 and rr2 else "")
        )
    return " ".join(parts)

# --------------------
# Levels and Admin endpoints (moved earlier to ensure registration)
# --------------------

 

class LevelsRequest(BaseModel):
    ticker: str
    use_intraday: Optional[bool] = None

class LevelsResponse(BaseModel):
    ticker: str
    last_price: float
    as_of: Optional[str] = None
    data_mode: Optional[str] = None
    breakout_level: Optional[float] = None
    atr14: Optional[float] = None
    rsi14: Optional[float] = None
    sma20: Optional[float] = None
    sma50: Optional[float] = None
    prev_high: Optional[float] = None
    prev_low: Optional[float] = None
    prev_close: Optional[float] = None
    pivot_p: Optional[float] = None
    pivot_r1: Optional[float] = None
    pivot_r2: Optional[float] = None
    pivot_s1: Optional[float] = None
    pivot_s2: Optional[float] = None
    swing_low_10: Optional[float] = None

@api_router.post("/levels", response_model=LevelsResponse)
async def get_levels(req: LevelsRequest):
    """Return raw technical levels for a single ticker for debugging alignment issues."""
    try:
        t = req.ticker.strip().upper()
        if not t or not re.fullmatch(r"[A-Z][A-Z0-9\.-]{0,6}", t):
            raise HTTPException(status_code=400, detail="Invalid ticker")
        params = scanner.ScanParams(
            price_min=0.0,
            price_max=1e9,
            rsi_min=0.0,
            rsi_max=100.0,
            vol_factor_min=0.0,
            breakout_lookback=20,
            min_avg_volume=0,
            top_n=1,
            min_range_pct=0.0,
            require_breakout=False,
            require_vol_surge=False,
            use_intraday=bool(req.use_intraday) if req.use_intraday is not None else False,
        )
        res = await scanner.scan_universe([t], params)
        picks = res.get('picks') or []
        if not picks:
            raise HTTPException(status_code=404, detail="No data for ticker")
        p = picks[0]
        return LevelsResponse(
            ticker=t,
            last_price=p.get('last_price'),
            as_of=p.get('as_of'),
            data_mode=p.get('data_mode'),
            breakout_level=p.get('breakout_level'),
            atr14=p.get('atr14'),
            rsi14=p.get('rsi14'),
            sma20=p.get('sma20'),
            sma50=p.get('sma50'),
            prev_high=p.get('prev_high'),
            prev_low=p.get('prev_low'),
            prev_close=p.get('prev_close'),
            pivot_p=p.get('pivot_p'),
            pivot_r1=p.get('pivot_r1'),
            pivot_r2=p.get('pivot_r2'),
            pivot_s1=p.get('pivot_s1'),
            pivot_s2=p.get('pivot_s2'),
            swing_low_10=p.get('swing_low_10'),
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting levels: {e}")
        raise HTTPException(status_code=500, detail="Error getting levels")

class LLMUpdateRequest(BaseModel):
    provider: str  # 'openai' | 'mock'
    model: Optional[str] = None

@admin_router.post("/llm")
async def update_llm(req: LLMUpdateRequest):
    """Switch the LLM provider/model at runtime. Returns current status."""
    global llm
    try:
        prov = req.provider.lower()
        if prov == 'mock':
            llm = MockLLM()
        elif prov == 'openai':
            key = settings.openai_api_key
            if not key:
                raise HTTPException(status_code=400, detail="OPENAI_API_KEY not configured")
            model = req.model or settings.openai_model
            llm = OpenAILLM(api_key=key, model=model)
        else:
            raise HTTPException(status_code=400, detail="provider must be 'openai' or 'mock'")
        return {"provider": type(llm).__name__, "model": getattr(llm, 'model', None)}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to update LLM: {e}")
        raise HTTPException(status_code=500, detail="Failed to update LLM")

class WeightsUpdateRequest(BaseModel):
    weights: dict

@admin_router.get("/weights")
async def get_weights():
    """Return current ranking weights used by the scanner."""
    try:
        return {"weights": scanner.get_weights()}
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to retrieve weights")

@admin_router.post("/weights")
async def update_weights(req: WeightsUpdateRequest):
    """Update ranking weights (partial or full). Unknown keys ignored."""
    try:
        if not isinstance(req.weights, dict):
            raise HTTPException(status_code=400, detail="weights must be an object")
        updated = scanner.update_weights(req.weights)
        return {"weights": updated}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to update weights")

# ---------------- Alerts feature (moved earlier so routes register before include_router) ----------------
from dataclasses import dataclass

@dataclass
class Alert:
    id: str
    symbol: str
    type: str  # price_cross | pct_change | atr_move
    params: dict
    created_at: datetime
    triggered_at: datetime | None = None
    last_value: float | None = None

ALERTS: dict[str, Alert] = {}

class CreateAlertRequest(BaseModel):
    symbol: str
    type: str
    params: dict

class AlertResponse(BaseModel):
    id: str
    symbol: str
    type: str
    params: dict
    created_at: datetime
    triggered_at: datetime | None
    last_value: float | None

    @staticmethod
    def from_alert(a: Alert):
        return AlertResponse(id=a.id, symbol=a.symbol, type=a.type, params=a.params, created_at=a.created_at, triggered_at=a.triggered_at, last_value=a.last_value)

PRICE_TYPES = { 'price_cross', 'pct_change', 'atr_move' }

def evaluate_alerts():  # unified evaluation
    if not ALERTS:
        return
    rows = { r['ticker']: r for r in STOCK_SERVICE.list_state() }
    # We may need ATR; attempt to fetch from internal data
    for a in ALERTS.values():
        sym = a.symbol
        row = rows.get(sym)
        if not row:
            continue
        price = row.get('last_close')
        if price is None:
            continue
        a.last_value = price
        if a.triggered_at:
            continue  # already triggered
        p = a.params or {}
        now = datetime.utcnow()
        try:
            if a.type == 'price_cross':
                target = float(p.get('target'))
                direction = p.get('direction', 'above')
                if direction == 'above' and price >= target:
                    a.triggered_at = now
                elif direction == 'below' and price <= target:
                    a.triggered_at = now
            elif a.type == 'pct_change':
                base = float(p.get('base'))
                pct = float(p.get('pct'))
                if base != 0:
                    change = abs((price - base) / base)
                    if change >= pct:
                        a.triggered_at = now
            elif a.type == 'atr_move':
                base = float(p.get('base'))
                atr_mult = float(p.get('atr_mult'))
                # Retrieve ATR14 from data if available
                df = STOCK_SERVICE.data.get(sym)
                atr_val = None
                if df is not None and not df.empty and 'ATR14' in df.columns:
                    atr_val = float(df['ATR14'].iloc[-1])
                if atr_val and atr_val > 0:
                    move = (price - base) / atr_val
                    direction = p.get('direction', 'up')
                    if direction == 'up' and move >= atr_mult:
                        a.triggered_at = now
                    elif direction == 'down' and (-move) >= atr_mult:
                        a.triggered_at = now
        except Exception:
            continue

@api_router.post('/stock/alerts')
async def create_alert(req: CreateAlertRequest):
    sym = req.symbol.upper()
    if req.condition not in ('price_above','price_below','rsi_over','rsi_under'):
        raise HTTPException(status_code=400, detail='invalid condition')
    rec = {
        'id': 0,  # placeholder until DB insert assigns
        'symbol': sym,
        'condition': req.condition,
        'value': float(req.value),
        'note': req.note,
        'created_at': datetime.utcnow().isoformat()+'Z',
        'triggered_at': None
    }
    _alerts_db_insert(rec)
    _ALERTS.append(rec)
    return AlertResponse.from_alert(alert)