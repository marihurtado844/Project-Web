# Deploy to Render + Neon

Back to [README](../README.md) · Design: [design.md](design.md)

The app runs as a free **Render** web service with a free **Neon** PostgreSQL database. The service is configured by hand in the Render dashboard (no Blueprint). The Neon connection string lives only in Render: never put it in the repository, `.env.example`, chat or tickets.

## Current setup

| | Value |
|---|---|
| Neon project | `project-web`, Postgres 17, AWS Europe Central 1 (Frankfurt), branch `production`, database `neondb`, direct connection (no pooling) |
| Public URL | <https://project-web-ansc.onrender.com> · health check: <https://project-web-ansc.onrender.com/api/health> |
| Render service | `project-web`, Web Service, Python 3, Frankfurt, Free |
| Branch deployed | `main`, auto-deploy on every merge |
| Memory | 512 MB (Free). Render's **Metrics** tab is a paid feature, so the service's real use cannot be read. Locally the app uses about 75 MB idle (checked on 2027-01-02). |

## What the start command does

```sh
alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips "*"
```

1. `alembic upgrade head` brings the Neon schema up to date. If a migration fails, the new version does not start and Render keeps the previous one running.
2. `uvicorn` listens on the port Render gives in `$PORT`. `--proxy-headers` makes it trust Render's `X-Forwarded-*` headers, because Render terminates HTTPS in front of the app.
   - The search limit does not take the visitor's IP from `X-Forwarded-For`. Render only appends to that header, so a visitor could write its first entry. The app reads `CF-Connecting-IP`, which Cloudflare (in front of Render) sets itself (see decision 18).
     Checked on the public URL on 2026-12-27: 20 searches in a row returned 201 and the 21st returned 429 with `Retry-After`. The same search with a made-up `X-Forwarded-For` also returned 429.

## Set it up from scratch

### 1. Neon

1. Sign in at <https://console.neon.tech> with GitHub (no card needed).
2. **New project**: name `project-web`, Postgres **17**, region **AWS Europe Central 1 (Frankfurt)**. Neon creates a branch called `production` and a database called `neondb`.
3. On the project dashboard click **Connect**: branch `production`, database `neondb`, the default role, connection pooling **off** (the host must not contain `-pooler`). Copy the `postgresql://…?sslmode=require` string and keep it only in the clipboard.

### 2. Render

1. Sign in at <https://dashboard.render.com> with GitHub and give Render access to the `Project-Web` repository.
2. **+ New → Web Service**, pick the repository and fill in:

   | Field | Value |
   |---|---|
   | Name | `project-web` |
   | Language | `Python 3` |
   | Branch | `main` |
   | Region | `Frankfurt (EU Central)` |
   | Root Directory | *(empty)* |
   | Build Command | `bash scripts/render-build.sh` |
   | Start Command | `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips "*"` |
   | Instance Type | `Free` |
   | Health Check Path (Advanced) | `/api/health` |

3. **Environment Variables**:

   | Name | Value |
   |---|---|
   | `DATABASE_URL` | the Neon connection string |
   | `SESSION_SECRET` | **Generate**, or the output of `python3 -c "import secrets; print(secrets.token_urlsafe(32))"` |
   | `ENV` | `production` (the session cookie gets the `Secure` flag) |
   | `SEARCH_LIMIT_PER_HOUR` | Optional. Searches per visitor IP or signed-in user per hour. Default `20`. |
   | `SERPAPI_API_KEY` | The SerpApi key (<https://serpapi.com/manage-api-key>). Without it, flights come from the demo data. |
   | `SERPAPI_TIMEOUT_SECONDS` | Optional. Seconds to wait for SerpApi. Default `15`. |
   | `BLABLACAR_TIMETABLE` | Optional. `false` turns off the real coach timetable (the demo coaches come back). Default `true`. |
   | `TRANSITOUS_TRAINS` | Optional. `false` turns off the real train timetables from Transitous (the demo trains come back). Default `true`. |
   | `GROQ_API_KEY` | The Groq key (<https://console.groq.com/keys>). Without it, the trip assistant says it is not available. |
   | `GROQ_MODEL` | Optional. The Groq model. Default `openai/gpt-oss-20b`. |
   | `RECOMMENDATION_LIMIT_PER_HOUR` | Optional. New trip assistant answers each user may ask for per hour. Default `5`. |
   | `TRANSITOUS_CONTACT` | Optional. The contact Transitous sees in the User-Agent, an email address or a URL. Default: the repository URL. |
   | `PROVIDER_TIMEOUT_SECONDS` | Optional. Seconds each provider gets for one direction before its status is `timeout`. Default `20`. |
   | `PROVIDER_CACHE_TTL_MINUTES` | Optional. Minutes a provider's answer is reused for the same trip. Default `60`. |
   | `PRICE_ESTIMATES_ENABLED` | Optional. `true` shows the price estimates for coaches and trains; off by default, because no open source gives those fares (decision 27). |
   | `PRICE_ESTIMATE_RULES` | Optional. Replaces the rates, days-ahead tiers or seasons of the coach and train price estimates, as JSON. Anything left out keeps its default (decision 27). |
   | `PROVIDER_MONTHLY_BUDGETS` | Optional. Real calls allowed per month for each provider, as JSON. Default `{"Google Flights": 200}`. When a budget is spent, searches answer with demo data. |
   | `PYTHON_VERSION` | `3.13.5` |

   The app accepts Neon's `postgresql://` URL as is; `app/db.py` switches it to the psycopg 3 driver.

4. **Deploy Web Service**. The logs should show `Running upgrade -> 37448afc5c3b, create users table`, then `Uvicorn running on http://0.0.0.0:10000`, and the status turns **Live**.

### 3. Check

Use the URL shown under the service name in Render:

```sh
curl -i https://<service-url>/api/health
```

It returns HTTP 200 with `{"status":"ok"}` over HTTPS. Then open `/register` in the browser, create an account, and check that you land on the protected page. In Neon, **Tables → users** shows the new row.

Then run the smoke test of the search flow (validation test 8). It needs only Python 3:

```sh
python3 scripts/smoke_test.py https://project-web-ansc.onrender.com
```

It searches signed out, registers, searches again, marks a favourite, finds it in My searches, logs out and back in, and checks that a second account cannot see it. It prints each step and ends with `PASSED`, or `FAILED:` and the step that broke (exit code 1). It leaves two `smoke-…@example.com` accounts and two searches in the database, and uses two of this machine's 20 searches per hour.

## What the build command does

Render's Python runtime has no Node: on 2027-01-02 a start command with `node -v` printed `command not found` and the deploy failed. So `scripts/render-build.sh`:

1. Downloads Node 24.13.0 (linux-x64) from nodejs.org into `.node/` and checks its SHA-256 against the value pinned in the script. To change the version, update `NODE_VERSION` and `NODE_SHA256` from that version's `SHASUMS256.txt`.
2. Runs `npm ci` and `npm run build` in `frontend/`, which writes the React bundle to `static/build/` (not committed).
3. Runs `pip install -r requirements.txt`.

If the download or the checksum fails, the build stops and Render keeps the previous version running.

## Troubleshooting

| In the Render logs | Cause |
|---|---|
| `sha256sum: WARNING` or `FAILED` during the build | The Node download is corrupt or `NODE_SHA256` does not match `NODE_VERSION`. |
| `/static/build/route-map.js` returns 404 | The build command is still `pip install -r requirements.txt`; set it to `bash scripts/render-build.sh`. |
| `alembic: command not found` | The deployed branch does not have the database code yet (for example an old `main`). Check **Settings → Build & Deploy → Branch**. |
| `DATABASE_URL is required but not set` | Add it in **Environment**. |
| `connection refused` or an SSL error | Wrong URL, or `?sslmode=require` is missing. |

## Good to know

- **Memory limit**: the Free instance has 512 MB and no memory graph. Anything large, such as a timetable file of tens of MB, should be preprocessed and stored in the database, not loaded whole into memory: a compressed GTFS grows several times once unpacked and parsed into Python objects.
- **Free plan sleeps** after 15 minutes without traffic; the first request then takes about a minute. Before a demo, open `/api/health` to wake it. An uptime monitor can check `/api/health` with `GET` or `HEAD`.
- **Security headers** (`app/security.py`): every response sends `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options` and a `Content-Security-Policy` (only anti-framing on `/docs`); `Strict-Transport-Security` is sent only with `ENV=production`.
- **Changing `SESSION_SECRET`** logs everyone out (all session cookies become invalid).
- **Neon free plan** suspends the database when idle; the first query after that takes a moment longer. `pool_pre_ping` in `app/db.py` replaces connections the database has closed.
- **Running a migration by hand** against Neon from a laptop: `DATABASE_URL='<neon url>' alembic upgrade head`. Do not save the URL in files that could be shared.
