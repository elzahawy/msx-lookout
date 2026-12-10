# MAX analytics service

Python service for MAX's quantitative analysis, signals, paper trading and AI. These are built phase by phase; see [the roadmap](../../docs/DEVELOPMENT_ROADMAP.md). For now it is a foundation only: config, logging, error handling, a versioned API and health checks. It runs **locally only**; hosting hasn't been chosen yet.

## Run it

```powershell
cd services/analytics
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
copy .env.example .env        # optional: fill in Supabase URL + key for /ready
.venv\Scripts\python -m uvicorn max_analytics.main:app --reload --port 8100
```

On macOS or Linux, use `python3 -m venv .venv` and `.venv/bin/...`.

Open http://127.0.0.1:8100/docs for interactive API docs. They are disabled when `MAX_APP_ENV=production`.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/health` | Liveness. Always 200 while the process is up; touches no dependency |
| GET | `/api/v1/ready` | Readiness. 200 if the database answers, otherwise 503 with `checks.database.status` = `error` or `not_configured` |

## Conventions

- **Versioning:** every route lives under `/api/v1`.
- **Errors:** every failure has the same shape: `{"error": {"code", "message", "request_id"}}`. Unexpected exceptions return a generic 500. Details are logged server-side only.
- **Logging:** one JSON object per line on stdout, with `request_id`. Fields whose names look sensitive (`key`, `token`, `password`, `authorization`, ...) are redacted. Query strings are not logged.
- **Request IDs:** a safe incoming `X-Request-ID` (up to 64 characters of `[A-Za-z0-9._-]`) is reused; otherwise one is generated. It is always returned in the response header.
- **Config:** environment variables prefixed with `MAX_` (see `.env.example`). Secrets are `SecretStr` and never printed.
- **CORS:** off unless `MAX_CORS_ORIGINS` lists origins.
- **Database:** all access goes through `max_analytics/db.py`, using Supabase's REST API.

## Checks

```powershell
.venv\Scripts\ruff check .
.venv\Scripts\ruff format --check .
.venv\Scripts\python -m pytest
```

CI runs the same three on every push (`.github/workflows/test.yml`, job `analytics`).
