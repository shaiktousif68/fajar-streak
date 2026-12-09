"""Fajr Streak - a simple Fajr Namaz tracker.

Backend: Flask + Supabase (PostgreSQL + Auth + Storage).
All Supabase calls are wrapped so Row Level Security applies to user data access.

Set these environment variables (see .env.example):
  SUPABASE_URL                e.g. https://xyz.supabase.co
  SUPABASE_ANON_KEY           Supabase Dashboard > Settings > API Keys (anon/public)
  SUPABASE_SERVICE_ROLE_KEY   Supabase Dashboard > Settings > API Keys
  SECRET_KEY                  long random string for Flask sessions
  FAJR_START_TIME             daily snap window start, e.g. 02:00 (user's local time)
  FAJR_DEADLINE               daily submission deadline, e.g. 06:35 (user's local time)
"""

import base64
import hmac
import io
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import re
import secrets
import threading
import time as _time
import traceback
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta, timezone
from functools import wraps
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from flask import (Flask, g, has_request_context, jsonify, redirect,
                   render_template, request, send_from_directory, session,
                   url_for)
try:
    from supabase_auth.errors import AuthApiError, AuthError, AuthRetryableError
except ImportError:  # Older supabase (<2.18.1) bundled gotrue instead of supabase_auth
    from gotrue.errors import AuthApiError, AuthError, AuthRetryableError
from PIL import Image, ImageOps
from supabase import create_client
try:
    from supabase.client import ClientOptions, SupabaseException
except ImportError:
    from supabase.client import SupabaseException
    from supabase.lib.client_options import ClientOptions
from werkzeug.middleware.proxy_fix import ProxyFix

from streaks import compute_missed_dates, compute_streaks

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

_log_formatter = logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
logger = logging.getLogger("fajr-streak")
logger.setLevel(logging.INFO)
try:
    _file_handler = RotatingFileHandler(
        os.path.join(BASE_DIR, "fajr_streak.log"),
        maxBytes=1024 * 1024,
        backupCount=2,
        encoding="utf-8",
    )
    _file_handler.setLevel(logging.INFO)
    _file_handler.setFormatter(_log_formatter)
    if not any(isinstance(h, RotatingFileHandler) for h in logger.handlers):
        logger.addHandler(_file_handler)
except OSError:
    pass

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-key-change-me-in-production")
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "true").lower() == "true",
    MAX_CONTENT_LENGTH=6 * 1024 * 1024,  # 6 MB upload limit
)


@app.before_request
def _enforce_https_behind_proxy():
    """Upgrade external plain-HTTP proxy requests to HTTPS in production."""
    if not app.config.get("SESSION_COOKIE_SECURE"):
        return None
    fwd_proto = (request.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
    host = (request.host or "").split(":")[0].strip("[]").lower()
    if fwd_proto == "http" and host not in ("localhost", "127.0.0.1", "::1"):
        https_url = request.url.replace("http://", "https://", 1)
        return redirect(https_url, code=301)
    return None

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
SUPABASE_ANON_KEY = os.environ.get("SUPABASE_ANON_KEY", "")
SUPABASE_SERVICE_ROLE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")

def _parse_hhmm(raw, default_hour, default_minute):
    val = (raw or f"{default_hour:02d}:{default_minute:02d}").strip()
    try:
        parts = val.split(":")
        h = int(parts[0])
        m = int(parts[1]) if len(parts) > 1 else 0
        if 0 <= h <= 23 and 0 <= m <= 59:
            return f"{h:02d}:{m:02d}", h, m
    except ValueError:
        pass
    return f"{default_hour:02d}:{default_minute:02d}", default_hour, default_minute


# Daily snap window in the user's local timezone ("02:00" to "06:35").
FAJR_START_TIME, START_HOUR, START_MINUTE = _parse_hhmm(os.environ.get("FAJR_START_TIME"), 2, 0)
FAJR_DEADLINE, DEADLINE_HOUR, DEADLINE_MINUTE = _parse_hhmm(os.environ.get("FAJR_DEADLINE"), 6, 35)
MAX_FRIEND_SNAP_VIEWS = 2

_mem_snap_views_lock = threading.Lock()
_mem_snap_views = {}


def _get_mem_snap_view(attendance_id, viewer_id):
    with _mem_snap_views_lock:
        return int(_mem_snap_views.get((attendance_id, viewer_id), 0))


def _set_mem_snap_view(attendance_id, viewer_id, count):
    with _mem_snap_views_lock:
        if len(_mem_snap_views) > 4000:
            _mem_snap_views.clear()
        prev = int(_mem_snap_views.get((attendance_id, viewer_id), 0))
        _mem_snap_views[(attendance_id, viewer_id)] = max(prev, int(count))

# Friend code alphabet: no 0/O/1/I to avoid confusion.
FRIEND_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
ALLOWED_IMAGE_EXT = {"png", "jpg", "jpeg", "webp"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_UPLOAD_DIM = 960  # longest edge after resize (fast mobile load)
PHOTO_TARGET_BYTES = 220 * 1024  # compact ~150-220 KB target for full mosque photos
THUMB_MAX_DIM = 320
THUMB_QUALITY = 72
PHOTO_RETENTION_DAYS = int(os.environ.get("PHOTO_RETENTION_DAYS", "30"))
CLEANUP_INTERVAL_SECONDS = 24 * 60 * 60
CLEANUP_SECRET = os.environ.get("CLEANUP_SECRET", "")


# ---------------------------------------------------------------------------
# Supabase clients
# ---------------------------------------------------------------------------
def _missing_supabase_config(require_anon=False):
    missing = []
    if not SUPABASE_URL:
        missing.append("SUPABASE_URL")
    if require_anon and not SUPABASE_ANON_KEY:
        missing.append("SUPABASE_ANON_KEY")
    if not SUPABASE_SERVICE_ROLE_KEY:
        missing.append("SUPABASE_SERVICE_ROLE_KEY")
    return missing


def _safe_err_msg(e):
    """Return a string representation of `e` with any secret values redacted."""
    msg = str(e)
    for secret in (SUPABASE_SERVICE_ROLE_KEY, SUPABASE_ANON_KEY, app.secret_key):
        if secret and secret in msg:
            msg = msg.replace(secret, "[REDACTED]")
    msg = re.sub(r"Bearer\s+[A-Za-z0-9._-]+", "Bearer [REDACTED]", msg, flags=re.IGNORECASE)
    msg = re.sub(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*\b", "[REDACTED_JWT]", msg)
    msg = re.sub(
        r"""(["']?(?:password|access_token|refresh_token|apikey|api_key)["']?\s*[:=]\s*)(?:"[^"]*"|'[^']*'|[^\s,}\]]+)""",
        r"\1[REDACTED]",
        msg,
        flags=re.IGNORECASE,
    )
    return msg


def _client_options():
    return ClientOptions(auto_refresh_token=False, persist_session=False)


def _data(res, default=None):
    """Safely extract `.data` from a Supabase response."""
    return res.data if res is not None else default


def _first(res, default=None):
    """Safely extract the first row from a `.limit(1).execute()` response."""
    rows = res.data if res is not None else None
    if isinstance(rows, list):
        return rows[0] if rows else default
    return rows if rows is not None else default


def _is_schema_or_perm_error(e):
    code = str(getattr(e, "code", "") or "")
    msg = str(e).lower()
    return code in ("42501", "PGRST205", "PGRST202") or "permission denied" in msg or "schema cache" in msg


def _is_missing_column_error(e):
    code = str(getattr(e, "code", "") or "")
    msg = str(e).lower()
    return (
        code in ("42703", "PGRST204")
        or ("column" in msg and "does not exist" in msg)
        or ("could not find" in msg and "column" in msg)
    )


def _is_transient_network_error(e):
    if isinstance(e, (TimeoutError, ConnectionError, OSError, AuthRetryableError)):
        return True
    tname = type(e).__name__.lower()
    msg = str(e).lower()
    if any(k in tname for k in ("timeout", "connect", "remoteprotocol", "readerror", "writeerror", "transport")):
        return True
    return any(
        k in msg
        for k in (
            "timed out",
            "timeout",
            "connecterror",
            "remoteprotocolerror",
            "server disconnected",
            "connection reset",
            "broken pipe",
            "readerror",
            "eof occurred",
            "temporary failure in name resolution",
        )
    )


def _close_supabase_client(client):
    for attr in ("postgrest", "auth", "storage"):
        sub = getattr(client, attr, None)
        sess = getattr(sub, "session", None) or getattr(sub, "_client", None)
        close_fn = getattr(sess, "close", None)
        if callable(close_fn):
            try:
                close_fn()
            except Exception:
                pass


def _reset_cached_user_clients():
    if not has_request_context():
        return
    user_clients = g.pop("_supabase_user_clients", None) or {}
    for client in user_clients.values():
        _close_supabase_client(client)
    auth_clients = g.pop("_supabase_auth_clients", None) or []
    for client in auth_clients:
        _close_supabase_client(client)


@app.teardown_appcontext
def _teardown_supabase_clients(_exc=None):
    if not has_request_context():
        return
    _reset_cached_user_clients()


def _jwt_role(token):
    """Best-effort inspect JWT `role` claim without exposing the key."""
    if not token or token.count(".") != 2:
        return None
    try:
        payload_b64 = token.split(".")[1]
        payload_b64 += "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64.encode("ascii")).decode("utf-8"))
        return payload.get("role")
    except Exception:
        return None


def _pin_service_role_client(client, service_key):
    """Prevent GoTrue auth state events from replacing service_role headers with a user JWT."""
    if getattr(client, "_service_role_pinned", False):
        return client
    client._get_token_header = lambda k=service_key: {"Authorization": f"Bearer {k}"}
    client._listen_to_auth_events = lambda *args, **kwargs: None
    emitters = getattr(getattr(client, "auth", None), "_state_change_emitters", None)
    if isinstance(emitters, dict):
        emitters.clear()
    client._postgrest = None
    client._storage = None
    client._service_role_pinned = True
    return client


_admin_lock = threading.Lock()
_admin_clients = {}


def get_admin():
    """Service-role client (bypasses RLS). Kept warm across requests for fast TLS/HTTP reuse."""
    missing = _missing_supabase_config()
    if missing:
        raise RuntimeError(f"Supabase is not configured (missing: {', '.join(missing)})")
    role = _jwt_role(SUPABASE_SERVICE_ROLE_KEY)
    if role and role != "service_role":
        logger.error("SUPABASE_SERVICE_ROLE_KEY has JWT role=%r instead of 'service_role'", role)
    key = (SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)
    with _admin_lock:
        client = _admin_clients.get(key)
        if client is None:
            client = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY, _client_options())
            _pin_service_role_client(client, SUPABASE_SERVICE_ROLE_KEY)
            if len(_admin_clients) > 4:
                _admin_clients.clear()
            _admin_clients[key] = client
        return client


_REAL_GET_ADMIN = get_admin


def get_auth_client():
    """Isolated Supabase Auth client (anon key) so user logins/signups never mutate `get_admin()`."""
    if get_admin is not _REAL_GET_ADMIN:
        return get_admin()
    missing = _missing_supabase_config(require_anon=True)
    if missing:
        raise RuntimeError(f"Supabase is not configured (missing: {', '.join(missing)})")
    client = create_client(SUPABASE_URL, SUPABASE_ANON_KEY, _client_options())
    if has_request_context():
        clients = getattr(g, "_supabase_auth_clients", None)
        if clients is None:
            clients = []
            g._supabase_auth_clients = clients
        clients.append(client)
    return client


def get_user_client(access_token):
    """Client bound to the user's JWT, so RLS rules are enforced."""
    missing = _missing_supabase_config(require_anon=True)
    if missing:
        raise RuntimeError(f"Supabase is not configured (missing: {', '.join(missing)})")
    if has_request_context():
        cache = getattr(g, "_supabase_user_clients", None)
        if cache is None:
            cache = {}
            g._supabase_user_clients = cache
        if access_token in cache:
            return cache[access_token]
    client = create_client(SUPABASE_URL, SUPABASE_ANON_KEY, _client_options())
    client.postgrest.auth(access_token)
    if has_request_context():
        g._supabase_user_clients[access_token] = client
    return client


def current_user():
    return session.get("user") or {}


# ---------------------------------------------------------------------------
# Token helpers
# ---------------------------------------------------------------------------
def _err_status(e):
    for attr in ("status", "status_code", "code"):
        v = getattr(e, attr, None)
        if isinstance(v, int):
            return v
    return None


def _is_expired_error(e):
    msg = str(e).lower()
    st = _err_status(e)
    if st in (401, 403):
        return True
    for kw in ("jwt", "expired", "invalid claim", "token", "invalid api key", "api key"):
        if kw in msg:
            return True
    return False


_refresh_lock = threading.Lock()
_rotated_sessions = {}


def refresh_access_token():
    """Refresh the stored Supabase access token without racing concurrent requests."""
    user = current_user()
    refresh_token = user.get("refresh_token")
    if not refresh_token:
        return False
    now = _time.monotonic()
    with _refresh_lock:
        cached = _rotated_sessions.get(refresh_token)
        if cached and cached[2] > now:
            session["user"].update(
                access_token=cached[0],
                refresh_token=cached[1],
            )
            session.modified = True
            return True
        try:
            res = get_auth_client().auth.refresh_session(refresh_token)
            sess = res.session
            if len(_rotated_sessions) > 256:
                _rotated_sessions.clear()
            _rotated_sessions[refresh_token] = (sess.access_token, sess.refresh_token, now + 30.0)
            session["user"].update(
                access_token=sess.access_token,
                refresh_token=sess.refresh_token,
            )
            session.modified = True
            return True
        except Exception as e:
            logger.warning("Token refresh failed: %s", _safe_err_msg(e))
            return False


def db_call(fn):
    """Run `fn(client)` with the user's token; refresh once on expiry and retry once on transient errors."""
    refreshed = False
    retried_net = False
    while True:
        try:
            client = get_user_client(current_user()["access_token"])
            return fn(client)
        except Exception as e:
            if not refreshed and _is_expired_error(e) and refresh_access_token():
                refreshed = True
                _reset_cached_user_clients()
                continue
            if not retried_net and _is_transient_network_error(e):
                retried_net = True
                _reset_cached_user_clients()
                _time.sleep(0.1)
                continue
            raise


ATTENDANCE_FULL_COLS = "id,attendance_date,photo_path,thumb_path,photo_expired_at,created_at"
_schema_cache_lock = threading.Lock()
_schema_fallback_until = {}


def _use_schema_fallback(flag):
    if os.environ.get("FLASK_TESTING", "").lower() == "true":
        return False
    with _schema_cache_lock:
        return _schema_fallback_until.get(flag, 0.0) > _time.monotonic()


def _mark_schema_fallback(flag, ttl=300.0):
    if os.environ.get("FLASK_TESTING", "").lower() == "true":
        return
    with _schema_cache_lock:
        _schema_fallback_until[flag] = _time.monotonic() + ttl


def _query_attendances(cols, build_fn):
    """Query `attendances` and safely fall back if `thumb_path`/`photo_expired_at` are not migrated yet."""
    has_ext = "thumb_path" in cols or "photo_expired_at" in cols
    fallback_cols = cols.replace(",thumb_path", "").replace(",photo_expired_at", "")
    if has_ext and _use_schema_fallback("att_ext"):
        return _data(db_call(lambda c: build_fn(c, fallback_cols)), []) or []
    try:
        return _data(db_call(lambda c: build_fn(c, cols)), []) or []
    except Exception as e:
        if _is_missing_column_error(e) and has_ext:
            _mark_schema_fallback("att_ext")
            return _data(db_call(lambda c: build_fn(c, fallback_cols)), []) or []
        raise

# ---------------------------------------------------------------------------
# Date / timezone helpers (a "Fajr day" is a calendar date in the user's tz)
# ---------------------------------------------------------------------------
def user_zone(tz_name):
    try:
        return ZoneInfo(tz_name or "UTC")
    except Exception:
        return ZoneInfo("UTC")


def local_today(tz_name):
    return datetime.now(user_zone(tz_name)).date()


def start_dt(tz_name):
    z = user_zone(tz_name)
    today = datetime.now(z).date()
    return datetime.combine(today, time(START_HOUR, START_MINUTE), tzinfo=z)


def deadline_dt(tz_name):
    z = user_zone(tz_name)
    today = datetime.now(z).date()
    return datetime.combine(today, time(DEADLINE_HOUR, DEADLINE_MINUTE), tzinfo=z)


# ---------------------------------------------------------------------------
# Friend code / profile helpers
# ---------------------------------------------------------------------------
def generate_friend_code():
    while True:
        code = "".join(secrets.choice(FRIEND_CODE_ALPHABET) for _ in range(6))
        try:
            res = get_admin().table("profiles").select("id").eq("friend_code", code).limit(1).execute()
        except Exception:
            return code  # DB unavailable -> let the insert catch duplicates
        if not _first(res):
            return code


def get_profile_by_auth_id(uid):
    try:
        res = get_admin().table("profiles").select("*").eq("id", uid).limit(1).execute()
        return _first(res)
    except Exception:
        return None


def _valid_timezone_name(tz_name):
    raw = (tz_name or "").strip()
    if not raw:
        return "UTC"
    try:
        ZoneInfo(raw)
        return raw
    except Exception:
        return "UTC"


def ensure_profile(uid, name, email, tz="UTC", auth_session=None):
    """Return existing profile for `uid` or create one (syncing auth.users -> profiles)."""
    existing = get_profile_by_auth_id(uid)
    if existing:
        return existing

    clean_name = (name or "").strip()[:60] or "Friend"
    clean_email = (email or "").strip().lower()
    clean_tz = _valid_timezone_name(tz)
    access_token = getattr(auth_session, "access_token", None) if auth_session is not None else None
    for _ in range(3):
        friend_code = generate_friend_code()
        row = {
            "id": uid,
            "name": clean_name,
            "email": clean_email,
            "friend_code": friend_code,
            "timezone": clean_tz,
        }
        try:
            get_admin().table("profiles").insert(row).execute()
            return row
        except Exception as e:
            existing = get_profile_by_auth_id(uid)
            if existing:
                return existing
            if getattr(e, "code", None) == "23505" and "friend_code" in str(e).lower():
                continue
            if access_token and _is_schema_or_perm_error(e):
                try:
                    get_user_client(access_token).table("profiles").insert(row).execute()
                    return row
                except Exception:
                    existing = get_profile_by_auth_id(uid)
                    if existing:
                        return existing
            raise
    raise RuntimeError("Could not allocate a unique friend code.")


def avatar_url(path):
    if not path:
        return None
    return f"{SUPABASE_URL}/storage/v1/object/public/avatars/{path}"


_signed_url_cache = {}
_signed_url_lock = threading.Lock()


def _cache_get_signed_url(bucket, path):
    now = _time.monotonic()
    with _signed_url_lock:
        entry = _signed_url_cache.get((bucket, path))
        if entry and entry[1] > now:
            return entry[0]
        if entry:
            _signed_url_cache.pop((bucket, path), None)
    return None


def _cache_set_signed_url(bucket, path, url, expiry):
    if not url:
        return
    ttl = max(60, min(expiry // 2, 1800))
    now = _time.monotonic()
    with _signed_url_lock:
        if len(_signed_url_cache) > 1000:
            _signed_url_cache.clear()
        _signed_url_cache[(bucket, path)] = (url, now + ttl)


def _cache_invalidate_signed_urls(bucket, paths):
    with _signed_url_lock:
        for p in paths:
            _signed_url_cache.pop((bucket, p), None)


def _is_not_found_storage_error(e):
    msg = str(e).lower()
    return "nosuchkey" in msg or "not_found" in msg or "object not found" in msg


def signed_url(bucket, path, expiry=3600):
    if not path:
        return None
    if has_request_context():
        g._last_sign_not_found = False
    cached = _cache_get_signed_url(bucket, path)
    if cached:
        return cached
    for attempt in range(2):
        try:
            res = get_admin().storage.from_(bucket).create_signed_url(path, expiry)
            url = res.get("signedURL") or res.get("signed_url") if isinstance(res, dict) else getattr(res, "signed_url", None)
            if isinstance(url, str):
                url = url.strip()
                if url.startswith("/") and SUPABASE_URL:
                    url = f"{SUPABASE_URL}/storage/v1{url}"
            if url:
                _cache_set_signed_url(bucket, path, url, expiry)
                return url
            return None
        except Exception as e:
            if attempt == 0 and _is_transient_network_error(e):
                _reset_cached_admin()
                _time.sleep(0.1)
                continue
            if has_request_context() and _is_not_found_storage_error(e):
                g._last_sign_not_found = True
            logger.warning("create_signed_url failed for %s/%s: %s", bucket, path, e)
            return None
    return None


def signed_urls_map(bucket, paths, expiry=3600):
    """Return {path: signed_url} using in-memory cache + 1 batch Storage API call."""
    unique = list(dict.fromkeys(p for p in paths if p))
    if not unique:
        return {}

    out = {}
    missing = []
    for p in unique:
        cached = _cache_get_signed_url(bucket, p)
        if cached:
            out[p] = cached
        else:
            missing.append(p)

    if not missing:
        return out

    try:
        bucket_client = get_admin().storage.from_(bucket)
        batch_fn = getattr(bucket_client, "create_signed_urls", None)
        if callable(batch_fn):
            res_list = batch_fn(missing, expiry) or []
            for item in res_list:
                if not isinstance(item, dict):
                    continue
                p = item.get("path")
                u = item.get("signedURL") or item.get("signed_url")
                if p and u:
                    out[p] = u
                    _cache_set_signed_url(bucket, p, u, expiry)
            if len(out) == len(unique):
                return out
    except Exception as e:
        logger.warning("create_signed_urls batch failed for %s: %s", bucket, e)

    for p in missing:
        if p not in out:
            u = signed_url(bucket, p) if expiry == 3600 else signed_url(bucket, p, expiry)
            if u:
                out[p] = u
    return out


# ---------------------------------------------------------------------------
# Auth / session helpers
# ---------------------------------------------------------------------------
def setup_session(auth_user, auth_session, name, friend_code, timezone="UTC"):
    session["user"] = {
        "id": auth_user.id,
        "email": auth_user.email,
        "name": name,
        "friend_code": friend_code or "",
        "timezone": timezone,
        "avatar_url": None,
        "access_token": auth_session.access_token,
        "refresh_token": auth_session.refresh_token,
    }


def friendly_auth_error(e, fallback):
    msg = str(e).lower()
    if "supabase is not configured" in msg or "supabase_url is required" in msg or "supabase_key is required" in msg:
        return "Server authentication is not configured yet. Please set SUPABASE_URL and API keys."
    if "invalid url" in msg:
        return "Server Supabase configuration error (invalid SUPABASE_URL)."
    if "invalid api key" in msg or "invalid jwt" in msg:
        return "Server Supabase configuration error (invalid API key). Please contact the administrator."
    if "invalid login credentials" in msg:
        return "Invalid email or password."
    if "email not confirmed" in msg:
        return "Please confirm your email address before logging in."
    if "already registered" in msg or "already been registered" in msg or "user already" in msg:
        return "An account with this email already exists."
    if "password should be at least" in msg or "weak password" in msg or "weak_password" in msg:
        return "Password must be at least 8 characters long."
    if "unable to validate email" in msg or "invalid email" in msg or "is invalid" in msg:
        return "Please enter a valid email address."
    if "error sending confirmation" in msg or "sending confirmation" in msg:
        return "Could not send confirmation email. Check Supabase Auth email settings or disable 'Confirm email'."
    if "database error saving new user" in msg:
        return "Supabase could not save the new user. Check your Supabase Auth triggers and database logs."
    if "for security purposes" in msg:
        return getattr(e, "message", None) or "Please wait a moment before trying again."
    if "signups not allowed" in msg or "signup is disabled" in msg or "email signups are disabled" in msg:
        return "New account signups are currently disabled in Supabase Auth."
    if "rate limit" in msg or "too many requests" in msg:
        return "Too many attempts. Please wait a moment and try again."
    if "new password should be different" in msg or "different from the old password" in msg:
        return "New password must be different from your current password."
    if "otp_expired" in msg or "token has expired" in msg or "invalid or expired" in msg:
        return "This reset link has expired or is invalid. Please request a new one."
    if any(k in msg for k in ("connecterror", "timed out", "timeout", "getaddrinfo", "name or service not known", "connection")):
        return "Could not reach the authentication server. Please try again."
    if isinstance(e, AuthRetryableError):
        return "Could not reach the authentication server. Please try again."
    if isinstance(e, AuthError) and getattr(e, "message", None):
        return e.message
    return fallback


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if "user" not in session:
            if request.path.startswith("/api/"):
                return jsonify(error="Not authenticated."), 401
            return redirect(url_for("login_page"))
        return fn(*args, **kwargs)
    return wrapper


# ---------------------------------------------------------------------------
# Image validation / processing (strips EXIF, resizes, re-encodes as JPEG)
# ---------------------------------------------------------------------------
def _encode_jpeg_target(img, target_bytes=PHOTO_TARGET_BYTES, initial_quality=84):
    """Encode RGB PIL image as JPEG, stepping down quality only if above target_bytes."""
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=initial_quality, optimize=True)
    data = buf.getvalue()
    if len(data) <= target_bytes:
        return data

    for q in (76, 68, 60):
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=q, optimize=True)
        data = buf.getvalue()
        if len(data) <= target_bytes:
            return data

    scaled = img.copy()
    scaled.thumbnail((800, 800))
    buf = io.BytesIO()
    scaled.save(buf, format="JPEG", quality=68, optimize=True)
    return buf.getvalue()


def _validate_and_open_image(file):
    raw = file.read()
    if len(raw) > MAX_IMAGE_BYTES:
        return False, None, "Photo is too large. Maximum size is 5 MB."
    if not raw:
        return False, None, "Empty file. Please choose a valid photo."

    filename = (file.filename or "").lower()
    ext = filename.rsplit(".", 1)[-1] if "." in filename else ""
    mime = (getattr(file, "mimetype", None) or "").lower()
    if ext:
        if ext not in ALLOWED_IMAGE_EXT:
            return False, None, "Only PNG, JPG, JPEG and WEBP images are allowed."
    elif mime not in ("image/jpeg", "image/jpg", "image/png", "image/webp"):
        return False, None, "Only PNG, JPG, JPEG and WEBP images are allowed."

    try:
        probe = Image.open(io.BytesIO(raw))
        probe.verify()  # validates the container / structure
    except Exception:
        return False, None, "This file is not a valid image."

    try:
        img = Image.open(io.BytesIO(raw))
        img = ImageOps.exif_transpose(img)
        img = img.convert("RGB")
        return True, img, None
    except Exception as e:
        logger.warning("Image processing failed: %s", e)
        return False, None, "Could not process this image. Please try another photo."


def process_image(file, max_dim=MAX_UPLOAD_DIM, square=False):
    ok, img, err = _validate_and_open_image(file)
    if not ok:
        return False, None, None, err

    try:
        if square:
            # crop to a square FIRST, then resize to the requested size
            side = min(img.size)
            left, top = (img.width - side) // 2, (img.height - side) // 2
            img = img.crop((left, top, left + side, top + side))
        img.thumbnail((max_dim, max_dim))
        data = _encode_jpeg_target(img, target_bytes=PHOTO_TARGET_BYTES, initial_quality=80)
        return True, data, "image/jpeg", None
    except Exception as e:
        logger.warning("Image processing failed: %s", e)
        return False, None, None, "Could not process this image. Please try another photo."


def process_attendance_photo(file):
    """Validate and compress a mosque photo + generate a compact thumbnail."""
    ok, img, err = _validate_and_open_image(file)
    if not ok:
        return False, None, None, None, err

    try:
        full_img = img.copy()
        full_img.thumbnail((MAX_UPLOAD_DIM, MAX_UPLOAD_DIM))
        full_bytes = _encode_jpeg_target(full_img, target_bytes=PHOTO_TARGET_BYTES, initial_quality=84)

        thumb_img = full_img.copy()
        thumb_img.thumbnail((THUMB_MAX_DIM, THUMB_MAX_DIM))
        tbuf = io.BytesIO()
        thumb_img.save(tbuf, format="JPEG", quality=THUMB_QUALITY, optimize=True)
        return True, full_bytes, tbuf.getvalue(), "image/jpeg", None
    except Exception as e:
        logger.warning("Attendance photo processing failed: %s", e)
        return False, None, None, None, "Could not process this image. Please try another photo."


def _reset_cached_admin():
    key = (SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)
    with _admin_lock:
        admin = _admin_clients.pop(key, None)
    if admin is not None:
        _close_supabase_client(admin)


def _upload_failure_response(default_msg, bucket):
    err_txt = str(getattr(g, "_last_upload_error", "") or "") if has_request_context() else ""
    low = err_txt.lower()
    if "bucket not found" in low or "does not exist" in low:
        return jsonify(error=f"Storage bucket '{bucket}' is missing. Please run the latest schema.sql in Supabase SQL Editor."), 500
    if "unauthorized" in low or "permission" in low or "403" in low:
        return jsonify(error=f"Storage permission error for '{bucket}'. Check SUPABASE_SERVICE_ROLE_KEY and schema.sql."), 500
    if err_txt and _is_transient_network_error(Exception(err_txt)):
        return jsonify(error="Upload timed out due to network issues. Please try again."), 503
    return jsonify(error=default_msg), 500


def upload_bytes(bucket, path, data, mime, overwrite=True):
    """Upload bytes to storage, retrying once on transient network errors."""
    if has_request_context():
        g._last_upload_error = None

    for attempt in range(2):
        admin = get_admin()
        try:
            admin.storage.from_(bucket).upload(path, data, {"content-type": mime})
            return True
        except Exception as e:
            if attempt == 0 and _is_transient_network_error(e):
                _reset_cached_admin()
                _time.sleep(0.12)
                continue
            if not overwrite:
                if has_request_context():
                    g._last_upload_error = _safe_err_msg(e)
                logger.warning("Storage upload failed for %s: %s", path, _safe_err_msg(e))
                return False
            try:
                admin.storage.from_(bucket).update(path, data, {"content-type": mime})
                return True
            except Exception as update_err:
                if attempt == 0 and _is_transient_network_error(update_err):
                    _reset_cached_admin()
                    _time.sleep(0.12)
                    continue
                if has_request_context():
                    g._last_upload_error = _safe_err_msg(update_err)
                logger.warning("Storage upload failed for %s: %s", path, _safe_err_msg(update_err))
                return False
    return False


# ---------------------------------------------------------------------------
# Shared data helpers
# ---------------------------------------------------------------------------
def self_stats():
    """Return today status + streak/longest for the current user."""
    user = current_user()
    uid, tz = user["id"], user.get("timezone") or "UTC"
    today = local_today(tz)
    now = datetime.now(user_zone(tz))
    rows = _data(db_call(
        lambda c: c.table("attendances").select("attendance_date").eq("user_id", uid).execute()
    ), []) or []
    dates = [r["attendance_date"] for r in rows]
    submitted = today.isoformat() in dates
    missed = (not submitted) and now >= deadline_dt(tz)
    streak, longest = compute_streaks(dates, today, missed)
    return {
        "today": today.isoformat(),
        "today_status": "completed" if submitted else ("missed" if missed else "pending"),
        "streak": streak,
        "longest_streak": longest,
        "total_prayers": len(dates),
    }


def _parse_iso_in_zone(iso_str, tz_name):
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(user_zone(tz_name))
    except Exception:
        return None


def user_sadaqah_summary(uid, tz_name, profile_created_at=None, att_dates=None):
    """Compute missed Fajr dates and unpaid Sadaqah dates for `uid`."""
    if att_dates is None:
        att_rows = db_call(
            lambda c: c.table("attendances").select("attendance_date").eq("user_id", uid).execute()
        ).data
        att_dates = [r["attendance_date"] for r in att_rows]

    today = local_today(tz_name)
    now = datetime.now(user_zone(tz_name))
    today_submitted = today.isoformat() in att_dates
    today_missed = (not today_submitted) and now >= deadline_dt(tz_name)
    joined_local_dt = _parse_iso_in_zone(profile_created_at, tz_name)

    missed_dates = compute_missed_dates(
        att_dates,
        today,
        today_missed=today_missed,
        joined_local_dt=joined_local_dt,
        deadline_time=time(DEADLINE_HOUR, DEADLINE_MINUTE),
    )

    paid_rows = db_call(
        lambda c: c.table("sadaqah_proofs")
        .select("missed_date,amount_inr")
        .eq("user_id", uid)
        .execute()
    ).data
    paid_dates = {r["missed_date"] for r in paid_rows}
    pending_dates = [d for d in missed_dates if d not in paid_dates]
    total_paid_inr = sum(int(r.get("amount_inr") or 0) for r in paid_rows)
    return {
        "missed_dates": missed_dates,
        "pending_dates": pending_dates,
        "total_missed": len(missed_dates),
        "total_paid_inr": total_paid_inr,
    }


def _leaderboard_sort_key(entry):
    """Sort highest active streak first; zero/lost streaks go last."""
    return (
        1 if entry["streak"] > 0 else 0,
        entry["streak"],
        1 if entry["today_status"] == "completed" else 0,
        0 if entry["today_status"] == "missed" else 1,
        entry["longest_streak"],
    )


def _sadaqah_status_for(pending_count, total_paid_inr):
    if pending_count > 0:
        return "pending"
    if total_paid_inr > 0:
        return "done"
    return "clear"


def friends_with_streaks(limit=None, include_thumbs=True):
    """Accepted friends with streak, today's snap thumbnail, and Sadaqah status."""
    uid = current_user()["id"]
    frows = _data(db_call(
        lambda c: c.table("friendships").select("friend_id,created_at").eq("user_id", uid).execute()
    ), []) or []
    friend_ids = [f["friend_id"] for f in frows]
    if not friend_ids:
        return []

    profs = _data(db_call(
        lambda c: c.table("profiles")
        .select("id,name,avatar_url,timezone,created_at")
        .in_("id", friend_ids)
        .execute()
    ), []) or []
    prof_map = {p["id"]: p for p in profs}

    att_rows = _query_attendances(
        "id,user_id,attendance_date,photo_path,thumb_path,photo_expired_at,created_at",
        lambda c, cols: c.table("attendances").select(cols).in_("user_id", friend_ids).execute(),
    )
    att_by_user = defaultdict(list)
    att_rec_by_user_date = {}
    for r in att_rows:
        att_by_user[r["user_id"]].append(r["attendance_date"])
        att_rec_by_user_date[(r["user_id"], r["attendance_date"])] = r

    sadaqah_by_user = defaultdict(list)
    try:
        sad_rows = db_call(
            lambda c: c.table("sadaqah_proofs")
            .select("user_id,missed_date,amount_inr")
            .in_("user_id", friend_ids)
            .execute()
        ).data
        for r in sad_rows:
            sadaqah_by_user[r["user_id"]].append(r)
    except Exception as e:
        logger.warning("Friend sadaqah lookup skipped: %s", _safe_err_msg(e))

    created_by = {f["friend_id"]: f["created_at"] for f in frows}
    out = []
    thumb_paths = []
    for fid in friend_ids:
        p = prof_map.get(fid)
        if not p:
            continue
        tz = p.get("timezone") or "UTC"
        today = local_today(tz)
        now = datetime.now(user_zone(tz))
        dates = att_by_user.get(fid, [])
        submitted = today.isoformat() in dates
        missed = (not submitted) and now >= deadline_dt(tz)
        streak, longest = compute_streaks(dates, today, missed)

        today_attendance_id = None
        today_thumb_path = None
        today_photo_expired = False
        today_submitted_at = None
        if submitted:
            today_rec = att_rec_by_user_date.get((fid, today.isoformat()))
            if today_rec:
                today_attendance_id = today_rec.get("id")
                today_submitted_at = today_rec.get("created_at")
                today_photo_expired = bool(today_rec.get("photo_expired_at")) or (
                    not today_rec.get("photo_path") and not today_rec.get("thumb_path")
                )
                if include_thumbs and not today_photo_expired:
                    today_thumb_path = today_rec.get("thumb_path") or today_rec.get("photo_path")
                    if today_thumb_path:
                        thumb_paths.append(today_thumb_path)

        joined_local_dt = _parse_iso_in_zone(p.get("created_at"), tz)
        missed_dates = compute_missed_dates(
            dates,
            today,
            today_missed=missed,
            joined_local_dt=joined_local_dt,
            deadline_time=time(DEADLINE_HOUR, DEADLINE_MINUTE),
        )
        paid_rows = sadaqah_by_user.get(fid, [])
        paid_dates = {r["missed_date"] for r in paid_rows}
        pending_sadaqah_count = sum(1 for d in missed_dates if d not in paid_dates)
        total_paid_inr = sum(int(r.get("amount_inr") or 0) for r in paid_rows)

        out.append({
            "id": fid,
            "name": p.get("name") or "Friend",
            "avatar_url": avatar_url(p.get("avatar_url")),
            "timezone": tz,
            "streak": streak,
            "longest_streak": longest,
            "today_status": "completed" if submitted else ("missed" if missed else "pending"),
            "today_attendance_id": today_attendance_id,
            "today_thumb_url": None,
            "snap_view_count": 0,
            "snap_views_left": MAX_FRIEND_SNAP_VIEWS if (today_attendance_id and not today_photo_expired) else 0,
            "today_snap_viewed": False,
            "can_view_snap": bool(today_attendance_id and not today_photo_expired),
            "today_photo_expired": today_photo_expired,
            "today_submitted_at": today_submitted_at,
            "pending_sadaqah_count": pending_sadaqah_count,
            "total_sadaqah_paid_inr": total_paid_inr,
            "sadaqah_status": _sadaqah_status_for(pending_sadaqah_count, total_paid_inr),
            "friend_since": created_by.get(fid),
        })

    # Do not expose friend mosque photos inline: allow at most MAX_FRIEND_SNAP_VIEWS (2) views per snap.
    snap_att_ids = [item["today_attendance_id"] for item in out if item.get("can_view_snap")]
    if snap_att_ids:
        view_counts = {}
        if not _use_schema_fallback("snap_views_missing"):
            try:
                admin = get_admin()
                if _use_schema_fallback("snap_views_col"):
                    vrows = _data(
                        admin.table("snap_views")
                        .select("attendance_id")
                        .eq("viewer_id", uid)
                        .in_("attendance_id", snap_att_ids)
                        .execute(),
                        [],
                    ) or []
                else:
                    try:
                        vrows = _data(
                            admin.table("snap_views")
                            .select("attendance_id,view_count")
                            .eq("viewer_id", uid)
                            .in_("attendance_id", snap_att_ids)
                            .execute(),
                            [],
                        ) or []
                    except Exception as col_err:
                        if _is_missing_column_error(col_err):
                            _mark_schema_fallback("snap_views_col")
                            vrows = _data(
                                admin.table("snap_views")
                                .select("attendance_id")
                                .eq("viewer_id", uid)
                                .in_("attendance_id", snap_att_ids)
                                .execute(),
                                [],
                            ) or []
                        else:
                            raise
                for r in vrows:
                    aid = r.get("attendance_id")
                    if aid:
                        view_counts[aid] = max(1, int(r.get("view_count") or 1))
            except Exception as e:
                if _is_schema_or_perm_error(e):
                    _mark_schema_fallback("snap_views_missing")
                logger.debug("Snap view lookup skipped: %s", _safe_err_msg(e))
        for item in out:
            aid = item.get("today_attendance_id")
            if aid:
                cnt = max(view_counts.get(aid, 0), _get_mem_snap_view(aid, uid))
                if cnt > 0:
                    left = max(0, MAX_FRIEND_SNAP_VIEWS - cnt)
                    item["snap_view_count"] = cnt
                    item["snap_views_left"] = left
                    item["today_snap_viewed"] = cnt >= MAX_FRIEND_SNAP_VIEWS
                    item["can_view_snap"] = left > 0

    out.sort(key=_leaderboard_sort_key, reverse=True)
    if limit:
        out = out[:limit]
    return out


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    if "user" in session:
        return redirect(url_for("dashboard_page"))
    return redirect(url_for("login_page"))


@app.route("/login")
def login_page():
    if "user" in session:
        return redirect(url_for("dashboard_page"))
    return render_template("login.html")


@app.route("/reset-password")
def reset_password_page():
    return render_template("reset_password.html")


@app.route("/auth/confirm")
def auth_confirm_page():
    return render_template("auth_confirm.html")


@app.route("/dashboard")
@login_required
def dashboard_page():
    return render_template("dashboard.html", start_time=FAJR_START_TIME, deadline=FAJR_DEADLINE)


@app.route("/friends")
@login_required
def friends_page():
    return render_template("friends.html")


@app.route("/add-friend")
@login_required
def add_friend_page():
    return render_template("add_friend.html")


@app.route("/attendance")
@login_required
def attendance_page():
    return render_template("attendance.html", start_time=FAJR_START_TIME, deadline=FAJR_DEADLINE)


@app.route("/sadaqah")
@login_required
def sadaqah_page():
    return render_template("sadaqah.html", start_time=FAJR_START_TIME, deadline=FAJR_DEADLINE)


@app.route("/profile")
@login_required
def profile_page():
    return render_template("profile.html")


# ---------------------------------------------------------------------------
# Auth API
# ---------------------------------------------------------------------------
@app.post("/api/auth/signup")
def api_signup():
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    tz = _valid_timezone_name(data.get("timezone"))

    if not (1 <= len(name) <= 60):
        return jsonify(error="Please enter your name (maximum 60 characters)."), 400
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        return jsonify(error="Please enter a valid email address."), 400
    if len(password) < 8:
        return jsonify(error="Password must be at least 8 characters."), 400

    missing = _missing_supabase_config(require_anon=True)
    if missing:
        logger.error("Signup aborted: missing environment variables: %s", ", ".join(missing))
        return jsonify(error="Server authentication is not configured yet. Please check your .env / Supabase settings."), 503

    try:
        confirm_url = url_for("auth_confirm_page", _external=True)
        res = get_auth_client().auth.sign_up({
            "email": email,
            "password": password,
            "options": {
                "data": {"name": name, "timezone": tz},
                "email_redirect_to": confirm_url,
            },
        })
    except (RuntimeError, SupabaseException) as e:
        logger.error(
            "Supabase client configuration error during signup: %s\n%s",
            _safe_err_msg(e), _safe_err_msg(traceback.format_exc()),
        )
        return jsonify(error=friendly_auth_error(e, "Server Supabase configuration error.")), 503
    except Exception as e:
        orig_err = getattr(e, "original_error", None)
        logger.error(
            "Supabase auth.sign_up failed (type=%s status=%s repr=%s orig=%s): %s\n%s",
            type(e).__name__,
            _err_status(e),
            _safe_err_msg(repr(e)),
            _safe_err_msg(repr(orig_err)) if orig_err else None,
            _safe_err_msg(e),
            _safe_err_msg(traceback.format_exc()),
        )
        status_code = 503 if isinstance(e, AuthRetryableError) else 400
        return jsonify(error=friendly_auth_error(e, "Sign up failed. Please try again.")), status_code

    auth_user = getattr(res, "user", None)
    if not auth_user:
        logger.error(
            "Supabase auth.sign_up returned no user object (res_type=%s, has_session=%s, res_repr=%s)",
            type(res).__name__, getattr(res, "session", None) is not None, _safe_err_msg(repr(res)),
        )
        return jsonify(error="Sign up failed. Please try again."), 400

    # When email confirmation is ON and the email already exists, Supabase may
    # return a User with identities=[] instead of raising an error.
    identities = getattr(auth_user, "identities", None)
    if identities is not None and len(identities) == 0:
        logger.info("Signup rejected: email already registered (empty identities for uid=%s)", auth_user.id)
        return jsonify(error="An account with this email already exists."), 400

    uid = auth_user.id
    auth_session = getattr(res, "session", None)
    try:
        profile = ensure_profile(uid, name, email, tz=tz, auth_session=auth_session)
        friend_code = profile["friend_code"]
        profile_tz = profile.get("timezone") or tz
    except Exception as e:
        logger.error(
            "Profile insert failed for %s (type=%s): %s\n%s",
            uid, type(e).__name__, _safe_err_msg(e), _safe_err_msg(traceback.format_exc()),
        )
        try:
            get_admin().auth.admin.delete_user(uid)
        except Exception as del_err:
            logger.warning("Failed to roll back auth user %s: %s", uid, _safe_err_msg(del_err))
        role = _jwt_role(SUPABASE_SERVICE_ROLE_KEY)
        if _is_schema_or_perm_error(e) and role and role != "service_role":
            return jsonify(
                error=f"Server Supabase misconfiguration: SUPABASE_SERVICE_ROLE_KEY has role '{role}' instead of 'service_role'."
            ), 500
        return jsonify(error="Could not create your profile. Please check that schema.sql has been applied and try again."), 500

    if auth_session is None:
        # Email confirmation is enabled -> user must verify before first login.
        return jsonify(message="Account created! Please check your email to confirm, then log in."), 201

    setup_session(auth_user, auth_session, name, friend_code, profile_tz)
    return jsonify(ok=True, redirect="/dashboard")


@app.post("/api/auth/login")
def api_login():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    missing = _missing_supabase_config(require_anon=True)
    if missing:
        logger.error("Login aborted: missing environment variables: %s", ", ".join(missing))
        return jsonify(error="Server authentication is not configured yet. Please check your .env / Supabase settings."), 503

    try:
        res = get_auth_client().auth.sign_in_with_password({"email": email, "password": password})
    except (RuntimeError, SupabaseException) as e:
        logger.error("Supabase client configuration error during login: %s", _safe_err_msg(e))
        return jsonify(error=friendly_auth_error(e, "Server Supabase configuration error.")), 503
    except Exception as e:
        logger.warning(
            "Supabase auth.sign_in failed (type=%s status=%s): %s",
            type(e).__name__, _err_status(e), _safe_err_msg(e),
        )
        return jsonify(error=friendly_auth_error(e, "Invalid email or password.")), 401

    auth_session = getattr(res, "session", None)
    auth_user = getattr(res, "user", None)
    if not auth_session or not auth_user:
        return jsonify(error="Invalid email or password."), 401

    fallback_name = (auth_user.user_metadata or {}).get("name") or "friend"
    fallback_tz = (auth_user.user_metadata or {}).get("timezone") or "UTC"
    try:
        profile = ensure_profile(
            auth_user.id, fallback_name, auth_user.email or email, tz=fallback_tz, auth_session=auth_session
        )
    except Exception as e:
        logger.warning("Profile sync on login failed for %s: %s", auth_user.id, _safe_err_msg(e))
        return jsonify(error="Your profile could not be loaded. Check that schema.sql has been applied."), 500

    name = profile.get("name") or fallback_name
    setup_session(
        auth_user, auth_session, name,
        profile.get("friend_code"),
        profile.get("timezone") or "UTC",
    )
    return jsonify(ok=True, redirect="/dashboard")


@app.post("/api/auth/confirm")
def api_auth_confirm():
    data = request.get_json(silent=True) or {}
    access_token = (data.get("access_token") or "").strip()
    refresh_token = (data.get("refresh_token") or "").strip()
    token_hash = (data.get("token_hash") or "").strip()
    otp_type = (data.get("type") or "signup").strip() or "signup"
    code = (data.get("code") or "").strip()

    if not (access_token or token_hash or code):
        return jsonify(error="Invalid or missing confirmation token."), 400

    missing = _missing_supabase_config(require_anon=True)
    if missing:
        return jsonify(error="Server authentication is not configured yet. Please check your .env / Supabase settings."), 503

    try:
        client = get_auth_client()
        if token_hash:
            auth_res = client.auth.verify_otp({"token_hash": token_hash, "type": otp_type})
        elif code:
            auth_res = client.auth.exchange_code_for_session({"auth_code": code})
        elif refresh_token:
            auth_res = client.auth.set_session(access_token, refresh_token)
        else:
            auth_res = client.auth.get_user(access_token)
    except (RuntimeError, SupabaseException) as e:
        logger.error("Supabase configuration error during email confirmation: %s", _safe_err_msg(e))
        return jsonify(error=friendly_auth_error(e, "Server Supabase configuration error.")), 503
    except Exception as e:
        logger.warning(
            "Email confirmation failed (type=%s status=%s): %s",
            type(e).__name__, _err_status(e), _safe_err_msg(e),
        )
        status_code = 503 if isinstance(e, AuthRetryableError) else 400
        return jsonify(error=friendly_auth_error(e, "This confirmation link has expired or is invalid. Please log in or sign up again.")), status_code

    auth_user = getattr(auth_res, "user", None)
    auth_session = getattr(auth_res, "session", None)
    if not auth_user and auth_session is not None:
        auth_user = getattr(auth_session, "user", None)

    if auth_user:
        fallback_name = (getattr(auth_user, "user_metadata", None) or {}).get("name") or "Friend"
        fallback_tz = (getattr(auth_user, "user_metadata", None) or {}).get("timezone") or "UTC"
        try:
            profile = ensure_profile(
                auth_user.id,
                fallback_name,
                getattr(auth_user, "email", None) or "",
                tz=fallback_tz,
                auth_session=auth_session,
            )
        except Exception as e:
            logger.warning("Profile sync on email confirm failed for %s: %s", auth_user.id, _safe_err_msg(e))
            return jsonify(ok=True, message="Email confirmed! You can now log in.")
        if auth_session and getattr(auth_session, "access_token", None):
            setup_session(
                auth_user,
                auth_session,
                profile.get("name") or fallback_name,
                profile.get("friend_code"),
                profile.get("timezone") or "UTC",
            )
            return jsonify(ok=True, redirect="/dashboard")

    return jsonify(ok=True, message="Email confirmed! You can now log in.")


@app.post("/api/auth/logout")
@login_required
def api_logout():
    try:
        get_admin().auth.admin.sign_out(current_user()["access_token"])
    except Exception:
        pass
    session.clear()
    return jsonify(ok=True)


@app.post("/api/auth/forgot-password")
def api_forgot_password():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        return jsonify(error="Please enter a valid email address."), 400

    missing = _missing_supabase_config(require_anon=True)
    if missing:
        logger.error("Forgot-password aborted: missing environment variables: %s", ", ".join(missing))
        return jsonify(error="Server authentication is not configured yet. Please check your .env / Supabase settings."), 503

    try:
        redirect_to = url_for("reset_password_page", _external=True)
        get_auth_client().auth.reset_password_email(email, {"redirect_to": redirect_to})
    except (RuntimeError, SupabaseException) as e:
        logger.error("Supabase configuration error during forgot-password: %s", _safe_err_msg(e))
        return jsonify(error=friendly_auth_error(e, "Server Supabase configuration error.")), 503
    except Exception as e:
        logger.warning(
            "Password reset email failed (type=%s status=%s): %s",
            type(e).__name__, _err_status(e), _safe_err_msg(e),
        )
        status_code = 503 if isinstance(e, AuthRetryableError) else 400
        return jsonify(error=friendly_auth_error(e, "Could not send password reset email. Please try again.")), status_code

    return jsonify(
        ok=True,
        message="If an account exists for that email, a password reset link has been sent. Please check your inbox.",
    )


@app.post("/api/auth/reset-password")
def api_reset_password():
    data = request.get_json(silent=True) or {}
    password = data.get("password") or ""
    access_token = (data.get("access_token") or "").strip()
    refresh_token = (data.get("refresh_token") or "").strip()
    token_hash = (data.get("token_hash") or "").strip()
    code = (data.get("code") or "").strip()

    if len(password) < 8:
        return jsonify(error="Password must be at least 8 characters."), 400
    if not (access_token or token_hash or code):
        return jsonify(error="Invalid or missing password reset token. Please request a new reset link."), 400

    missing = _missing_supabase_config(require_anon=True)
    if missing:
        return jsonify(error="Server authentication is not configured yet. Please check your .env / Supabase settings."), 503

    try:
        client = get_auth_client()
        if token_hash:
            auth_res = client.auth.verify_otp({"token_hash": token_hash, "type": "recovery"})
            if getattr(auth_res, "session", None):
                client.auth.update_user({"password": password})
            elif getattr(auth_res, "user", None):
                get_admin().auth.admin.update_user_by_id(auth_res.user.id, {"password": password})
            else:
                return jsonify(error="This reset link has expired or is invalid. Please request a new one."), 400
        elif code:
            client.auth.exchange_code_for_session({"auth_code": code})
            client.auth.update_user({"password": password})
        elif refresh_token:
            client.auth.set_session(access_token, refresh_token)
            client.auth.update_user({"password": password})
        else:
            user_res = client.auth.get_user(access_token)
            auth_user = getattr(user_res, "user", None)
            if not auth_user:
                return jsonify(error="This reset link has expired or is invalid. Please request a new one."), 400
            get_admin().auth.admin.update_user_by_id(auth_user.id, {"password": password})
    except (RuntimeError, SupabaseException) as e:
        logger.error("Supabase configuration error during reset-password: %s", _safe_err_msg(e))
        return jsonify(error=friendly_auth_error(e, "Server Supabase configuration error.")), 503
    except Exception as e:
        logger.warning(
            "Password reset failed (type=%s status=%s): %s",
            type(e).__name__, _err_status(e), _safe_err_msg(e),
        )
        status_code = 503 if isinstance(e, AuthRetryableError) else 400
        return jsonify(error=friendly_auth_error(e, "Could not reset password. Please request a new link.")), status_code

    return jsonify(ok=True, message="Your password has been updated! You can now log in.")


# ---------------------------------------------------------------------------
# Dashboard API
# ---------------------------------------------------------------------------
@app.get("/api/dashboard")
@login_required
def api_dashboard():
    user = current_user()
    uid = user["id"]
    lite = request.args.get("lite") == "1"
    profile = _first(db_call(
        lambda c: c.table("profiles")
        .select("name,friend_code,avatar_url,timezone,created_at")
        .eq("id", uid)
        .limit(1)
        .execute()
    ), {}) or {}
    tz = profile.get("timezone") or user.get("timezone") or "UTC"
    if profile.get("timezone") and profile.get("timezone") != user.get("timezone"):
        session["user"]["timezone"] = profile["timezone"]
        session.modified = True

    # Single attendances query reused for streak stats, today's snap, and Sadaqah check
    att_rows = _query_attendances(
        ATTENDANCE_FULL_COLS,
        lambda c, cols: c.table("attendances").select(cols).eq("user_id", uid).execute(),
    )
    dates = [r["attendance_date"] for r in att_rows]
    today = local_today(tz)
    now = datetime.now(user_zone(tz))
    submitted = today.isoformat() in dates
    missed = (not submitted) and now >= deadline_dt(tz)
    streak, longest = compute_streaks(dates, today, missed)
    stats = {
        "today": today.isoformat(),
        "today_status": "completed" if submitted else ("missed" if missed else "pending"),
        "streak": streak,
        "longest_streak": longest,
        "total_prayers": len(dates),
    }

    photo_url = None
    today_thumb_url = None
    today_attendance_id = None
    today_photo_expired = False
    today_submitted_at = None
    if submitted:
        today_rec = next((r for r in att_rows if r.get("attendance_date") == stats["today"]), None)
        if today_rec:
            today_attendance_id = today_rec.get("id")
            today_submitted_at = today_rec.get("created_at")
            today_photo_expired = bool(today_rec.get("photo_expired_at")) or (
                not today_rec.get("photo_path") and not today_rec.get("thumb_path")
            )
            if not today_photo_expired:
                if today_rec.get("photo_path"):
                    photo_url = signed_url("mosque-proofs", today_rec["photo_path"])
                tpath = today_rec.get("thumb_path") or today_rec.get("photo_path")
                if tpath:
                    today_thumb_url = signed_url("mosque-proofs", tpath)

    pending_sadaqah_dates = []
    total_sadaqah_paid_inr = 0
    try:
        sad_summary = user_sadaqah_summary(
            uid, tz, profile_created_at=profile.get("created_at"), att_dates=dates
        )
        pending_sadaqah_dates = sad_summary["pending_dates"]
        total_sadaqah_paid_inr = sad_summary["total_paid_inr"]
    except Exception as e:
        logger.warning("Sadaqah summary unavailable: %s", _safe_err_msg(e))

    self_name = profile.get("name") or user.get("name")
    self_avatar = avatar_url(profile.get("avatar_url"))
    self_sad_status = _sadaqah_status_for(len(pending_sadaqah_dates), total_sadaqah_paid_inr)

    friends = []
    leaderboard = []
    incoming_requests = []
    if not lite:
        friends = friends_with_streaks()
        leaderboard = [
            {
                "id": uid,
                "name": self_name,
                "avatar_url": self_avatar,
                "is_self": True,
                "streak": stats["streak"],
                "longest_streak": stats["longest_streak"],
                "today_status": stats["today_status"],
                "today_attendance_id": today_attendance_id,
                "today_thumb_url": today_thumb_url,
                "today_photo_expired": today_photo_expired,
                "today_submitted_at": today_submitted_at,
                "pending_sadaqah_count": len(pending_sadaqah_dates),
                "total_sadaqah_paid_inr": total_sadaqah_paid_inr,
                "sadaqah_status": self_sad_status,
            },
            *[{**f, "is_self": False} for f in friends],
        ]
        leaderboard.sort(key=_leaderboard_sort_key, reverse=True)

        try:
            incoming_requests = db_call(
                lambda c: c.table("friend_requests")
                .select("id,sender_id,sender_name,created_at")
                .eq("receiver_id", uid)
                .order("created_at", desc=True)
                .execute()
            ).data
        except Exception as e:
            logger.warning("Dashboard friend requests lookup failed: %s", _safe_err_msg(e))

    return jsonify({
        "name": self_name,
        "email": user.get("email"),
        "friend_code": profile.get("friend_code") or user.get("friend_code"),
        "avatar_url": self_avatar,
        "timezone": tz,
        "today": stats["today"],
        "today_status": stats["today_status"],
        "today_submitted_at": today_submitted_at,
        "today_attendance_id": today_attendance_id,
        "today_photo_expired": today_photo_expired,
        "today_thumb_url": today_thumb_url,
        "start_time": FAJR_START_TIME,
        "deadline": FAJR_DEADLINE,
        "window_open": start_dt(tz) <= now < deadline_dt(tz),
        "streak": stats["streak"],
        "longest_streak": stats["longest_streak"],
        "total_prayers": stats["total_prayers"],
        "photo_url": photo_url,
        "pending_sadaqah_dates": pending_sadaqah_dates,
        "pending_sadaqah_count": len(pending_sadaqah_dates),
        "total_sadaqah_paid_inr": total_sadaqah_paid_inr,
        "sadaqah_status": self_sad_status,
        "incoming_requests": incoming_requests,
        "incoming_request_count": len(incoming_requests),
        "friends": friends,
        "leaderboard": leaderboard,
    })


# ---------------------------------------------------------------------------
# Attendance API
# ---------------------------------------------------------------------------
@app.post("/api/attendance/submit")
@login_required
def api_submit_attendance():
    user = current_user()
    uid, tz = user["id"], user.get("timezone") or "UTC"
    zone = user_zone(tz)
    today = datetime.now(zone).date()

    now = datetime.now(zone)
    if now < start_dt(tz):
        return jsonify(
            error=f"Today's Fajr snap opens at {FAJR_START_TIME} local time. "
                  f"You can submit between {FAJR_START_TIME} and {FAJR_DEADLINE}."
        ), 400
    if now >= deadline_dt(tz):
        return jsonify(
            error=f"Today's deadline ({FAJR_DEADLINE}) is over — snap cannot be sent. "
                  "From tomorrow, insha'Allah, don't miss!"
        ), 400

    existing = _data(db_call(
        lambda c: c.table("attendances").select("id")
        .eq("user_id", uid).eq("attendance_date", today.isoformat()).execute()
    ), []) or []
    if existing:
        return jsonify(error="You have already submitted your Fajr attendance today."), 400

    file = request.files.get("photo")
    if not file or (not file.filename and not (file.mimetype or "").startswith("image/")):
        return jsonify(error="Please capture a mosque photo first."), 400

    ok, image_bytes, thumb_bytes, mime, err = process_attendance_photo(file)
    if not ok:
        return jsonify(error=err), 400

    tok = secrets.token_hex(4)
    photo_path = f"{uid}/{today.isoformat()}-{tok}.jpg"
    thumb_path = f"{uid}/thumbs/{today.isoformat()}-{tok}.jpg"
    with ThreadPoolExecutor(max_workers=1) as pool:
        thumb_future = pool.submit(upload_bytes, "mosque-proofs", thumb_path, thumb_bytes, mime, False)
        photo_ok = upload_bytes("mosque-proofs", photo_path, image_bytes, mime, overwrite=False)
        thumb_ok = thumb_future.result()
    if not photo_ok or not thumb_ok:
        cleanup_paths = ([photo_path] if photo_ok else []) + ([thumb_path] if thumb_ok else [])
        if cleanup_paths:
            try:
                get_admin().storage.from_("mosque-proofs").remove(cleanup_paths)
            except Exception:
                pass
        if not photo_ok:
            return _upload_failure_response("Could not upload your photo. Please try again.", "mosque-proofs")
        return _upload_failure_response("Could not upload photo thumbnail. Please try again.", "mosque-proofs")

    server_utc_now = datetime.now(timezone.utc).isoformat()
    insert_row = {
        "user_id": uid,
        "attendance_date": today.isoformat(),
        "photo_path": photo_path,
        "thumb_path": thumb_path,
    }
    try:
        try:
            ins_res = db_call(lambda c: c.table("attendances").insert(insert_row).execute())
        except Exception as col_err:
            if _is_missing_column_error(col_err):
                basic_row = {k: v for k, v in insert_row.items() if k != "thumb_path"}
                ins_res = db_call(lambda c: c.table("attendances").insert(basic_row).execute())
            else:
                raise
    except Exception as e:
        # Roll back only this attempt's storage objects so no orphan files remain.
        try:
            get_admin().storage.from_("mosque-proofs").remove([photo_path, thumb_path])
        except Exception:
            pass
        if getattr(e, "code", None) == "23505" or "23505" in str(e) or "duplicate key" in str(e).lower():
            return jsonify(error="You have already submitted your Fajr attendance today."), 400
        logger.warning("Attendance insert failed: %s", _safe_err_msg(e))
        if _is_expired_error(e):
            return jsonify(error="Your session has expired. Please log in again."), 401
        if _is_transient_network_error(e):
            return jsonify(error="Could not reach the server. Please try again in a moment."), 503
        if _is_schema_or_perm_error(e):
            return jsonify(error="Database table 'attendances' or permissions are missing. Please run the latest schema.sql in Supabase SQL Editor."), 500
        return jsonify(error="Could not save your attendance. Please try again."), 500

    inserted_row = (ins_res.data[0] if getattr(ins_res, "data", None) else {}) or {}
    created_at = inserted_row.get("created_at") or server_utc_now

    stats = self_stats()
    return jsonify(
        ok=True,
        today_status="completed",
        attendance_id=inserted_row.get("id"),
        attendance_date=today.isoformat(),
        created_at=created_at,
        photo_url=signed_url("mosque-proofs", photo_path),
        thumb_url=signed_url("mosque-proofs", thumb_path),
        streak=stats["streak"],
        longest_streak=stats["longest_streak"],
    )


@app.get("/api/attendance/history")
@login_required
def api_attendance_history():
    user = current_user()
    uid = user["id"]
    tz = user.get("timezone") or "UTC"
    rows = _query_attendances(
        ATTENDANCE_FULL_COLS,
        lambda c, cols: c.table("attendances")
        .select(cols)
        .eq("user_id", uid)
        .order("attendance_date", desc=True)
        .limit(60)
        .execute(),
    )
    thumb_paths = []
    parsed_rows = []
    for r in rows:
        path = r.get("photo_path")
        tpath = r.get("thumb_path") or path
        expired = bool(r.get("photo_expired_at")) or (not path and not r.get("thumb_path"))
        active_tpath = tpath if (tpath and not expired) else None
        if active_tpath:
            thumb_paths.append(active_tpath)
        parsed_rows.append((r, expired, active_tpath))

    url_map = signed_urls_map("mosque-proofs", thumb_paths) if thumb_paths else {}
    entries = []
    for r, expired, active_tpath in parsed_rows:
        entries.append({
            "id": r.get("id"),
            "attendance_date": r["attendance_date"],
            "created_at": r.get("created_at"),
            "status": "completed",
            "expired": expired,
            "thumb_url": url_map.get(active_tpath) if active_tpath else None,
        })
    return jsonify(
        dates=[r["attendance_date"] for r in rows],
        entries=entries,
        timezone=tz,
    )


@app.get("/api/attendance/photo/<attendance_id>")
@login_required
def api_attendance_photo_by_id(attendance_id):
    """Return a short-lived signed URL for the full original photo on demand (up to 2 views for friends)."""
    uid = current_user()["id"]
    rows = _query_attendances(
        "id,user_id,attendance_date,photo_path,thumb_path,photo_expired_at,created_at",
        lambda c, cols: c.table("attendances").select(cols).eq("id", attendance_id).limit(1).execute(),
    )
    rec = rows[0] if rows else None
    if not rec:
        return jsonify(error="Attendance photo not found."), 404

    expired = bool(rec.get("photo_expired_at")) or not rec.get("photo_path")
    if expired:
        return jsonify(
            expired=True,
            already_viewed=False,
            photo_url=None,
            attendance_date=rec.get("attendance_date"),
            created_at=rec.get("created_at"),
            message="This photo expired after 30 days. The attendance record is preserved.",
        )

    is_friend_view = rec.get("user_id") != uid
    url_expiry = 120 if is_friend_view else 3600
    view_count = 0
    views_left = None
    existing_view = None
    prev_count = 0
    thumb_path = rec.get("thumb_path") if rec.get("thumb_path") != rec.get("photo_path") else None

    def _lookup_friend_view():
        if _use_schema_fallback("snap_views_missing"):
            return None
        client = get_admin()
        try:
            if _use_schema_fallback("snap_views_col"):
                return _first(
                    client.table("snap_views")
                    .select("attendance_id")
                    .eq("attendance_id", attendance_id)
                    .eq("viewer_id", uid)
                    .limit(1)
                    .execute()
                )
            try:
                return _first(
                    client.table("snap_views")
                    .select("attendance_id,view_count")
                    .eq("attendance_id", attendance_id)
                    .eq("viewer_id", uid)
                    .limit(1)
                    .execute()
                )
            except Exception as col_err:
                if _is_missing_column_error(col_err):
                    _mark_schema_fallback("snap_views_col")
                    return _first(
                        client.table("snap_views")
                        .select("attendance_id")
                        .eq("attendance_id", attendance_id)
                        .eq("viewer_id", uid)
                        .limit(1)
                        .execute()
                    )
                raise
        except Exception as view_err:
            if _is_schema_or_perm_error(view_err):
                _mark_schema_fallback("snap_views_missing")
            logger.debug("Snap view check skipped: %s", _safe_err_msg(view_err))
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        view_future = pool.submit(_lookup_friend_view) if is_friend_view else None
        thumb_future = pool.submit(signed_url, "mosque-proofs", thumb_path, url_expiry) if thumb_path else None
        photo_url = signed_url("mosque-proofs", rec["photo_path"], expiry=url_expiry)
        if view_future is not None:
            existing_view = view_future.result()
        thumb_url = thumb_future.result() if thumb_future is not None else None

    if is_friend_view:
        db_count = int(existing_view.get("view_count") or 1) if existing_view else 0
        prev_count = max(db_count, _get_mem_snap_view(attendance_id, uid))
        if prev_count >= MAX_FRIEND_SNAP_VIEWS:
            return jsonify(
                expired=False,
                already_viewed=True,
                limited_view=True,
                view_count=prev_count,
                max_views=MAX_FRIEND_SNAP_VIEWS,
                views_left=0,
                photo_url=None,
                attendance_date=rec.get("attendance_date"),
                created_at=rec.get("created_at"),
                message=f"Already viewed {MAX_FRIEND_SNAP_VIEWS} times — this Fajr snap is no longer available.",
            )

    if not photo_url and thumb_url:
        photo_url = thumb_url
    if not photo_url:
        if has_request_context() and getattr(g, "_last_sign_not_found", False):
            return jsonify(error="This snap photo is no longer available in storage."), 404
        return jsonify(error="Could not load this Fajr snap photo right now. Please try again."), 502

    if is_friend_view:
        view_count = prev_count + 1
        views_left = max(0, MAX_FRIEND_SNAP_VIEWS - view_count)
        _set_mem_snap_view(attendance_id, uid, view_count)
        if not _use_schema_fallback("snap_views_missing"):
            try:
                admin = get_admin()
                if existing_view is None:
                    if _use_schema_fallback("snap_views_col"):
                        admin.table("snap_views").insert(
                            {"attendance_id": attendance_id, "viewer_id": uid}
                        ).execute()
                    else:
                        try:
                            admin.table("snap_views").insert(
                                {"attendance_id": attendance_id, "viewer_id": uid, "view_count": 1}
                            ).execute()
                        except Exception as write_err:
                            if _is_missing_column_error(write_err):
                                _mark_schema_fallback("snap_views_col")
                                admin.table("snap_views").insert(
                                    {"attendance_id": attendance_id, "viewer_id": uid}
                                ).execute()
                            else:
                                raise
                elif not _use_schema_fallback("snap_views_col"):
                    try:
                        admin.table("snap_views").update(
                            {"view_count": view_count}
                        ).eq("attendance_id", attendance_id).eq("viewer_id", uid).execute()
                    except Exception as upd_err:
                        if _is_missing_column_error(upd_err):
                            _mark_schema_fallback("snap_views_col")
                        else:
                            raise
            except Exception as view_err:
                if _is_schema_or_perm_error(view_err):
                    _mark_schema_fallback("snap_views_missing")
                logger.debug("Snap view write skipped: %s", _safe_err_msg(view_err))

    return jsonify(
        expired=False,
        already_viewed=False,
        limited_view=is_friend_view,
        view_count=view_count if is_friend_view else None,
        max_views=MAX_FRIEND_SNAP_VIEWS if is_friend_view else None,
        views_left=views_left,
        photo_url=photo_url,
        thumb_url=thumb_url,
        attendance_date=rec.get("attendance_date"),
        created_at=rec.get("created_at"),
    )


@app.get("/api/attendance/photo")
@login_required
def api_attendance_photo():
    """Signed URL for the user's most recent mosque proof photo."""
    uid = current_user()["id"]
    rows = _query_attendances(
        "photo_path,photo_expired_at",
        lambda c, cols: c.table("attendances")
        .select(cols)
        .eq("user_id", uid)
        .order("attendance_date", desc=True)
        .limit(1)
        .execute(),
    )
    rec = rows[0] if rows else None
    if not rec or rec.get("photo_expired_at") or not rec.get("photo_path"):
        return jsonify(photo_url=None)
    return jsonify(photo_url=signed_url("mosque-proofs", rec["photo_path"]))


# ---------------------------------------------------------------------------
# Sadaqah Penalty API (₹10 or ₹20 screenshot for missed Fajr)
# ---------------------------------------------------------------------------
@app.get("/api/sadaqah")
@login_required
def api_sadaqah():
    user = current_user()
    uid = user["id"]
    try:
        profile = _first(db_call(
            lambda c: c.table("profiles")
            .select("id,name,avatar_url,timezone,created_at")
            .eq("id", uid)
            .limit(1)
            .execute()
        ), {}) or {}
        tz = profile.get("timezone") or user.get("timezone") or "UTC"
        if profile.get("timezone") and profile.get("timezone") != user.get("timezone"):
            session["user"]["timezone"] = profile["timezone"]
            session.modified = True

        summary = user_sadaqah_summary(uid, tz, profile_created_at=profile.get("created_at"))

        # Shared Sadaqah board is visible to everyone signed into the app
        admin = get_admin()
        proof_rows = (
            admin.table("sadaqah_proofs")
            .select("id,user_id,missed_date,amount_inr,screenshot_path,note,created_at")
            .order("created_at", desc=True)
            .limit(50)
            .execute()
            .data
        )

        user_ids = list({r["user_id"] for r in proof_rows})
        prof_map = {}
        if user_ids:
            profs = (
                admin.table("profiles")
                .select("id,name,avatar_url")
                .in_("id", user_ids)
                .execute()
                .data
            )
            prof_map = {p["id"]: p for p in profs}
    except Exception as e:
        logger.warning("Sadaqah load failed: %s", _safe_err_msg(e))
        if _is_expired_error(e):
            return jsonify(error="Your session has expired. Please log in again."), 401
        if _is_transient_network_error(e):
            return jsonify(error="Could not reach the server. Please try again in a moment."), 503
        if _is_schema_or_perm_error(e):
            return jsonify(error="Database tables or permissions for Sadaqah are missing. Please run the latest schema.sql in Supabase SQL Editor."), 500
        return jsonify(error="Could not load Sadaqah data. Please try again."), 500

    screenshot_paths = [r.get("screenshot_path") for r in proof_rows if r.get("screenshot_path")]
    url_map = signed_urls_map("sadaqah-proofs", screenshot_paths) if screenshot_paths else {}
    feed = []
    for r in proof_rows:
        p = prof_map.get(r["user_id"], {})
        path = r.get("screenshot_path")
        feed.append({
            "id": r.get("id"),
            "user_id": r["user_id"],
            "user_name": p.get("name") or ("You" if r["user_id"] == uid else "Friend"),
            "avatar_url": avatar_url(p.get("avatar_url")),
            "is_own": r["user_id"] == uid,
            "missed_date": r["missed_date"],
            "amount_inr": r["amount_inr"],
            "note": r.get("note") or "",
            "created_at": r.get("created_at"),
            "screenshot_url": url_map.get(path) if path else None,
        })

    friends_status = []
    try:
        all_profs = _data(
            admin.table("profiles").select("id,name,avatar_url,timezone,created_at").execute(),
            [],
        ) or []
        all_att = _data(
            admin.table("attendances").select("user_id,attendance_date").execute(),
            [],
        ) or []
        all_sad = _data(
            admin.table("sadaqah_proofs").select("user_id,missed_date,amount_inr").execute(),
            [],
        ) or []

        att_map = defaultdict(list)
        for r in all_att:
            att_map[r["user_id"]].append(r["attendance_date"])
        sad_map = defaultdict(list)
        for r in all_sad:
            sad_map[r["user_id"]].append(r)

        for p in all_profs:
            pid = p.get("id")
            if not pid:
                continue
            ptz = p.get("timezone") or "UTC"
            ptoday = local_today(ptz)
            pnow = datetime.now(user_zone(ptz))
            pdates = att_map.get(pid, [])
            psub = ptoday.isoformat() in pdates
            pmissed = (not psub) and pnow >= deadline_dt(ptz)
            pstreak, plongest = compute_streaks(pdates, ptoday, pmissed)
            pjoined = _parse_iso_in_zone(p.get("created_at"), ptz)
            pmissed_dates = compute_missed_dates(
                pdates,
                ptoday,
                today_missed=pmissed,
                joined_local_dt=pjoined,
                deadline_time=time(DEADLINE_HOUR, DEADLINE_MINUTE),
            )
            ppaid_rows = sad_map.get(pid, [])
            ppaid_dates = {r["missed_date"] for r in ppaid_rows}
            ppending_cnt = sum(1 for d in pmissed_dates if d not in ppaid_dates)
            ppaid_inr = sum(int(r.get("amount_inr") or 0) for r in ppaid_rows)
            friends_status.append({
                "id": pid,
                "name": p.get("name") or ("You" if pid == uid else "Member"),
                "avatar_url": avatar_url(p.get("avatar_url")),
                "is_own": pid == uid,
                "streak": pstreak,
                "longest_streak": plongest,
                "today_status": "completed" if psub else ("missed" if pmissed else "pending"),
                "missed_today": pmissed,
                "total_missed": len(pmissed_dates),
                "pending_sadaqah_count": ppending_cnt,
                "total_sadaqah_paid_inr": ppaid_inr,
                "sadaqah_status": _sadaqah_status_for(ppending_cnt, ppaid_inr),
            })

        friends_status.sort(
            key=lambda x: (
                1 if x["pending_sadaqah_count"] > 0 else 0,
                1 if x["missed_today"] else 0,
                1 if x["is_own"] else 0,
                x["total_sadaqah_paid_inr"],
            ),
            reverse=True,
        )
    except Exception as e:
        logger.warning("Global missed/sadaqah status fallback to friends: %s", _safe_err_msg(e))
        friends_status = [
            {
                "id": uid,
                "name": profile.get("name") or user.get("name") or "You",
                "avatar_url": avatar_url(profile.get("avatar_url")),
                "is_own": True,
                "streak": 0,
                "longest_streak": 0,
                "today_status": "pending",
                "missed_today": False,
                "total_missed": summary["total_missed"],
                "pending_sadaqah_count": len(summary["pending_dates"]),
                "total_sadaqah_paid_inr": summary["total_paid_inr"],
                "sadaqah_status": _sadaqah_status_for(len(summary["pending_dates"]), summary["total_paid_inr"]),
            }
        ]

    return jsonify({
        "timezone": tz,
        "today": local_today(tz).isoformat(),
        "start_time": FAJR_START_TIME,
        "deadline": FAJR_DEADLINE,
        "missed_dates": summary["missed_dates"],
        "pending_dates": summary["pending_dates"],
        "total_missed": summary["total_missed"],
        "total_paid_inr": summary["total_paid_inr"],
        "friends_status": friends_status,
        "feed": feed,
    })


@app.post("/api/sadaqah/submit")
@login_required
def api_submit_sadaqah():
    user = current_user()
    uid = user["id"]
    try:
        profile = _first(db_call(
            lambda c: c.table("profiles")
            .select("timezone,created_at")
            .eq("id", uid)
            .limit(1)
            .execute()
        ), {}) or {}
    except Exception as e:
        logger.warning("Sadaqah profile lookup failed: %s", _safe_err_msg(e))
        if _is_schema_or_perm_error(e):
            return jsonify(error="Database permissions are missing. Please run the latest schema.sql in Supabase SQL Editor."), 500
        return jsonify(error="Could not verify your profile. Please try again."), 500
    tz = profile.get("timezone") or user.get("timezone") or "UTC"
    if profile.get("timezone") and profile.get("timezone") != user.get("timezone"):
        session["user"]["timezone"] = profile["timezone"]
        session.modified = True

    missed_date = (request.form.get("missed_date") or "").strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", missed_date):
        return jsonify(error="Please select a valid date."), 400

    try:
        parsed_date = datetime.strptime(missed_date, "%Y-%m-%d").date()
    except ValueError:
        return jsonify(error="Please select a valid date."), 400

    today = local_today(tz)
    if parsed_date > today:
        return jsonify(error="You cannot submit Sadaqah proof for a future date."), 400

    try:
        amount = int((request.form.get("amount") or "").strip())
    except ValueError:
        amount = 0
    if amount not in (10, 20):
        return jsonify(error="Sadaqah amount must be ₹10 or ₹20."), 400

    note = (request.form.get("note") or "").strip()[:140]

    try:
        existing_proof = db_call(
            lambda c: c.table("sadaqah_proofs")
            .select("id")
            .eq("user_id", uid)
            .eq("missed_date", missed_date)
            .execute()
        ).data
    except Exception as e:
        logger.warning("Sadaqah existing check failed: %s", _safe_err_msg(e))
        if _is_schema_or_perm_error(e):
            return jsonify(error="Database table 'sadaqah_proofs' or permissions are missing. Please run the latest schema.sql in Supabase SQL Editor."), 500
        return jsonify(error="Could not check existing Sadaqah records. Please try again."), 500
    if existing_proof:
        return jsonify(error="Sadaqah proof has already been shared for that date."), 400

    file = request.files.get("screenshot")
    if not file or not file.filename:
        return jsonify(error="Please upload your Sadaqah bill or payment photo."), 400

    ok, image_bytes, mime, err = process_image(file)
    if not ok:
        return jsonify(error=err), 400

    screenshot_path = f"{uid}/{missed_date}-{secrets.token_hex(4)}.jpg"
    if not upload_bytes("sadaqah-proofs", screenshot_path, image_bytes, mime, overwrite=False):
        return jsonify(error="Could not upload your photo. Please check that the 'sadaqah-proofs' bucket exists (run schema.sql) and try again."), 500

    server_utc_now = datetime.now(timezone.utc).isoformat()
    try:
        ins_res = db_call(
            lambda c: c.table("sadaqah_proofs").insert({
                "user_id": uid,
                "missed_date": missed_date,
                "amount_inr": amount,
                "screenshot_path": screenshot_path,
                "note": note or None,
            }).execute()
        )
    except Exception as e:
        try:
            get_admin().storage.from_("sadaqah-proofs").remove([screenshot_path])
        except Exception:
            pass
        if getattr(e, "code", None) == "23505" or "23505" in str(e) or "duplicate key" in str(e).lower():
            return jsonify(error="Sadaqah proof has already been shared for that date."), 400
        logger.warning("Sadaqah insert failed: %s", _safe_err_msg(e))
        if _is_schema_or_perm_error(e):
            return jsonify(error="Database table 'sadaqah_proofs' or permissions are missing. Please run the latest schema.sql in Supabase SQL Editor."), 500
        return jsonify(error="Could not save your Sadaqah proof. Please try again."), 500

    row = (ins_res.data[0] if getattr(ins_res, "data", None) else {}) or {}
    return jsonify(
        ok=True,
        missed_date=missed_date,
        amount_inr=amount,
        created_at=row.get("created_at") or server_utc_now,
        screenshot_url=signed_url("sadaqah-proofs", screenshot_path),
    )


# ---------------------------------------------------------------------------
# Friends API
# ---------------------------------------------------------------------------
@app.get("/api/friends")
@login_required
def api_friends():
    return jsonify(friends=friends_with_streaks())


@app.get("/api/friend/requests")
@login_required
def api_friend_requests():
    uid = current_user()["id"]
    incoming = db_call(
        lambda c: c.table("friend_requests").select("id,sender_id,sender_name,created_at")
        .eq("receiver_id", uid).order("created_at", desc=True).execute()
    ).data
    outgoing = db_call(
        lambda c: c.table("friend_requests").select("id,receiver_id,receiver_name,created_at")
        .eq("sender_id", uid).order("created_at", desc=True).execute()
    ).data
    return jsonify(incoming=incoming, outgoing=outgoing)


@app.post("/api/friend/request")
@login_required
def api_send_friend_request():
    uid = current_user()["id"]
    code = (request.get_json(silent=True) or {}).get("friend_code", "").strip().upper()
    if not re.match(r"^[A-Z0-9]{6}$", code):
        return jsonify(error="Invalid friend code. Codes are 6 characters, e.g. AB12CD."), 400

    try:
        res = db_call(lambda c: c.rpc("get_profile_by_friend_code", {"code": code}).execute())
        matches = _data(res, []) or []
    except Exception as e:
        logger.warning("friend code lookup failed: %s", _safe_err_msg(e))
        if _is_expired_error(e):
            return jsonify(error="Your session has expired. Please log in again."), 401
        if _is_transient_network_error(e):
            return jsonify(error="Could not reach the server. Please try again in a moment."), 503
        if _is_schema_or_perm_error(e):
            return jsonify(error="Database function or permissions are missing. Please run the latest schema.sql in Supabase SQL Editor."), 500
        return jsonify(error="Could not look up this friend code. Please try again."), 500

    if not matches:
        return jsonify(error="No user found with this friend code."), 404
    target = matches[0]
    tid = target["id"]
    if tid == uid:
        return jsonify(error="That is your own friend code!"), 400

    already = _first(db_call(
        lambda c: c.table("friendships").select("user_id")
        .eq("user_id", uid).eq("friend_id", tid).limit(1).execute()
    ))
    if already:
        return jsonify(error="You are already friends."), 400

    pending_out = _first(db_call(
        lambda c: c.table("friend_requests").select("id")
        .eq("sender_id", uid).eq("receiver_id", tid).limit(1).execute()
    ))
    pending_in = None if pending_out else _first(db_call(
        lambda c: c.table("friend_requests").select("id")
        .eq("sender_id", tid).eq("receiver_id", uid).limit(1).execute()
    ))
    if pending_out or pending_in:
        return jsonify(error="A friend request is already pending."), 400

    my_name = current_user().get("name") or "Friend"
    try:
        db_call(
            lambda c: c.table("friend_requests").insert({
                "sender_id": uid,
                "receiver_id": tid,
                "sender_name": my_name,
                "receiver_name": target["name"],
            }).execute()
        )
    except Exception as e:
        logger.warning("friend request insert failed: %s", _safe_err_msg(e))
        if _is_expired_error(e):
            return jsonify(error="Your session has expired. Please log in again."), 401
        if _is_transient_network_error(e):
            return jsonify(error="Could not reach the server. Please try again in a moment."), 503
        if _is_schema_or_perm_error(e):
            return jsonify(error="Database permissions for friend requests are missing. Please run the latest schema.sql in Supabase SQL Editor."), 500
        return jsonify(error="Could not send the request. Please try again."), 500

    return jsonify(ok=True, message=f"Friend request sent to {target['name']}!")


@app.post("/api/friend/request/<request_id>/accept")
@login_required
def api_accept_friend_request(request_id):
    uid = current_user()["id"]
    req = _first(db_call(
        lambda c: c.table("friend_requests").select("id,sender_id,receiver_id")
        .eq("id", request_id).limit(1).execute()
    ))
    if not req or req.get("receiver_id") != uid:
        return jsonify(error="Request not found."), 404

    admin = get_admin()
    sender_id = req["sender_id"]
    try:
        for u_a, u_b in ((uid, sender_id), (sender_id, uid)):
            try:
                admin.table("friendships").insert({"user_id": u_a, "friend_id": u_b}).execute()
            except Exception as ins_err:
                if getattr(ins_err, "code", None) != "23505" and "23505" not in str(ins_err):
                    raise
        admin.table("friend_requests").delete().eq("id", request_id).execute()
    except Exception as e:
        logger.warning("accept request failed for %s: %s", request_id, _safe_err_msg(e))
        if _is_expired_error(e):
            role = _jwt_role(SUPABASE_SERVICE_ROLE_KEY)
            if role and role != "service_role":
                return jsonify(
                    error=f"Server Supabase misconfiguration: SUPABASE_SERVICE_ROLE_KEY has role '{role}' instead of 'service_role'."
                ), 500
        return jsonify(error="Could not accept the request. Please try again."), 500

    return jsonify(ok=True)


@app.post("/api/friend/request/<request_id>/reject")
@login_required
def api_reject_friend_request(request_id):
    uid = current_user()["id"]
    req = _first(db_call(
        lambda c: c.table("friend_requests").select("id,receiver_id")
        .eq("id", request_id).limit(1).execute()
    ))
    if not req or req.get("receiver_id") != uid:
        return jsonify(error="Request not found."), 404
    db_call(lambda c: c.table("friend_requests").delete().eq("id", request_id).execute())
    return jsonify(ok=True)


@app.post("/api/friend/remove")
@login_required
def api_remove_friend():
    uid = current_user()["id"]
    friend_id = (request.get_json(silent=True) or {}).get("friend_id")
    if not friend_id:
        return jsonify(error="Missing friend id."), 400

    existing = _first(db_call(
        lambda c: c.table("friendships").select("user_id")
        .eq("user_id", uid).eq("friend_id", friend_id).limit(1).execute()
    ))
    if not existing:
        return jsonify(error="This person is not in your friend list."), 404

    admin = get_admin()
    admin.table("friendships").delete().eq("user_id", uid).eq("friend_id", friend_id).execute()
    admin.table("friendships").delete().eq("user_id", friend_id).eq("friend_id", uid).execute()
    return jsonify(ok=True)


# ---------------------------------------------------------------------------
# Profile API
# ---------------------------------------------------------------------------
@app.get("/api/profile")
@login_required
def api_profile():
    uid = current_user()["id"]
    p = _first(db_call(
        lambda c: c.table("profiles").select("*").eq("id", uid).limit(1).execute()
    ))
    if not p:
        return jsonify(error="Profile not found."), 404

    stats = self_stats()
    session["user"].update({
        "name": p["name"],
        "friend_code": p.get("friend_code") or "",
        "timezone": p.get("timezone") or "UTC",
        "avatar_url": p.get("avatar_url"),
    })
    session.modified = True
    return jsonify({
        "name": p["name"],
        "email": p["email"],
        "friend_code": p.get("friend_code"),
        "avatar_url": avatar_url(p.get("avatar_url")),
        "timezone": p.get("timezone") or "UTC",
        "joined_at": p.get("created_at"),
        **stats,
    })


@app.post("/api/profile")
@login_required
def api_update_profile():
    uid = current_user()["id"]
    data = request.get_json(silent=True) or {}
    updates = {}

    name = (data.get("name") or "").strip()
    if name and name != current_user().get("name"):
        if len(name) > 60:
            return jsonify(error="Name is too long (maximum 60 characters)."), 400
        updates["name"] = name

    tz = (data.get("timezone") or "").strip()
    if tz and tz != current_user().get("timezone"):
        try:
            ZoneInfo(tz)
        except Exception:
            return jsonify(error="Invalid timezone."), 400
        updates["timezone"] = tz

    if updates:
        db_call(lambda c: c.table("profiles").update(updates).eq("id", uid).execute())
        session["user"].update(updates)
        session.modified = True

    return jsonify(ok=True)


@app.post("/api/profile/avatar")
@login_required
def api_upload_avatar():
    uid = current_user()["id"]
    file = request.files.get("avatar")
    if not file or not file.filename:
        return jsonify(error="Please choose an image."), 400

    ok, image_bytes, mime, err = process_image(file, max_dim=512, square=True)
    if not ok:
        return jsonify(error=err), 400

    path = f"{uid}/avatar.jpg"
    if not upload_bytes("avatars", path, image_bytes, mime):
        return jsonify(error="Could not upload your avatar. Please try again."), 500

    db_call(lambda c: c.table("profiles").update({"avatar_url": path}).eq("id", uid).execute())
    session["user"]["avatar_url"] = path
    session.modified = True
    return jsonify(ok=True, avatar_url=avatar_url(path))


@app.post("/api/profile/timezone")
@login_required
def api_sync_timezone():
    tz = (request.get_json(silent=True) or {}).get("timezone", "").strip()
    if not tz or len(tz) > 100:
        return jsonify(ok=True)
    try:
        ZoneInfo(tz)
    except Exception:
        return jsonify(ok=True)  # ignore invalid values

    if current_user().get("timezone") != tz:
        db_call(
            lambda c: c.table("profiles").update({"timezone": tz}).eq("id", current_user()["id"]).execute()
        )
        session["user"]["timezone"] = tz
        session.modified = True
    return jsonify(ok=True)


# ---------------------------------------------------------------------------
# PWA / static
# ---------------------------------------------------------------------------
@app.route("/manifest.json")
def manifest():
    return send_from_directory(os.path.join(BASE_DIR, "static"), "manifest.json", mimetype="application/manifest+json")


@app.route("/sw.js")
def service_worker():
    return send_from_directory(os.path.join(BASE_DIR, "static"), "sw.js", mimetype="application/javascript")


@app.route("/favicon.ico")
def favicon():
    return send_from_directory(os.path.join(BASE_DIR, "static", "icons"), "favicon.ico", mimetype="image/x-icon")


# ---------------------------------------------------------------------------
# Error handlers
# ---------------------------------------------------------------------------
@app.errorhandler(404)
def not_found(e):
    if request.path.startswith("/api/"):
        return jsonify(error="Not found."), 404
    return render_template("error.html", message="Page not found."), 404


@app.errorhandler(413)
def too_large(e):
    return jsonify(error="Upload is too large. Maximum size is 6 MB."), 413


@app.errorhandler(500)
def server_error(e):
    if request.path.startswith("/api/"):
        return jsonify(error="Something went wrong. Please try again."), 500
    return render_template("error.html", message="Something went wrong. Please try again."), 500


@app.errorhandler(Exception)
def unhandled_error(e):
    from werkzeug.exceptions import HTTPException

    if isinstance(e, HTTPException):
        if request.path.startswith("/api/"):
            return jsonify(error=e.description), e.code or 500
        return render_template("error.html", message=e.description), e.code or 500

    logger.exception("Unhandled error")
    if request.path.startswith("/api/"):
        # Expired/revoked session tokens should send the user back to login.
        if _is_expired_error(e):
            return jsonify(error="Your session has expired. Please log in again."), 401
        if _is_transient_network_error(e):
            return jsonify(error="Could not reach the server. Please try again in a moment."), 503
        if _is_schema_or_perm_error(e):
            return jsonify(error="Database tables or permissions are missing. Please run the latest schema.sql in Supabase SQL Editor."), 500
        return jsonify(error="Something went wrong. Please try again."), 500
    return render_template("error.html", message="Something went wrong. Please try again."), 500


# ---------------------------------------------------------------------------
# 30-day expired mosque photo cleanup (preserves attendance records forever)
# ---------------------------------------------------------------------------
_cleanup_lock = threading.Lock()
_scheduler_started = False


def cleanup_expired_attendance_photos(retention_days=PHOTO_RETENTION_DAYS, batch_size=100):
    """Delete mosque-proofs originals & thumbnails older than `retention_days`.

    Attendance rows, profiles, friendships, and Sadaqah records are NEVER deleted.
    """
    if _missing_supabase_config():
        return {"processed": 0, "deleted_files": 0, "errors": 0, "skipped": "not_configured"}

    if not _cleanup_lock.acquire(blocking=False):
        return {"processed": 0, "deleted_files": 0, "errors": 0, "skipped": "already_running"}

    processed = 0
    deleted_files = 0
    errors = 0
    try:
        admin = get_admin()
        now_utc = datetime.now(timezone.utc)
        cutoff_iso = (now_utc - timedelta(days=retention_days)).isoformat()
        expired_at_iso = now_utc.isoformat()

        rows = (
            admin.table("attendances")
            .select("id,user_id,attendance_date,photo_path,thumb_path,created_at")
            .lt("created_at", cutoff_iso)
            .is_("photo_expired_at", "null")
            .limit(batch_size)
            .execute()
            .data
        ) or []

        for r in rows:
            att_id = r.get("id")
            paths = [p for p in (r.get("photo_path"), r.get("thumb_path")) if p]
            if paths:
                try:
                    admin.storage.from_("mosque-proofs").remove(paths)
                    _cache_invalidate_signed_urls("mosque-proofs", paths)
                    deleted_files += len(paths)
                except Exception as st_err:
                    errors += 1
                    logger.error(
                        "Failed deleting expired storage objects for attendance %s: %s",
                        att_id, _safe_err_msg(st_err),
                    )
                    continue  # leave paths intact so next cleanup run retries

            try:
                admin.table("attendances").update({
                    "photo_path": None,
                    "thumb_path": None,
                    "photo_expired_at": expired_at_iso,
                }).eq("id", att_id).execute()
                processed += 1
            except Exception as db_err:
                errors += 1
                logger.error(
                    "Failed marking attendance %s photo_expired_at after storage removal: %s",
                    att_id, _safe_err_msg(db_err),
                )
    except Exception as e:
        if _is_missing_column_error(e):
            logger.info("Expired photo cleanup skipped until schema.sql migration is run.")
            return {"processed": 0, "deleted_files": 0, "errors": 0, "skipped": "schema_migration_needed"}
        errors += 1
        logger.error("Expired photo cleanup query failed: %s", _safe_err_msg(e))
    finally:
        _cleanup_lock.release()

    if processed or errors:
        logger.info(
            "Expired photo cleanup complete (retention=%dd processed=%d deleted_files=%d errors=%d)",
            retention_days, processed, deleted_files, errors,
        )
    return {"processed": processed, "deleted_files": deleted_files, "errors": errors}


@app.post("/api/internal/cleanup-expired-photos")
def api_cleanup_expired_photos():
    """Protected endpoint for scheduled cron jobs to purge >30-day mosque photos."""
    expected = os.environ.get("CLEANUP_SECRET", "") or CLEANUP_SECRET
    if not expected:
        return jsonify(error="Cleanup endpoint is not configured (missing CLEANUP_SECRET)."), 503

    provided = request.headers.get("X-Cleanup-Secret", "")
    if not provided:
        auth_hdr = request.headers.get("Authorization", "")
        if auth_hdr.lower().startswith("bearer "):
            provided = auth_hdr[7:].strip()

    if not provided or not hmac.compare_digest(provided, expected):
        return jsonify(error="Unauthorized."), 403

    result = cleanup_expired_attendance_photos()
    status = 500 if result.get("errors") and not result.get("processed") else 200
    return jsonify(ok=True, **result), status


def _start_cleanup_scheduler():
    global _scheduler_started
    if _scheduler_started:
        return
    if os.environ.get("ENABLE_CLEANUP_SCHEDULER", "true").lower() != "true":
        return
    if _missing_supabase_config():
        return
    _scheduler_started = True

    def _loop():
        stop_wait = threading.Event()
        # Wait 60s after boot before initial pass, then run every 24 hours.
        if not stop_wait.wait(60):
            while True:
                try:
                    cleanup_expired_attendance_photos()
                except Exception as exc:
                    logger.warning("Scheduled cleanup error: %s", _safe_err_msg(exc))
                stop_wait.wait(CLEANUP_INTERVAL_SECONDS)

    t = threading.Thread(target=_loop, name="fajr-photo-cleanup", daemon=True)
    t.start()


# Start background scheduler in long-lived server processes (skipped under tests and Vercel serverless functions)
if os.environ.get("FLASK_TESTING", "").lower() != "true" and not os.environ.get("VERCEL"):
    _start_cleanup_scheduler()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    logger.info(
        "Starting Fajr Streak on http://localhost:%s (env loaded: URL=%s ANON=%s SERVICE=%s SECRET=%s)",
        port, bool(SUPABASE_URL), bool(SUPABASE_ANON_KEY), bool(SUPABASE_SERVICE_ROLE_KEY),
        app.secret_key != "dev-secret-key-change-me-in-production",
    )
    app.run(host="0.0.0.0", port=port, debug=False)

