# 🕌 Fajr Streak — Simple Fajr Namaz Tracker

A simple, beautiful, mobile-friendly website that helps friends motivate each
other to pray **Fajr Namaz every day** and keep a daily streak.

- **Frontend:** HTML + CSS + vanilla JavaScript (PWA — installable on phones)
- **Backend:** Python Flask
- **Database:** Supabase PostgreSQL (with Row Level Security)
- **Image storage:** Supabase Storage
- **Hosting:** Render

---

## ✨ Features

| Feature | Details |
|---|---|
| Signup / Login | Name, email, password. Secure hashing handled by Supabase Auth. |
| Friend Code | Every user gets a unique 6-character code. |
| Friends | Send / accept / reject friend requests. Accepted friends are visible in the Friends section. |
| Fajr Attendance | Upload a mosque photo as proof, once per day, before the daily deadline. |
| Streak System | Each completed day adds +1; a missed day resets the streak to 0. Longest streak is tracked. |
| Friends Dashboard | Friends' names, avatars, current streak, today's status + leaderboard sorted by streak. |
| PWA | Install on Android / iPhone / desktop for an app-like experience. |

No donations, no payments, no penalties, no chat. Just Fajr, streaks and friends.

---

## 📁 Project structure

```
fajar/
├── app.py                 # Flask backend (all routes + APIs)
├── streaks.py             # Streak calculation engine
├── schema.sql             # Supabase database schema + RLS (run once)
├── generate_icons.py      # PWA icon generator (Pillow)
├── requirements.txt
├── render.yaml            # Render deployment blueprint
├── .env.example           # Environment variable template
├── static/
│   ├── css/style.css      # Islamic-themed responsive design
│   ├── js/                # app, auth, dashboard, friends, add_friend, attendance, profile
│   ├── icons/             # Generated PWA icons
│   ├── manifest.json      # PWA manifest
│   └── sw.js              # Service worker (offline caching)
└── templates/             # base, login, dashboard, friends, add_friend, attendance, profile, error
```

---

## 🚀 Setup — step by step

### Step 1 · Create a Supabase project

1. Go to <https://supabase.com> → **New project** → pick a name (e.g. `fajr-streak`) and region close to your users.
2. Wait ~1 minute for the project to provision.
3. **Disable email confirmation** (recommended for this simple app):
   - Dashboard → **Authentication → Sign In / Up → Email** → turn OFF **Confirm email** → Save.
   - *(You can leave it ON; the app will then tell users to confirm by email before their first login.)*

### Step 2 · Run the database schema

1. In Supabase Dashboard open **SQL Editor → New query**.
2. Paste the whole content of **`schema.sql`** and press **Run**.
3. You should see a green *Success* message.

This creates the `profiles`, `friendships`, `friend_requests` and `attendances`
tables, the `get_profile_by_friend_code` RPC function, all **Row Level Security
policies** and the two storage buckets (`avatars` = public, `mosque-proofs` = private).

### Step 3 · Get your API keys

Supabase Dashboard → **Project Settings → API**:
- **Project URL** → `SUPABASE_URL`
- **`anon` public** → `SUPABASE_ANON_KEY` (paired with the user's JWT so RLS is enforced)
- **`service_role` secret** → `SUPABASE_SERVICE_ROLE_KEY`
  ⚠️ This key bypasses RLS. It lives **only** in the Flask backend / server env.
  Never put it in the browser.

### Step 4 · Configure the app locally

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Create your .env file (copy the template)
copy .env.example .env      # Windows
# cp .env.example .env      # macOS / Linux

# 3. Open .env and fill in:
#    SECRET_KEY, SUPABASE_URL, SUPABASE_ANON_KEY, SUPABASE_SERVICE_ROLE_KEY

# 4. Generate a secret key if needed
python -c "import secrets; print(secrets.token_hex(32))"
```

### Step 5 · Run locally

```bash
python app.py
```

Open <http://localhost:5000>. During local development set `SESSION_COOKIE_SECURE=false` in `.env`.

> **Windows PowerShell tip:** run `$env:PORT=5000; python app.py`.

### Step 6 · Generate PWA icons (already included)

The icons in `static/icons/` are pre-generated. To regenerate them:

```bash
python generate_icons.py
```

---

## ☁️ Deploy to Render

### Option A — Blueprint (recommended)

1. Push this folder to a GitHub repository.
2. In Render: **New → Blueprint** → connect the repo.
3. Render reads `render.yaml` and asks you to fill three environment values:
   - `SUPABASE_URL`
   - `SUPABASE_ANON_KEY`
   - `SUPABASE_SERVICE_ROLE_KEY`
4. Click **Apply** and wait for the deploy. Done!

### Option B — Manual web service

1. Render Dashboard → **New → Web Service** → connect the repo.
2. Settings:
   - **Runtime:** Python
   - **Build command:** `pip install -r requirements.txt`
   - **Start command:** `gunicorn app:app`
   - **Instance type:** Free (fine for small groups)
3. **Environment variables:**
   | Key | Value |
   |---|---|
   | `SECRET_KEY` | generate and paste a long random string |
   | `SUPABASE_URL` | your Supabase project URL |
   | `SUPABASE_ANON_KEY` | your anon public key |
   | `SUPABASE_SERVICE_ROLE_KEY` | your service_role key |
   | `FAJR_DEADLINE` | `10:00` (or any time, 24h format) |
   | `SESSION_COOKIE_SECURE` | `true` |
4. **Create Web Service.** Your site is live at `https://<your-app>.onrender.com`.

---

## ⏰ How the streak & deadline work

- A **Fajr day** = the calendar date in the **user's local timezone**
  (browser timezone is synced automatically).
- Users must **submit their mosque photo before the deadline**
  (default `10:00` local time, configurable via `FAJR_DEADLINE`, e.g. `09:30`).
- Submitting on time for a day: streak +1. Missing the deadline: streak resets to 0.
- **Longest streak** is kept forever. Only one submission is allowed per day
  (enforced by a DB `unique(user_id, attendance_date)` constraint).

---

## 🔒 Security notes

- Passwords are hashed by **Supabase Auth** (GoTrue) — never stored by the app.
- All data queries run through the user's **JWT**, so **Row Level Security**
  is actually enforced (you can only read your own profile/attendance and the
  data of accepted friends).
- Friend-code lookup uses a `SECURITY DEFINER` RPC that returns only `id + name`.
- Mosque proof photos live in a **private** bucket and are served only as
  short-lived **signed URLs**.
- Uploaded photos are **validated** (type, size, decodable image) and **re-encoded**
  to JPEG, which **strips EXIF / GPS metadata** before storage.
- Sessions use signed, HttpOnly, SameSite=Lax cookies; `SECRET_KEY` must be strong.
- The `service_role` key stays server-side only.

---

## 📱 Installing the PWA on a phone

Open the deployed site in the browser:

- **Android / Chrome:** menu ⋮ → *Add to Home screen* → *Install*.
- **iPhone / Safari:** Share → *Add to Home Screen*.

The app then opens full-screen, offline-capable, like a native app.

---

## 🧪 Testing checklist

1. Sign up a new user → you get a Friend Code.
2. Sign up a second user → add the first user by code.
3. First user accepts the request → both appear in each other's Friends list.
4. Submit a mosque photo before the deadline → status shows **Completed**, streak = 1.
5. Try submitting again the same day → rejected ("already submitted").
6. Try uploading a `.txt` file or a >5 MB image → rejected with a clear message.
7. The dashboard leaderboard shows friends sorted by current streak.

---

## ⚙️ Configuration reference

| Environment variable | Default | Purpose |
|---|---|---|
| `SUPABASE_URL` | — | Supabase project URL |
| `SUPABASE_ANON_KEY` | — | Supabase anon/public key (for RLS-scoped queries) |
| `SUPABASE_SERVICE_ROLE_KEY` | — | Server-side service role key |
| `SECRET_KEY` | dev value | Flask session signing key |
| `FAJR_DEADLINE` | `10:00` | Daily submission deadline (24h) |
| `SESSION_COOKIE_SECURE` | `true` | Send cookies over HTTPS only |
| `PORT` | `5000` | Local dev port |
