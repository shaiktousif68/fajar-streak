"""Offline validation tests for Fajr Streak (no Supabase network needed)."""
import os
import sys

os.environ["SESSION_COOKIE_SECURE"] = "false"
os.environ["FLASK_TESTING"] = "true"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root

import app as appmod
from datetime import datetime, time, timedelta, timezone
from streaks import compute_missed_dates, compute_streaks
from PIL import Image
import io

failures = []


def check(name, cond, extra=""):
    status = "OK " if cond else "FAIL"
    print(f"[{status}] {name} {extra}")
    if not cond:
        failures.append(name)


# ---- 1. Route / template tests (no Supabase calls) ------------------------
c = appmod.app.test_client()

r = c.get("/login")
login_text = r.get_data(as_text=True)
check("login page renders with forgot password", r.status_code == 200 and "Fajr Streak" in login_text and "Forgot password?" in login_text)

r = c.get("/reset-password")
check("reset password page renders", r.status_code == 200 and "Set New Password" in r.get_data(as_text=True))

r = c.get("/dashboard")
check("anon dashboard redirects to login", r.status_code == 302 and "/login" in (r.headers.get("Location") or ""))

r = c.get("/api/dashboard")
check("anon api returns 401 json", r.status_code == 401 and r.get_json().get("error"))

r = c.get("/")
check("root redirects when anon", r.status_code == 302)

for page in ["/dashboard", "/friends", "/add-friend", "/attendance", "/sadaqah", "/profile"]:
    r = c.get(page)
    check(f"page {page} redirects anon", r.status_code == 302)

r = c.get("/nope")
check("404 handled", r.status_code == 404)

r = c.get("/manifest.json")
check("manifest served", r.status_code == 200 and "application/manifest" in (r.content_type or ""))

r = c.get("/sw.js")
check("service worker served", r.status_code == 200 and "javascript" in (r.content_type or ""))

r = c.get("/static/css/style.css")
check("css served", r.status_code == 200)

r = c.get("/static/icons/icon-512.png")
check("icon served", r.status_code == 200)

# Authenticated page rendering with a mock session (no DB calls at render time)
with appmod.app.test_client() as auth_c:
    with auth_c.session_transaction() as sess:
        sess["user"] = {
            "id": "00000000-0000-0000-0000-000000000001",
            "email": "test@example.com",
            "name": "Test User",
            "friend_code": "ABC123",
            "timezone": "UTC",
            "avatar_url": None,
            "access_token": "x",
            "refresh_token": "y",
        }
    for page in ["/dashboard", "/friends", "/add-friend", "/attendance", "/sadaqah", "/profile"]:
        r = auth_c.get(page)
        html = r.get_data(as_text=True)
        check(f"authenticated page {page} renders", r.status_code == 200 and "Fajr" in html)
        if page == "/dashboard":
            check(
                "dashboard renders simple rules and Sadaqah guide",
                "How It Works" in html and "Miss 1 Day = Streak On Hold" in html and "Miss 2 Days in a Row = Streak Broken" in html,
            )
        if page == "/attendance":
            check(
                "attendance page is camera-only and shows snap section without sadaqah banner",
                'type="file"' not in html and "Open Camera" in html and "Switch Camera" in html and 'id="sadaqahAlert"' not in html,
            )


# ---- 2. Streak engine -------------------------------------------------------
T = lambda s: __import__("datetime").date.fromisoformat(s)

d = ["2026-11-29", "2026-11-30", "2026-12-01"]  # 3-day streak ending yesterday
s, l = compute_streaks(d, T("2026-12-02"), today_missed=False)
check("streak alive when yesterday done, today pending", s == 3 and l == 3, f"-> {s},{l}")

s, l = compute_streaks(d, T("2026-12-02"), today_missed=True)
check("streak holds when only 1 day (today) is missed", s == 3 and l == 3, f"-> {s},{l}")

d_gap1 = ["2026-11-28", "2026-11-29", "2026-11-30"]  # missed 2026-12-01 (1 day)
s, l = compute_streaks(d_gap1, T("2026-12-02"), today_missed=False)
check("streak still on hold after 1 missed day while today is pending", s == 3 and l == 3, f"-> {s},{l}")

s, l = compute_streaks(d_gap1, T("2026-12-02"), today_missed=True)
check("streak breaks after 2 continuous missed days", s == 0 and l == 3, f"-> {s},{l}")

s, l = compute_streaks(["2026-11-30", "2026-12-01", "2026-12-02"], T("2026-12-02"), today_missed=False)
check("streak counts today when done", s == 3 and l == 3, f"-> {s},{l}")

s, l = compute_streaks([], T("2026-12-02"), today_missed=False)
check("empty history -> 0/0", s == 0 and l == 0, f"-> {s},{l}")

s, l = compute_streaks(["2026-11-28", "2026-11-29", "2026-12-01", "2026-12-02"], T("2026-12-02"), today_missed=False)
check("1-day missed gap holds and resumes streak", s == 4 and l == 4, f"-> {s},{l}")

s, l = compute_streaks(["2026-11-27", "2026-11-28", "2026-12-01", "2026-12-02"], T("2026-12-02"), today_missed=False)
check("2-day continuous gap breaks run while current resumes", s == 2 and l == 2, f"-> {s},{l}")

s, l = compute_streaks(["2026-11-01", "2026-11-02", "2026-11-03", "2026-11-06", "2026-11-30"], T("2026-12-02"), today_missed=True)
check("longest run of 3 preserved after 2-day miss reset", s == 0 and l == 3, f"-> {s},{l}")

# ---- 2b. Missed Fajr date calculation --------------------------------------
# Joined 2026-11-30 at 06:00 (before 10:00 deadline), attended 2026-12-01, missed 2026-11-30 & 2026-12-02
m_dates = compute_missed_dates(
    ["2026-12-01"],
    T("2026-12-02"),
    today_missed=True,
    joined_local_dt=datetime(2026, 11, 30, 6, 0, tzinfo=timezone.utc),
    deadline_time=time(10, 0),
)
check("compute_missed_dates finds missed join day and today", m_dates == ["2026-12-02", "2026-11-30"], f"-> {m_dates}")

# Joined today at 14:00 (after 10:00 deadline) -> should NOT be penalized on signup day
m_new = compute_missed_dates(
    [],
    T("2026-12-02"),
    today_missed=True,
    joined_local_dt=datetime(2026, 12, 2, 14, 0, tzinfo=timezone.utc),
    deadline_time=time(10, 0),
)
check("compute_missed_dates skips signup day when joined after deadline", m_new == [], f"-> {m_new}")

# Missing joined_local_dt must not backfill 30 phantom missed days
m_nojoin = compute_missed_dates([], T("2026-12-02"), today_missed=False, joined_local_dt=None)
check("compute_missed_dates does not backfill when join date is None", m_nojoin == [], f"-> {m_nojoin}")

# ---- 3. Image validation -----------------------------------------------------
class FakeFile:
    def __init__(self, data, name):
        self._data = data
        self.filename = name
    def read(self):
        return self._data


# valid jpeg
buf = io.BytesIO()
Image.new("RGB", (2000, 1500), (10, 30, 20)).save(buf, "JPEG")
ok, img_bytes, mime, err = appmod.process_image(FakeFile(buf.getvalue(), "mosque.jpg"))
check("valid jpeg accepted + resized", ok and len(img_bytes) < 100_000 and mime == "image/jpeg", f"-> {len(img_bytes) if img_bytes else 0}b")

# wrong extension
ok, _, _, err = appmod.process_image(FakeFile(buf.getvalue(), "mosque.txt"))
check("wrong extension rejected", not ok)

# fake image (text bytes)
ok, _, _, err = appmod.process_image(FakeFile(b"this is not an image" * 100, "photo.jpg"))
check("fake image rejected", not ok)

# too large
big = b"x" * (5 * 1024 * 1024 + 10)
ok, _, _, err = appmod.process_image(FakeFile(big, "big.jpg"))
check("oversize rejected", not ok)

# square avatar crop
ok, img_bytes, mime, err = appmod.process_image(FakeFile(buf.getvalue(), "a.png"), max_dim=512, square=True)
sq = Image.open(io.BytesIO(img_bytes))
check("avatar crop is square 512", ok and sq.size == (512, 512), f"-> {sq.size if ok else err}")

# attendance photo compression + thumbnail generation
noisy_buf = io.BytesIO()
noisy_img = Image.effect_noise((1800, 1400), 65.0).convert("RGB")
noisy_img.save(noisy_buf, "JPEG", quality=95)
ok, full_bytes, thumb_bytes, mime, err = appmod.process_attendance_photo(FakeFile(noisy_buf.getvalue(), "mosque.jpg"))
full_im = Image.open(io.BytesIO(full_bytes))
thumb_im = Image.open(io.BytesIO(thumb_bytes))
check(
    "process_attendance_photo compresses below 500KB and builds <=320px thumbnail",
    ok and len(full_bytes) <= 500 * 1024 and len(thumb_bytes) < len(full_bytes) and max(thumb_im.size) <= 320 and max(full_im.size) <= 1280,
    f"-> full={len(full_bytes)}B {full_im.size}, thumb={len(thumb_bytes)}B {thumb_im.size}",
)

# ---- 4. friend code format ---------------------------------------------------
import re as _re
from types import SimpleNamespace
from unittest.mock import patch

with patch.object(appmod, "SUPABASE_URL", ""):
    sample = appmod.generate_friend_code()
check("friend code is 6 chars from safe alphabet", _re.fullmatch(r"[A-HJ-NP-Z2-9]{6}", sample) is not None, f"-> {sample}")

# ---- 5. timezone helpers -----------------------------------------------------
check("local_today works", appmod.local_today("Asia/Karachi") is not None)
check("invalid tz falls back to UTC", appmod.user_zone("Not/AZone").key == "UTC")
check("deadline_dt builds correct time", appmod.deadline_dt("UTC").hour == appmod.DEADLINE_HOUR)

# ---- 6. signup config, error mapping & rollback ------------------------------
with patch.object(appmod, "SUPABASE_URL", ""), \
     patch.object(appmod, "SUPABASE_ANON_KEY", ""), \
     patch.object(appmod, "SUPABASE_SERVICE_ROLE_KEY", ""):
    r = c.post("/api/auth/signup", json={"name": "Bilal", "email": "bilal@example.com", "password": "password123"})
    check("signup reports missing config clearly", r.status_code == 503 and "not configured" in (r.get_json() or {}).get("error", "").lower(), f"-> {r.status_code} {r.get_json()}")

check("friendly_auth_error maps disabled signups", "disabled" in appmod.friendly_auth_error(Exception("Signups not allowed for this instance"), "fallback").lower())
check("friendly_auth_error maps network timeout", "reach" in appmod.friendly_auth_error(Exception("httpx.ConnectTimeout: timed out"), "fallback").lower())
check("friendly_auth_error maps empty AuthRetryableError", "reach" in appmod.friendly_auth_error(appmod.AuthRetryableError("", 0), "fallback").lower())
try:
    _auth_api_err = appmod.AuthApiError("Error sending confirmation email", 500, None)
except TypeError:
    _auth_api_err = appmod.AuthApiError("Error sending confirmation email", 500)
check("friendly_auth_error surfaces AuthApiError message", appmod.friendly_auth_error(_auth_api_err, "fallback").startswith("Could not send confirmation email"))

orig_secret = appmod.SUPABASE_SERVICE_ROLE_KEY
appmod.SUPABASE_SERVICE_ROLE_KEY = "secret-service-key-value"
redacted = appmod._safe_err_msg(Exception("failed using secret-service-key-value Bearer abc.def.ghi eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoiYW5vbiJ9.sig123 password='MySecretPassword'"))
appmod.SUPABASE_SERVICE_ROLE_KEY = orig_secret
check("_safe_err_msg redacts secrets, JWTs, passwords and bearer tokens", "secret-service-key-value" not in redacted and "abc.def.ghi" not in redacted and "sig123" not in redacted and "MySecretPassword" not in redacted and "[REDACTED]" in redacted)

# ---- 7. 401 guard, maybe_single None handling, and signup/login flow ---------
login_html = c.get("/login").get_data(as_text=True)
check("login page has no .js-avatar-link (skips timezone 401)", "js-avatar-link" not in login_html)

with appmod.app.test_client() as auth_c2:
    with auth_c2.session_transaction() as sess:
        sess["user"] = {"id": "u1", "email": "u1@example.com", "name": "U1", "friend_code": "AB12CD", "timezone": "UTC", "access_token": "x", "refresh_token": "y"}
    dash_html = auth_c2.get("/dashboard").get_data(as_text=True)
    check("authenticated dashboard includes .js-avatar-link", "js-avatar-link" in dash_html)

check("_data safely handles None from maybe_single", appmod._data(None) is None and appmod._data(None, {}) == {})

# Mocked Supabase signup & login (including maybe_single returning None on 0 rows)

class FakeQuery:
    def __init__(self, store, table_name):
        self.store = store
        self.table_name = table_name
        self._filters = {}
        self._in_filters = {}
        self._lt_filters = {}
        self._is_filters = {}
        self._insert_row = None
        self._update_vals = None
        self._delete = False
        self._maybe_single = False
        self._order_col = None
        self._order_desc = False
        self._limit = None
    def select(self, *args): return self
    def eq(self, k, v): self._filters[k] = v; return self
    def in_(self, k, vals): self._in_filters[k] = set(vals); return self
    def lt(self, k, v): self._lt_filters[k] = v; return self
    def is_(self, k, v): self._is_filters[k] = v; return self
    def order(self, col, desc=False): self._order_col = col; self._order_desc = desc; return self
    def limit(self, n): self._limit = n; return self
    def maybe_single(self): self._maybe_single = True; return self
    def insert(self, row): self._insert_row = row; return self
    def update(self, vals): self._update_vals = vals; return self
    def delete(self): self._delete = True; return self
    def execute(self):
        rows = self.store.setdefault(self.table_name, [])
        if self._insert_row is not None:
            new_row = dict(self._insert_row)
            new_row.setdefault("id", f"{self.table_name}-{len(rows)+1}")
            new_row.setdefault("created_at", "2026-12-02T05:30:00+00:00")
            rows.append(new_row)
            return SimpleNamespace(data=[new_row])
        matched = [
            r for r in rows
            if all(r.get(k) == v for k, v in self._filters.items())
            and all(r.get(k) in vals for k, vals in self._in_filters.items())
            and all(str(r.get(k) or "") < str(v) for k, v in self._lt_filters.items())
            and all((r.get(k) is None if v == "null" else r.get(k) == v) for k, v in self._is_filters.items())
        ]
        if self._delete:
            for r in matched:
                if r in rows:
                    rows.remove(r)
            return SimpleNamespace(data=matched)
        if self._update_vals is not None:
            for r in matched:
                r.update(self._update_vals)
            return SimpleNamespace(data=matched)
        if self._order_col:
            matched = sorted(matched, key=lambda r: str(r.get(self._order_col) or ""), reverse=self._order_desc)
        if self._limit is not None:
            matched = matched[:self._limit]
        if self._maybe_single:
            return None if not matched else SimpleNamespace(data=matched[0])
        return SimpleNamespace(data=matched)

class FakeBucket:
    def __init__(self, removed_log, fail=False, bucket="mosque-proofs", batch_log=None):
        self.removed_log = removed_log
        self.fail = fail
        self.bucket = bucket
        self.batch_log = batch_log
    def remove(self, paths):
        if self.fail:
            raise RuntimeError("simulated storage remove error")
        self.removed_log.extend(paths)
        return paths
    def create_signed_urls(self, paths, expires_in):
        if self.batch_log is not None:
            self.batch_log.append((self.bucket, list(paths), expires_in))
        return [{"path": p, "signedURL": f"https://signed.local/{self.bucket}/{p}"} for p in paths]

class FakeAdmin:
    def __init__(self, store, fail_storage_remove=False):
        self.store = store
        self.reset_calls = []
        self.updated_passwords = []
        self.removed_paths = []
        self.batch_sign_calls = []
        self.storage = SimpleNamespace(
            from_=lambda bucket: FakeBucket(self.removed_paths, fail=fail_storage_remove, bucket=bucket, batch_log=self.batch_sign_calls)
        )
        self.auth = SimpleNamespace(
            sign_up=self._sign_up,
            sign_in_with_password=self._sign_in,
            reset_password_email=self._reset_email,
            set_session=self._set_session,
            update_user=self._update_user,
            verify_otp=self._verify_otp,
            get_user=self._get_user,
            admin=SimpleNamespace(
                delete_user=lambda uid: None,
                update_user_by_id=lambda uid, attrs: self.updated_passwords.append((uid, attrs["password"])),
            ),
        )
    def table(self, name): return FakeQuery(self.store, name)
    def rpc(self, fn_name, params):
        if fn_name == "get_profile_by_friend_code":
            code = str((params or {}).get("code") or "").upper()
            matches = [
                {"id": p["id"], "name": p["name"]}
                for p in self.store.get("profiles", [])
                if str(p.get("friend_code") or "").upper() == code
            ][:1]
            return SimpleNamespace(execute=lambda: SimpleNamespace(data=matches))
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=[]))
    def _sign_up(self, creds):
        user = SimpleNamespace(id="uid-123", email=creds["email"], user_metadata=creds.get("options", {}).get("data", {}), identities=[{"id": "1"}])
        sess = SimpleNamespace(access_token="tok-a", refresh_token="tok-r")
        return SimpleNamespace(user=user, session=sess)
    def _sign_in(self, creds):
        user = SimpleNamespace(id="uid-orphan", email=creds["email"], user_metadata={"name": "Bilal"})
        sess = SimpleNamespace(access_token="tok-a2", refresh_token="tok-r2")
        return SimpleNamespace(user=user, session=sess)
    def _reset_email(self, email, opts):
        self.reset_calls.append((email, opts))
    def _set_session(self, access, refresh):
        return SimpleNamespace(session=SimpleNamespace(access_token=access, refresh_token=refresh))
    def _update_user(self, attrs):
        self.updated_passwords.append(("session", attrs["password"]))
        return SimpleNamespace(user=SimpleNamespace(id="uid-123"))
    def _verify_otp(self, params):
        return SimpleNamespace(
            user=SimpleNamespace(id="uid-otp"),
            session=SimpleNamespace(access_token="tok-otp", refresh_token="ref-otp"),
        )
    def _get_user(self, jwt):
        return SimpleNamespace(user=SimpleNamespace(id="uid-jwt"))

fake_store = {}
fake_admin = FakeAdmin(fake_store)
with patch.object(appmod, "SUPABASE_URL", "https://example.supabase.co"), \
     patch.object(appmod, "SUPABASE_ANON_KEY", "anon-key"), \
     patch.object(appmod, "SUPABASE_SERVICE_ROLE_KEY", "srv-key"), \
     patch.object(appmod, "get_admin", return_value=fake_admin):
    with appmod.app.test_client() as sc:
        sr = sc.post("/api/auth/signup", json={"name": "Bilal", "email": "bilal@example.com", "password": "password123"})
        check("mocked signup succeeds and creates profile", sr.status_code == 200 and sr.get_json().get("ok") is True and len(fake_store.get("profiles", [])) == 1, f"-> {sr.status_code} {sr.get_json()}")
        lr = sc.post("/api/auth/login", json={"email": "orphan@example.com", "password": "password123"})
        check("login auto-syncs missing profile", lr.status_code == 200 and lr.get_json().get("ok") is True and any(p["id"] == "uid-orphan" for p in fake_store.get("profiles", [])), f"-> {lr.status_code} {lr.get_json()}")

        # Password reset endpoints
        fr_bad = sc.post("/api/auth/forgot-password", json={"email": "not-an-email"})
        check("forgot-password rejects invalid email", fr_bad.status_code == 400)
        fr_ok = sc.post("/api/auth/forgot-password", json={"email": "bilal@example.com"})
        check("forgot-password sends reset email", fr_ok.status_code == 200 and len(fake_admin.reset_calls) == 1, f"-> {fr_ok.status_code} {fr_ok.get_json()}")
        rr_bad = sc.post("/api/auth/reset-password", json={"password": "newpassword123"})
        check("reset-password requires token", rr_bad.status_code == 400)
        rr_ok = sc.post("/api/auth/reset-password", json={"password": "newpassword123", "access_token": "acc", "refresh_token": "ref"})
        check("reset-password updates via recovery session", rr_ok.status_code == 200 and ("session", "newpassword123") in fake_admin.updated_passwords, f"-> {rr_ok.status_code} {rr_ok.get_json()}")
        rr_otp = sc.post("/api/auth/reset-password", json={"password": "newpassword456", "token_hash": "thash"})
        check("reset-password updates via token_hash", rr_otp.status_code == 200 and ("session", "newpassword456") in fake_admin.updated_passwords, f"-> {rr_otp.status_code} {rr_otp.get_json()}")

# ---- 8. Attendance timestamps & Sadaqah penalty endpoints --------------------
sadaqah_store = {
    "profiles": [
        {"id": "u-me", "name": "Tariq", "email": "t@example.com", "friend_code": "TRQ123", "timezone": "UTC", "avatar_url": None, "created_at": "2026-11-28T04:00:00+00:00"},
        {"id": "u-fr", "name": "Zaid", "email": "z@example.com", "friend_code": "ZAD456", "timezone": "UTC", "avatar_url": None, "created_at": "2026-11-28T04:00:00+00:00"},
    ],
    "friendships": [
        {"user_id": "u-me", "friend_id": "u-fr", "created_at": "2026-11-29T06:00:00+00:00"},
    ],
    "friend_requests": [
        {"id": "req-1", "sender_id": "u-req", "receiver_id": "u-me", "sender_name": "Omar", "receiver_name": "Tariq", "created_at": "2026-12-02T04:00:00+00:00"},
    ],
    "attendances": [
        {"id": "att-1", "user_id": "u-me", "attendance_date": "2026-12-01", "photo_path": "u-me/2026-12-01.jpg", "thumb_path": "u-me/thumbs/2026-12-01.jpg", "photo_expired_at": None, "created_at": "2026-12-01T05:12:00+00:00"},
        {"id": "att-fr1", "user_id": "u-fr", "attendance_date": "2026-12-01", "photo_path": "u-fr/2026-12-01.jpg", "thumb_path": "u-fr/thumbs/2026-12-01.jpg", "photo_expired_at": None, "created_at": "2026-12-01T05:15:00+00:00"},
        {"id": "att-fr2", "user_id": "u-fr", "attendance_date": "2026-12-02", "photo_path": "u-fr/2026-12-02.jpg", "thumb_path": "u-fr/thumbs/2026-12-02.jpg", "photo_expired_at": None, "created_at": "2026-12-02T05:20:00+00:00"},
    ],
    "sadaqah_proofs": [
        {"id": "sad-fr", "user_id": "u-fr", "missed_date": "2026-11-30", "amount_inr": 20, "screenshot_path": "u-fr/2026-11-30.jpg", "note": "Masjid box", "created_at": "2026-11-30T11:00:00+00:00"},
    ],
}
sadaqah_admin = FakeAdmin(sadaqah_store)
with patch.object(appmod, "SUPABASE_URL", "https://example.supabase.co"), \
     patch.object(appmod, "SUPABASE_ANON_KEY", "anon-key"), \
     patch.object(appmod, "SUPABASE_SERVICE_ROLE_KEY", "srv-key"), \
     patch.object(appmod, "get_admin", return_value=sadaqah_admin), \
     patch.object(appmod, "get_user_client", return_value=sadaqah_admin), \
     patch.object(appmod, "local_today", return_value=T("2026-12-02")), \
     patch.object(appmod, "deadline_dt", return_value=datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)), \
     patch.object(appmod, "upload_bytes", return_value=True), \
     patch.object(appmod, "signed_url", side_effect=lambda b, p, expiry=3600: f"https://signed.local/{b}/{p}"):
    with appmod.app.test_client() as sc2:
        with sc2.session_transaction() as sess:
            sess["user"] = {"id": "u-me", "email": "t@example.com", "name": "Tariq", "friend_code": "TRQ123", "timezone": "UTC", "access_token": "x", "refresh_token": "y"}

        hr = sc2.get("/api/attendance/history")
        hdata = hr.get_json() or {}
        check("attendance history returns entries with created_at and signed thumb_url", hr.status_code == 200 and len(hdata.get("entries", [])) == 1 and hdata["entries"][0].get("created_at") == "2026-12-01T05:12:00+00:00" and "signed.local/mosque-proofs/u-me/thumbs/" in (hdata["entries"][0].get("thumb_url") or "") and hdata["entries"][0].get("expired") is False, f"-> {hr.status_code} {hdata}")

        # On-demand friend snap allows 2 views: 1st & 2nd return URL, 3rd returns already_viewed=True
        orig_r = sc2.get("/api/attendance/photo/att-fr2")
        orig_j = orig_r.get_json() or {}
        check("friend snap returns full photo signed URL on 1st view (1 left)", orig_r.status_code == 200 and orig_j.get("expired") is False and orig_j.get("limited_view") is True and orig_j.get("view_count") == 1 and orig_j.get("views_left") == 1 and orig_j.get("already_viewed") is False and orig_j.get("photo_url") == "https://signed.local/mosque-proofs/u-fr/2026-12-02.jpg", f"-> {orig_r.status_code} {orig_j}")
        orig_r2 = sc2.get("/api/attendance/photo/att-fr2")
        orig_j2 = orig_r2.get_json() or {}
        check("friend snap returns full photo signed URL on 2nd view (0 left)", orig_r2.status_code == 200 and orig_j2.get("expired") is False and orig_j2.get("view_count") == 2 and orig_j2.get("views_left") == 0 and orig_j2.get("already_viewed") is False and orig_j2.get("photo_url") == "https://signed.local/mosque-proofs/u-fr/2026-12-02.jpg", f"-> {orig_r2.status_code} {orig_j2}")
        orig_r3 = sc2.get("/api/attendance/photo/att-fr2")
        orig_j3 = orig_r3.get_json() or {}
        check("friend snap blocks 3rd view after 2 views", orig_r3.status_code == 200 and orig_j3.get("already_viewed") is True and orig_j3.get("views_left") == 0 and orig_j3.get("photo_url") is None, f"-> {orig_r3.status_code} {orig_j3}")

        # Signed URL failure returns 502 error without consuming a friend snap view; missing object returns 404
        with patch.object(appmod, "signed_url", return_value=None):
            fail_r = sc2.get("/api/attendance/photo/att-fr1")
            fail_j = fail_r.get_json() or {}
            fr1_views = [v for v in sadaqah_store.get("snap_views", []) if v.get("attendance_id") == "att-fr1"]
            check(
                "failed signed URL returns 502 without consuming friend snap view",
                fail_r.status_code == 502 and bool(fail_j.get("error")) and len(fr1_views) == 0,
                f"-> {fail_r.status_code} {fail_j} views={fr1_views}",
            )

        def _missing_storage_sign(bucket, path, expiry=3600):
            from flask import g, has_request_context
            if has_request_context():
                g._last_sign_not_found = True
            return None

        with patch.object(appmod, "signed_url", side_effect=_missing_storage_sign):
            nf_r = sc2.get("/api/attendance/photo/att-fr1")
            nf_j = nf_r.get_json() or {}
            check(
                "missing storage object returns 404 cleanly",
                nf_r.status_code == 404 and "no longer available" in (nf_j.get("error") or "").lower(),
                f"-> {nf_r.status_code} {nf_j}",
            )

        # Submit attendance before deadline (uploads original + thumbnail)
        with patch.object(appmod, "datetime", wraps=datetime) as mock_dt:
            mock_dt.now.return_value = datetime(2026, 12, 2, 6, 30, tzinfo=timezone.utc)
            sub_r = sc2.post("/api/attendance/submit", data={"photo": (io.BytesIO(buf.getvalue()), "mosque-snap.jpg")}, content_type="multipart/form-data")
            sjson = sub_r.get_json() or {}
            check("attendance submit returns server UTC created_at, photo_url and thumb_url", sub_r.status_code == 200 and bool(sjson.get("created_at")) and "signed.local/mosque-proofs" in (sjson.get("photo_url") or "") and "/thumbs/" in (sjson.get("thumb_url") or ""), f"-> {sub_r.status_code} {sjson}")

            # Duplicate attendance submission same local day is blocked server-side
            dup_att = sc2.post("/api/attendance/submit", data={"photo": (io.BytesIO(buf.getvalue()), "mosque-snap.jpg")}, content_type="multipart/form-data")
            check("duplicate daily attendance submission rejected server-side", dup_att.status_code == 400 and "already submitted" in (dup_att.get_json() or {}).get("error", "").lower(), f"-> {dup_att.status_code} {dup_att.get_json()}")

        # Check Sadaqah state (2026-11-28, 2026-11-29, 2026-11-30 missed)
        sad_r = sc2.get("/api/sadaqah")
        sad_j = sad_r.get_json() or {}
        check("sadaqah lists pending missed dates and friend feed", sad_r.status_code == 200 and "2026-11-30" in sad_j.get("pending_dates", []) and len(sad_j.get("feed", [])) == 1, f"-> {sad_r.status_code} {sad_j}")

        # Reject invalid amount (must be 10 or 20)
        bad_amt = sc2.post("/api/sadaqah/submit", data={"missed_date": "2026-11-30", "amount": "15", "screenshot": (io.BytesIO(buf.getvalue()), "pay.jpg")}, content_type="multipart/form-data")
        check("sadaqah rejects amount other than 10 or 20", bad_amt.status_code == 400)

        # Reject future date
        bad_date = sc2.post("/api/sadaqah/submit", data={"missed_date": "2026-12-03", "amount": "10", "screenshot": (io.BytesIO(buf.getvalue()), "pay.jpg")}, content_type="multipart/form-data")
        check("sadaqah rejects future date", bad_date.status_code == 400)

        # Allow voluntary/bill upload on today's date even if not marked missed
        bill_ok = sc2.post("/api/sadaqah/submit", data={"missed_date": "2026-12-01", "amount": "10", "note": "Paid bill", "screenshot": (io.BytesIO(buf.getvalue()), "bill.jpg")}, content_type="multipart/form-data")
        check("sadaqah allows bill photo upload on non-future date", bill_ok.status_code == 200 and (bill_ok.get_json() or {}).get("amount_inr") == 10, f"-> {bill_ok.status_code} {bill_ok.get_json()}")

        # Valid 20 INR Sadaqah screenshot submission
        ok_sad = sc2.post("/api/sadaqah/submit", data={"missed_date": "2026-11-30", "amount": "20", "note": "UPI", "screenshot": (io.BytesIO(buf.getvalue()), "pay.jpg")}, content_type="multipart/form-data")
        ok_sj = ok_sad.get_json() or {}
        check("sadaqah accepts 20 INR proof and returns signed URL", ok_sad.status_code == 200 and ok_sj.get("amount_inr") == 20 and "signed.local/sadaqah-proofs" in (ok_sj.get("screenshot_url") or ""), f"-> {ok_sad.status_code} {ok_sj}")

        # Prevent duplicate Sadaqah proof for the same missed date
        dup_sad = sc2.post("/api/sadaqah/submit", data={"missed_date": "2026-11-30", "amount": "10", "screenshot": (io.BytesIO(buf.getvalue()), "pay.jpg")}, content_type="multipart/form-data")
        check("sadaqah prevents duplicate proof for same date", dup_sad.status_code == 400)

        # Dashboard returns friend's today snap URL, Sadaqah status, incoming requests, and combined leaderboard
        with patch.object(appmod, "datetime", wraps=datetime) as mock_dt2:
            mock_dt2.now.return_value = datetime(2026, 12, 2, 6, 30, tzinfo=timezone.utc)
            dash_r = sc2.get("/api/dashboard")
            dj = dash_r.get_json() or {}
            fr_list = dj.get("friends") or []
            lb = dj.get("leaderboard") or []
            check(
                "dashboard keeps friend photo hidden inline, surfaces one-time snap state, sadaqah status, and leaderboard",
                dash_r.status_code == 200
                and len(fr_list) == 1
                and fr_list[0].get("today_thumb_url") is None
                and fr_list[0].get("today_attendance_id") == "att-fr2"
                and fr_list[0].get("snap_view_count") == 2
                and fr_list[0].get("snap_views_left") == 0
                and fr_list[0].get("today_snap_viewed") is True
                and fr_list[0].get("can_view_snap") is False
                and "today_photo_url" not in fr_list[0]
                and fr_list[0].get("sadaqah_status") == "pending"
                and dj.get("incoming_request_count") == 1
                and len(lb) == 2
                and lb[0].get("streak", 0) >= lb[1].get("streak", 0),
                f"-> {dash_r.status_code} lb={[x.get('name') for x in lb]} fr={fr_list[0] if fr_list else None} reqs={dj.get('incoming_request_count')}",
            )
            lite_r = sc2.get("/api/dashboard?lite=1")
            lite_j = lite_r.get_json() or {}
            check("dashboard lite=1 skips friend queries for fast attendance load", lite_r.status_code == 200 and lite_j.get("friends") == [] and lite_j.get("today_status") == "completed", f"-> {lite_r.status_code}")

            # Non-friend user also sees everyone's Sadaqah payments AND missed Fajr / payment pending status on their device
            sadaqah_store["profiles"].append({"id": "u-other", "name": "Bilal", "email": "b@example.com", "friend_code": "BIL789", "timezone": "UTC", "avatar_url": None, "created_at": "2026-12-02T04:00:00+00:00"})
            with sc2.session_transaction() as sess:
                sess["user"] = {"id": "u-other", "email": "b@example.com", "name": "Bilal", "friend_code": "BIL789", "timezone": "UTC", "access_token": "x", "refresh_token": "y"}
            other_sad = sc2.get("/api/sadaqah")
            other_json = other_sad.get_json() or {}
            other_feed = other_json.get("feed") or []
            other_statuses = {x["name"]: x for x in (other_json.get("friends_status") or [])}
            check(
                "everyone sees Sadaqah payments and missed/pending payment status on their device",
                other_sad.status_code == 200
                and len(other_feed) >= 2
                and "Zaid" in other_statuses
                and other_statuses["Zaid"].get("sadaqah_status") == "pending"
                and other_statuses["Zaid"].get("total_sadaqah_paid_inr") == 20
                and "Tariq" in other_statuses
                and other_statuses["Tariq"].get("total_sadaqah_paid_inr") == 30
                and other_statuses["Tariq"].get("sadaqah_status") == "pending",
                f"-> feed={len(other_feed)} statuses={other_statuses}",
            )

            # Streak sort puts higher active streak first and 0/lost streak last (even if longest_streak is higher)
            entries = [
                {"name": "LostHighBest", "streak": 0, "longest_streak": 20, "today_status": "missed"},
                {"name": "ActiveSmall", "streak": 1, "longest_streak": 1, "today_status": "completed"},
                {"name": "ActiveTop", "streak": 5, "longest_streak": 5, "today_status": "completed"},
                {"name": "ZeroPending", "streak": 0, "longest_streak": 0, "today_status": "pending"},
            ]
            ordered = [e["name"] for e in sorted(entries, key=appmod._leaderboard_sort_key, reverse=True)]
            check("leaderboard sorts highest streak first and lost/zero streaks last", ordered == ["ActiveTop", "ActiveSmall", "ZeroPending", "LostHighBest"], f"-> {ordered}")

# ---- 8b. 30-day expired photo cleanup & history preservation -----------------
old_ts = (datetime.now(timezone.utc) - timedelta(days=35)).isoformat()
recent_ts = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
cleanup_store = {
    "profiles": [{"id": "u-exp", "name": "Hassan", "email": "h@example.com", "friend_code": "HAS111", "timezone": "UTC"}],
    "attendances": [
        {"id": "att-old", "user_id": "u-exp", "attendance_date": "2026-10-28", "photo_path": "u-exp/2026-10-28-aa.jpg", "thumb_path": "u-exp/thumbs/2026-10-28-aa.jpg", "photo_expired_at": None, "created_at": old_ts},
        {"id": "att-new", "user_id": "u-exp", "attendance_date": "2026-11-28", "photo_path": "u-exp/2026-11-28-bb.jpg", "thumb_path": "u-exp/thumbs/2026-11-28-bb.jpg", "photo_expired_at": None, "created_at": recent_ts},
    ],
}
cleanup_admin = FakeAdmin(cleanup_store)
with patch.object(appmod, "SUPABASE_URL", "https://example.supabase.co"), \
     patch.object(appmod, "SUPABASE_ANON_KEY", "anon-key"), \
     patch.object(appmod, "SUPABASE_SERVICE_ROLE_KEY", "srv-key"), \
     patch.object(appmod, "CLEANUP_SECRET", "cron-secret-123"), \
     patch.object(appmod, "get_admin", return_value=cleanup_admin), \
     patch.object(appmod, "get_user_client", return_value=cleanup_admin), \
     patch.object(appmod, "signed_url", side_effect=lambda b, p, expiry=3600: f"https://signed.local/{b}/{p}"):
    bad_cron = c.post("/api/internal/cleanup-expired-photos", headers={"X-Cleanup-Secret": "wrong"})
    check("cleanup endpoint rejects invalid secret", bad_cron.status_code == 403)

    ok_cron = c.post("/api/internal/cleanup-expired-photos", headers={"X-Cleanup-Secret": "cron-secret-123"})
    cj = ok_cron.get_json() or {}
    old_row = cleanup_store["attendances"][0]
    new_row = cleanup_store["attendances"][1]
    check(
        "30-day cleanup deletes expired photo+thumb objects while preserving attendance rows",
        ok_cron.status_code == 200
        and cj.get("processed") == 1
        and cj.get("deleted_files") == 2
        and cleanup_admin.removed_paths == ["u-exp/2026-10-28-aa.jpg", "u-exp/thumbs/2026-10-28-aa.jpg"]
        and old_row["photo_path"] is None
        and old_row["thumb_path"] is None
        and old_row["photo_expired_at"] is not None
        and old_row["attendance_date"] == "2026-10-28"
        and new_row["photo_path"] == "u-exp/2026-11-28-bb.jpg"
        and len(cleanup_store["profiles"]) == 1,
        f"-> {cj} removed={cleanup_admin.removed_paths}",
    )

    with appmod.app.test_client() as sc_exp:
        with sc_exp.session_transaction() as sess:
            sess["user"] = {"id": "u-exp", "email": "h@example.com", "name": "Hassan", "friend_code": "HAS111", "timezone": "UTC", "access_token": "x", "refresh_token": "y"}
        exp_hist = sc_exp.get("/api/attendance/history").get_json() or {}
        exp_entries = {e["id"]: e for e in exp_hist.get("entries", [])}
        exp_photo = sc_exp.get("/api/attendance/photo/att-old").get_json() or {}
        check(
            "expired attendance remains in history and photo endpoint reports expired cleanly",
            len(exp_entries) == 2
            and exp_entries["att-old"]["expired"] is True
            and exp_entries["att-old"]["thumb_url"] is None
            and exp_entries["att-old"]["attendance_date"] == "2026-10-28"
            and exp_entries["att-new"]["expired"] is False
            and exp_photo.get("expired") is True
            and exp_photo.get("photo_url") is None,
            f"-> {exp_entries.get('att-old')} {exp_photo}",
        )

# Failed storage deletion logs safely and preserves DB paths for retry
fail_store = {
    "attendances": [
        {"id": "att-fail", "user_id": "u-exp", "attendance_date": "2026-10-20", "photo_path": "u-exp/2026-10-20.jpg", "thumb_path": "u-exp/thumbs/2026-10-20.jpg", "photo_expired_at": None, "created_at": old_ts},
    ]
}
fail_admin = FakeAdmin(fail_store, fail_storage_remove=True)
with patch.object(appmod, "SUPABASE_URL", "https://example.supabase.co"), \
     patch.object(appmod, "SUPABASE_ANON_KEY", "anon-key"), \
     patch.object(appmod, "SUPABASE_SERVICE_ROLE_KEY", "srv-key"), \
     patch.object(appmod, "get_admin", return_value=fail_admin):
    fail_res = appmod.cleanup_expired_attendance_photos()
    check(
        "failed storage deletion keeps DB paths intact for safe retry",
        fail_res.get("errors") == 1 and fail_res.get("processed") == 0 and fail_store["attendances"][0]["photo_path"] == "u-exp/2026-10-20.jpg",
        f"-> {fail_res}",
    )

# ---- 8c. Batch URL signing & signed URL cache -------------------------------
batch_admin = FakeAdmin({})
appmod._signed_url_cache.clear()
with patch.object(appmod, "SUPABASE_URL", "https://example.supabase.co"), \
     patch.object(appmod, "SUPABASE_ANON_KEY", "anon-key"), \
     patch.object(appmod, "SUPABASE_SERVICE_ROLE_KEY", "srv-key"), \
     patch.object(appmod, "get_admin", return_value=batch_admin):
    m1 = appmod.signed_urls_map("mosque-proofs", ["a/1.jpg", "a/2.jpg", "a/1.jpg"])
    m2 = appmod.signed_urls_map("mosque-proofs", ["a/1.jpg", "a/2.jpg"])
    appmod._cache_invalidate_signed_urls("mosque-proofs", ["a/1.jpg"])
    m3 = appmod.signed_urls_map("mosque-proofs", ["a/1.jpg", "a/2.jpg"])
    check(
        "signed_urls_map batches uncached paths, hits cache, and respects invalidation",
        len(batch_admin.batch_sign_calls) == 2
        and batch_admin.batch_sign_calls[0][1] == ["a/1.jpg", "a/2.jpg"]
        and batch_admin.batch_sign_calls[1][1] == ["a/1.jpg"]
        and m1.get("a/1.jpg") == "https://signed.local/mosque-proofs/a/1.jpg"
        and m2.get("a/2.jpg") == "https://signed.local/mosque-proofs/a/2.jpg"
        and m3.get("a/1.jpg") == "https://signed.local/mosque-proofs/a/1.jpg",
        f"-> calls={batch_admin.batch_sign_calls}",
    )

with patch.object(appmod, "SUPABASE_URL", "not-a-url"), \
     patch.object(appmod, "SUPABASE_ANON_KEY", "not-jwt"), \
     patch.object(appmod, "SUPABASE_SERVICE_ROLE_KEY", "not-jwt"):
    sr_bad = c.post("/api/auth/signup", json={"name": "Bilal", "email": "bilal@example.com", "password": "password123"})
    check("invalid Supabase URL/key returns 503", sr_bad.status_code == 503, f"-> {sr_bad.status_code} {sr_bad.get_json()}")

# Empty-message AuthRetryableError returns 503 with reachability message (not 400 fallback)
retryable_admin = FakeAdmin({})
retryable_admin.auth.sign_up = lambda creds: (_ for _ in ()).throw(appmod.AuthRetryableError("", 0))
with patch.object(appmod, "SUPABASE_URL", "https://example.supabase.co"), \
     patch.object(appmod, "SUPABASE_ANON_KEY", "anon-key"), \
     patch.object(appmod, "SUPABASE_SERVICE_ROLE_KEY", "srv-key"), \
     patch.object(appmod, "get_admin", return_value=retryable_admin):
    sr_retry = c.post("/api/auth/signup", json={"name": "Bilal", "email": "bilal@example.com", "password": "password123"})
    check("empty AuthRetryableError returns 503", sr_retry.status_code == 503 and "reach" in (sr_retry.get_json() or {}).get("error", "").lower(), f"-> {sr_retry.status_code} {sr_retry.get_json()}")

# Profile insert failure rolls back auth user and returns 500
deleted_uids = []
rollback_admin = FakeAdmin({})
rollback_admin.auth.admin = SimpleNamespace(delete_user=lambda uid: deleted_uids.append(uid))
def _fail_profile(_name):
    raise RuntimeError("Could not find the table 'public.profiles' in the schema cache")
rollback_admin.table = lambda name: SimpleNamespace(
    select=lambda *a: SimpleNamespace(
        eq=lambda *a2: SimpleNamespace(
            limit=lambda *a3: SimpleNamespace(execute=lambda: SimpleNamespace(data=[]))
        )
    ),
    insert=lambda row: SimpleNamespace(execute=lambda: _fail_profile(name)),
)
with patch.object(appmod, "SUPABASE_URL", "https://example.supabase.co"), \
     patch.object(appmod, "SUPABASE_ANON_KEY", "anon-key"), \
     patch.object(appmod, "SUPABASE_SERVICE_ROLE_KEY", "srv-key"), \
     patch.object(appmod, "get_admin", return_value=rollback_admin):
    sr_prof = c.post("/api/auth/signup", json={"name": "Bilal", "email": "bilal@example.com", "password": "password123"})
    check("profile failure rolls back auth user and returns 500", sr_prof.status_code == 500 and deleted_uids == ["uid-123"], f"-> {sr_prof.status_code} {deleted_uids}")

# ---- 9. ProxyFix & HTTPS enforcement behind Render/reverse proxy -------------
orig_cookie_sec = appmod.app.config["SESSION_COOKIE_SECURE"]
appmod.app.config["SESSION_COOKIE_SECURE"] = True
try:
    r_http = c.get("/attendance", headers={"Host": "fajr-streak.onrender.com", "X-Forwarded-Proto": "http", "X-Forwarded-Host": "fajr-streak.onrender.com"})
    check("proxied HTTP request redirects to HTTPS", r_http.status_code == 301 and (r_http.headers.get("Location") or "").startswith("https://fajr-streak.onrender.com/attendance"), f"-> {r_http.status_code} {r_http.headers.get('Location')}")

    r_https = c.get("/login", headers={"Host": "fajr-streak.onrender.com", "X-Forwarded-Proto": "https", "X-Forwarded-Host": "fajr-streak.onrender.com"})
    check("proxied HTTPS request returns 200", r_https.status_code == 200)

    r_health = c.get("/login", headers={"Host": "fajr-streak.onrender.com"})
    check("internal health check without X-Forwarded-Proto returns 200", r_health.status_code == 200)

    r_local = c.get("/login", headers={"Host": "localhost:5000", "X-Forwarded-Proto": "http"})
    check("localhost is never redirected to HTTPS", r_local.status_code == 200)

    with patch.object(appmod, "SUPABASE_URL", "https://example.supabase.co"), \
         patch.object(appmod, "SUPABASE_ANON_KEY", "anon-key"), \
         patch.object(appmod, "SUPABASE_SERVICE_ROLE_KEY", "srv-key"), \
         patch.object(appmod, "get_admin", return_value=fake_admin):
        fake_admin.reset_calls.clear()
        r_rst = c.post(
            "/api/auth/forgot-password",
            json={"email": "bilal@example.com"},
            headers={"Host": "fajr-streak.onrender.com", "X-Forwarded-Proto": "https", "X-Forwarded-Host": "fajr-streak.onrender.com"},
        )
        ext_reset = fake_admin.reset_calls[-1][1]["redirect_to"] if fake_admin.reset_calls else ""
        check("ProxyFix builds https external reset URL", r_rst.status_code == 200 and ext_reset == "https://fajr-streak.onrender.com/reset-password", f"-> {ext_reset}")
finally:
    appmod.app.config["SESSION_COOKIE_SECURE"] = orig_cookie_sec

# ---- 10. Vercel WSGI entrypoint & auth error compatibility ------------------
check(
    "Vercel WSGI entrypoint exports Flask app and auth exception classes",
    appmod.app.import_name == "app"
    and issubclass(appmod.AuthApiError, appmod.AuthError)
    and issubclass(appmod.AuthRetryableError, Exception)
    and callable(appmod.ClientOptions)
    and issubclass(appmod.SupabaseException, Exception),
)

# Verify supabase_auth import path is preferred when supabase_auth.errors exists
fake_sa_mod = SimpleNamespace(
    errors=SimpleNamespace(
        AuthApiError=appmod.AuthApiError,
        AuthError=appmod.AuthError,
        AuthRetryableError=appmod.AuthRetryableError,
    )
)
with patch.dict(sys.modules, {"supabase_auth": fake_sa_mod, "supabase_auth.errors": fake_sa_mod.errors}):
    import importlib
    app_vercel_env = {"VERCEL": "1", "FLASK_TESTING": "false"}
    with patch.dict(os.environ, app_vercel_env):
        reloaded = importlib.reload(appmod)
        check(
            "app module imports cleanly with supabase_auth and skips daemon scheduler on Vercel",
            reloaded.AuthApiError is fake_sa_mod.errors.AuthApiError
            and reloaded._scheduler_started is False,
        )
    appmod = importlib.reload(appmod)

# ---- 11. Transient retries, token-rotation dedupe, and schema fallback ------
with appmod.app.test_request_context("/api/dashboard"):
    from flask import session as _fsess
    _fsess["user"] = {"id": "u-net", "access_token": "tok-1", "refresh_token": "ref-1"}
    net_attempts = []
    def _flaky_fn(_client):
        net_attempts.append(1)
        if len(net_attempts) == 1:
            raise ConnectionResetError("transient reset")
        return SimpleNamespace(data=[{"ok": True}])
    with patch.object(appmod, "get_user_client", return_value=SimpleNamespace()):
        res_net = appmod.db_call(_flaky_fn)
    check("db_call retries once on transient network errors", len(net_attempts) == 2 and res_net.data == [{"ok": True}])

    # Concurrent refresh_access_token deduplication avoids consuming rotated refresh_token twice
    appmod._rotated_sessions.clear()
    refresh_calls = []
    rot_admin = SimpleNamespace(
        auth=SimpleNamespace(
            refresh_session=lambda rt: (
                refresh_calls.append(rt)
                or SimpleNamespace(session=SimpleNamespace(access_token="tok-new", refresh_token="ref-new"))
            )
        )
    )
    with patch.object(appmod, "get_admin", return_value=rot_admin):
        ok1 = appmod.refresh_access_token()
        _fsess["user"]["refresh_token"] = "ref-1"  # simulate concurrent request holding old token
        ok2 = appmod.refresh_access_token()
    check("refresh_access_token deduplicates concurrent rotations", ok1 and ok2 and len(refresh_calls) == 1 and _fsess["user"]["access_token"] == "tok-new")

    # Schema fallback if attendances table lacks thumb_path / photo_expired_at columns
    seen_cols = []
    def _schema_build(_client, cols):
        seen_cols.append(cols)
        if "thumb_path" in cols:
            raise RuntimeError("Could not find the 'thumb_path' column of 'attendances' in the schema cache")
        return SimpleNamespace(data=[{"id": "a1", "attendance_date": "2026-12-02"}])
    with patch.object(appmod, "get_user_client", return_value=SimpleNamespace()):
        rows_fb = appmod._query_attendances(appmod.ATTENDANCE_FULL_COLS, _schema_build)
    check(
        "_query_attendances falls back cleanly when thumb_path/photo_expired_at columns are missing",
        len(seen_cols) == 2 and "thumb_path" not in seen_cols[1] and rows_fb == [{"id": "a1", "attendance_date": "2026-12-02"}],
        f"-> seen={seen_cols}",
    )

# Expired JWT on /api/sadaqah returns 401 (triggers redirect) instead of 500 toast
with patch.object(appmod, "SUPABASE_URL", "https://example.supabase.co"), \
     patch.object(appmod, "SUPABASE_ANON_KEY", "anon-key"), \
     patch.object(appmod, "SUPABASE_SERVICE_ROLE_KEY", "srv-key"), \
     patch.object(appmod, "db_call", side_effect=RuntimeError("JWT expired (401)")):
    with appmod.app.test_client() as sc_exp_jwt:
        with sc_exp_jwt.session_transaction() as sess:
            sess["user"] = {"id": "u-me", "email": "t@example.com", "name": "Tariq", "friend_code": "TRQ123", "timezone": "UTC", "access_token": "x", "refresh_token": ""}
        sad_401 = sc_exp_jwt.get("/api/sadaqah")
        check("/api/sadaqah returns 401 on expired JWT", sad_401.status_code == 401, f"-> {sad_401.status_code} {sad_401.get_json()}")

# ---- 12. Snap upload MIME fallback, storage transient retry, bucket errors --
from werkzeug.datastructures import FileStorage
blob_no_name = FileStorage(stream=io.BytesIO(buf.getvalue()), filename="", content_type="image/jpeg")
ok_blob, blob_full, blob_thumb, blob_mime, blob_err = appmod.process_attendance_photo(blob_no_name)
check("process_attendance_photo accepts extensionless camera blob with image/jpeg MIME", ok_blob and blob_mime == "image/jpeg" and len(blob_full) > 0 and len(blob_thumb) > 0, f"-> err={blob_err}")

upload_attempts = []
def _flaky_upload(path, data, opts):
    upload_attempts.append(path)
    if len(upload_attempts) == 1:
        raise ConnectionResetError("transient storage disconnect")
    return {"path": path}

flaky_storage_admin = SimpleNamespace(
    storage=SimpleNamespace(from_=lambda b: SimpleNamespace(upload=_flaky_upload))
)
with patch.object(appmod, "get_admin", return_value=flaky_storage_admin):
    check("upload_bytes retries once on transient network error", appmod.upload_bytes("mosque-proofs", "u/test.jpg", b"abc", "image/jpeg", overwrite=False) and len(upload_attempts) == 2)

missing_bucket_admin = SimpleNamespace(
    storage=SimpleNamespace(from_=lambda b: SimpleNamespace(upload=lambda *a: (_ for _ in ()).throw(RuntimeError("Bucket not found"))))
)
with appmod.app.test_request_context("/api/attendance/submit"), \
     patch.object(appmod, "get_admin", return_value=missing_bucket_admin):
    ok_missing = appmod.upload_bytes("mosque-proofs", "u/test.jpg", b"abc", "image/jpeg", overwrite=False)
    resp_missing, code_missing = appmod._upload_failure_response("fallback", "mosque-proofs")
    check(
        "_upload_failure_response surfaces missing bucket clearly",
        not ok_missing and code_missing == 500 and "mosque-proofs" in (resp_missing.get_json() or {}).get("error", ""),
        f"-> {code_missing} {resp_missing.get_json()}",
    )

# ---- 13. Snap window (02:00 to 09:00) enforcement ---------------------------
check(
    "default Fajr window parses 02:00 start and 06:35 deadline",
    appmod._parse_hhmm(None, 2, 0) == ("02:00", 2, 0)
    and appmod._parse_hhmm(None, 6, 35) == ("06:35", 6, 35)
    and appmod.start_dt("UTC").hour == appmod.START_HOUR,
)

with patch.object(appmod, "SUPABASE_URL", "https://example.supabase.co"), \
     patch.object(appmod, "SUPABASE_ANON_KEY", "anon-key"), \
     patch.object(appmod, "SUPABASE_SERVICE_ROLE_KEY", "srv-key"), \
     patch.object(appmod, "start_dt", return_value=datetime(2026, 12, 3, 2, 0, tzinfo=timezone.utc)), \
     patch.object(appmod, "deadline_dt", return_value=datetime(2026, 12, 3, 6, 35, tzinfo=timezone.utc)), \
     patch.object(appmod, "datetime", wraps=datetime) as win_dt:
    with appmod.app.test_client() as sc_win:
        with sc_win.session_transaction() as sess:
            sess["user"] = {"id": "u-win", "email": "w@example.com", "name": "W", "friend_code": "WIN123", "timezone": "UTC", "access_token": "x", "refresh_token": "y"}

        win_dt.now.return_value = datetime(2026, 12, 3, 1, 30, tzinfo=timezone.utc)
        early_r = sc_win.post("/api/attendance/submit", data={"photo": (io.BytesIO(buf.getvalue()), "snap.jpg")}, content_type="multipart/form-data")
        check("snap submission rejected before 02:00 AM start time", early_r.status_code == 400 and "opens at" in (early_r.get_json() or {}).get("error", "").lower(), f"-> {early_r.status_code} {early_r.get_json()}")

        win_dt.now.return_value = datetime(2026, 12, 3, 6, 40, tzinfo=timezone.utc)
        late_r = sc_win.post("/api/attendance/submit", data={"photo": (io.BytesIO(buf.getvalue()), "snap.jpg")}, content_type="multipart/form-data")
        check("snap submission rejected at/after 06:35 AM deadline", late_r.status_code == 400 and "insha'allah" in (late_r.get_json() or {}).get("error", "").lower(), f"-> {late_r.status_code} {late_r.get_json()}")

# ---- 14. Signup email_redirect_to and /auth/confirm -------------------------
conf_page = c.get("/auth/confirm")
check("/auth/confirm page renders cleanly", conf_page.status_code == 200 and "/api/auth/confirm" in conf_page.get_data(as_text=True))

captured_signup = {}
conf_admin = FakeAdmin({"profiles": []})
def _capture_signup(creds):
    captured_signup.update(creds)
    user = SimpleNamespace(id="uid-conf", email=creds["email"], user_metadata=creds.get("options", {}).get("data", {}), identities=[{"id": "1"}])
    return SimpleNamespace(user=user, session=None)
conf_admin.auth.sign_up = _capture_signup
conf_admin.auth.verify_otp = lambda params: SimpleNamespace(
    user=SimpleNamespace(id="uid-conf", email="newuser@example.com", user_metadata={"name": "Amina"}),
    session=SimpleNamespace(access_token="conf-tok", refresh_token="conf-ref"),
)
with patch.object(appmod, "SUPABASE_URL", "https://example.supabase.co"), \
     patch.object(appmod, "SUPABASE_ANON_KEY", "anon-key"), \
     patch.object(appmod, "SUPABASE_SERVICE_ROLE_KEY", "srv-key"), \
     patch.object(appmod, "get_admin", return_value=conf_admin):
    with appmod.app.test_client() as sc_conf:
        su_r = sc_conf.post(
            "/api/auth/signup",
            json={"name": "Amina", "email": "newuser@example.com", "password": "password123"},
            headers={"Host": "fajr-streak.vercel.app", "X-Forwarded-Proto": "https", "X-Forwarded-Host": "fajr-streak.vercel.app"},
        )
        redirect_url = (captured_signup.get("options") or {}).get("email_redirect_to")
        check(
            "signup passes external HTTPS email_redirect_to to /auth/confirm",
            su_r.status_code == 201 and redirect_url == "https://fajr-streak.vercel.app/auth/confirm",
            f"-> {su_r.status_code} redirect={redirect_url}",
        )
        cf_r = sc_conf.post("/api/auth/confirm", json={"token_hash": "th-signup", "type": "signup"})
        check(
            "/api/auth/confirm verifies token_hash and logs user into /dashboard",
            cf_r.status_code == 200 and (cf_r.get_json() or {}).get("redirect") == "/dashboard",
            f"-> {cf_r.status_code} {cf_r.get_json()}",
        )

# ---- 15. Friend request send / duplicate / remove ---------------------------
fr_store = {
    "profiles": [
        {"id": "u-1", "name": "Tariq", "email": "t@example.com", "friend_code": "TRQ111", "timezone": "UTC"},
        {"id": "u-2", "name": "Bilal", "email": "b@example.com", "friend_code": "BIL222", "timezone": "UTC"},
        {"id": "u-3", "name": "Omar", "email": "o@example.com", "friend_code": "OMR333", "timezone": "UTC"},
    ],
    "friendships": [
        {"user_id": "u-1", "friend_id": "u-3"},
        {"user_id": "u-3", "friend_id": "u-1"},
    ],
    "friend_requests": [],
}
fr_admin = FakeAdmin(fr_store)
with patch.object(appmod, "SUPABASE_URL", "https://example.supabase.co"), \
     patch.object(appmod, "SUPABASE_ANON_KEY", "anon-key"), \
     patch.object(appmod, "SUPABASE_SERVICE_ROLE_KEY", "srv-key"), \
     patch.object(appmod, "get_admin", return_value=fr_admin), \
     patch.object(appmod, "get_user_client", return_value=fr_admin):
    with appmod.app.test_client() as sc_fr:
        with sc_fr.session_transaction() as sess:
            sess["user"] = {"id": "u-1", "email": "t@example.com", "name": "Tariq", "friend_code": "TRQ111", "timezone": "UTC", "access_token": "x", "refresh_token": "y"}

        send_ok = sc_fr.post("/api/friend/request", json={"friend_code": "BIL222"})
        check(
            "POST /api/friend/request sends request cleanly without .or_()",
            send_ok.status_code == 200 and len(fr_store["friend_requests"]) == 1,
            f"-> {send_ok.status_code} {send_ok.get_json()}",
        )
        send_dup = sc_fr.post("/api/friend/request", json={"friend_code": "BIL222"})
        check("duplicate friend request returns 400", send_dup.status_code == 400, f"-> {send_dup.status_code} {send_dup.get_json()}")

        rem_ok = sc_fr.post("/api/friend/remove", json={"friend_id": "u-3"})
        check(
            "POST /api/friend/remove deletes both directions without .or_()",
            rem_ok.status_code == 200 and len(fr_store["friendships"]) == 0,
            f"-> {rem_ok.status_code} remaining={fr_store['friendships']}",
        )

        # Accept friend request inserts both directions and removes request
        fr_store["friend_requests"].append({
            "id": "req-acc-1",
            "sender_id": "u-2",
            "receiver_id": "u-1",
            "sender_name": "Bilal",
            "receiver_name": "Tariq",
        })
        acc_ok = sc_fr.post("/api/friend/request/req-acc-1/accept")
        check(
            "POST /api/friend/request/<id>/accept inserts both friendship rows and deletes request",
            acc_ok.status_code == 200
            and not any(r.get("id") == "req-acc-1" for r in fr_store["friend_requests"])
            and any(f["user_id"] == "u-1" and f["friend_id"] == "u-2" for f in fr_store["friendships"])
            and any(f["user_id"] == "u-2" and f["friend_id"] == "u-1" for f in fr_store["friendships"]),
            f"-> {acc_ok.status_code} friendships={fr_store['friendships']} reqs={fr_store['friend_requests']}",
        )

# ---- 16. Service-role pinning, DB trigger dedup, timezone & schema checks ----
import base64
import json as _json

def _make_jwt(role):
    hdr = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').decode().rstrip("=")
    pld = base64.urlsafe_b64encode(_json.dumps({"role": role}).encode()).decode().rstrip("=")
    return f"{hdr}.{pld}.sig"

_srv_jwt = _make_jwt("service_role")
_usr_jwt = _make_jwt("authenticated")
_anon_jwt = _make_jwt("anon")

check("_jwt_role identifies service_role vs anon", appmod._jwt_role(_srv_jwt) == "service_role" and appmod._jwt_role(_anon_jwt) == "anon")

real_admin = appmod.create_client("https://example.supabase.co", _srv_jwt, appmod._client_options())
appmod._pin_service_role_client(real_admin, _srv_jwt)
# Simulate GoTrue saving a logged-in user's session in memory after login
real_admin.auth._in_memory_session = SimpleNamespace(access_token=_usr_jwt, refresh_token="r", expires_at=9999999999)
real_admin._postgrest = None
real_admin._storage = None
pg_auth = real_admin.postgrest.session.headers.get("Authorization")
st_auth = real_admin.storage._client.headers.get("Authorization")
check(
    "pinned service-role client ignores GoTrue user session on postgrest & storage",
    pg_auth == f"Bearer {_srv_jwt}" and st_auth == f"Bearer {_srv_jwt}",
    f"-> pg={pg_auth[:24]} st={st_auth[:24]}",
)

# Trigger already created profile -> no duplicate insert; timezone saved + login & dashboard succeed
trig_store = {"profiles": [], "attendances": [], "friendships": [], "friend_requests": [], "sadaqah_proofs": []}
trig_admin = FakeAdmin(trig_store)
trig_insert_attempts = 0
_orig_table = trig_admin.table

def _trig_sign_up(payload):
    opts = payload.get("options") or {}
    meta = opts.get("data") or {}
    # Simulate Postgres after-insert trigger creating the profile immediately
    trig_store["profiles"].append({
        "id": "uid-trig-1",
        "name": meta.get("name") or "Friend",
        "email": payload["email"],
        "friend_code": "TRG789",
        "timezone": meta.get("timezone") or "UTC",
        "avatar_url": None,
        "created_at": "2026-12-03T07:00:00+00:00",
    })
    return SimpleNamespace(
        user=SimpleNamespace(id="uid-trig-1", email=payload["email"], identities=[{"id": "1"}], user_metadata=meta),
        session=None,
    )

def _trig_sign_in(creds):
    p = next((x for x in trig_store["profiles"] if x["email"] == creds["email"]), None)
    return SimpleNamespace(
        user=SimpleNamespace(id=p["id"], email=p["email"], user_metadata={"name": p["name"], "timezone": p["timezone"]}),
        session=SimpleNamespace(access_token="tok-trig", refresh_token="ref-trig"),
    )

trig_admin.auth.sign_up = _trig_sign_up
trig_admin.auth.sign_in_with_password = _trig_sign_in

with patch.object(appmod, "SUPABASE_URL", "https://example.supabase.co"), \
     patch.object(appmod, "SUPABASE_ANON_KEY", _anon_jwt), \
     patch.object(appmod, "SUPABASE_SERVICE_ROLE_KEY", _srv_jwt), \
     patch.object(appmod, "get_admin", return_value=trig_admin), \
     patch.object(appmod, "get_user_client", return_value=trig_admin):
    with appmod.app.test_client() as sc_tr:
        tr_su = sc_tr.post("/api/auth/signup", json={
            "name": "Zainab",
            "email": "zainab@example.com",
            "password": "password123",
            "timezone": "Asia/Kolkata",
        })
        check(
            "signup with active DB trigger returns 201 and avoids duplicate profiles",
            tr_su.status_code == 201 and len(trig_store["profiles"]) == 1 and trig_store["profiles"][0]["timezone"] == "Asia/Kolkata" and len(trig_store["profiles"][0]["friend_code"]) == 6,
            f"-> {tr_su.status_code} profiles={trig_store['profiles']}",
        )
        tr_li = sc_tr.post("/api/auth/login", json={"email": "zainab@example.com", "password": "password123"})
        tr_dash = sc_tr.get("/api/dashboard")
        djson = tr_dash.get_json() or {}
        check(
            "login and profile retrieval after signup work cleanly",
            tr_li.status_code == 200 and tr_dash.status_code == 200 and djson.get("friend_code") == "TRG789" and djson.get("timezone") == "Asia/Kolkata" and djson.get("name") == "Zainab",
            f"-> login={tr_li.status_code} dash={tr_dash.status_code} name={djson.get('name')} code={djson.get('friend_code')} tz={djson.get('timezone')}",
        )

# Verify schema.sql defines SECURITY DEFINER trigger without insecure WITH CHECK (true)
with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "schema.sql"), encoding="utf-8") as sf:
    schema_sql = sf.read().lower()
check(
    "schema.sql includes handle_new_user trigger and keeps strict RLS",
    "create or replace function public.handle_new_user()" in schema_sql
    and "after insert on auth.users" in schema_sql
    and "security definer" in schema_sql
    and "with check (auth.uid() = id)" in schema_sql
    and "with check (true)" not in schema_sql,
)

# Even if snap_views DB table fails/missing, memory fallback strictly enforces 2-view limit
no_sv_store = {
    "attendances": [
        {"id": "att-mem-only", "user_id": "u-fr", "attendance_date": "2026-12-09", "photo_path": "u-fr/2026-12-09.jpg", "thumb_path": None, "photo_expired_at": None, "created_at": "2026-12-09T01:10:00+00:00"},
    ],
}
no_sv_admin = FakeAdmin(no_sv_store)
_orig_tbl_fn = no_sv_admin.table
def _fail_snap_views_table(name):
    if name == "snap_views":
        raise RuntimeError("Could not find the table 'public.snap_views' in the schema cache")
    return _orig_tbl_fn(name)
no_sv_admin.table = _fail_snap_views_table

with patch.object(appmod, "SUPABASE_URL", "https://example.supabase.co"), \
     patch.object(appmod, "SUPABASE_ANON_KEY", "anon-key"), \
     patch.object(appmod, "SUPABASE_SERVICE_ROLE_KEY", "srv-key"), \
     patch.object(appmod, "get_admin", return_value=no_sv_admin), \
     patch.object(appmod, "get_user_client", return_value=no_sv_admin), \
     patch.object(appmod, "signed_url", return_value="https://signed.local/mosque-proofs/u-fr/2026-12-09.jpg"):
    with appmod.app.test_client() as sc_sv:
        with sc_sv.session_transaction() as sess:
            sess["user"] = {"id": "u-me-mem", "email": "m@example.com", "name": "M", "friend_code": "MEM123", "timezone": "UTC", "access_token": "x", "refresh_token": "y"}
        v1 = sc_sv.get("/api/attendance/photo/att-mem-only").get_json() or {}
        v2 = sc_sv.get("/api/attendance/photo/att-mem-only").get_json() or {}
        v3 = sc_sv.get("/api/attendance/photo/att-mem-only").get_json() or {}
        check(
            "friend snap 2-view limit still blocks 3rd view even when snap_views table is unmigrated",
            v1.get("view_count") == 1 and v1.get("already_viewed") is False
            and v2.get("view_count") == 2 and v2.get("already_viewed") is False
            and v3.get("already_viewed") is True and v3.get("photo_url") is None,
            f"-> v1={v1.get('view_count')} v2={v2.get('view_count')} v3_blocked={v3.get('already_viewed')}",
        )

print()
if failures:
    print(f"{len(failures)} FAILURES:", failures)
    sys.exit(1)
print("ALL VALIDATION CHECKS PASSED")
