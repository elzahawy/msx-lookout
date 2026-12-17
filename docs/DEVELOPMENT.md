# Development guide

## Components

| Component | Path | Language | How it runs |
|---|---|---|---|
| Web client | `web/index.html` | HTML/JS | Static files; `deno task dev` serves them on :8000 |
| Desktop app | `src-tauri/` | Rust (Tauri 2) | `cargo tauri dev` (needs the Rust toolchain) |
| Edge Functions | `supabase/functions/` | TypeScript (Deno) | Deployed to Supabase by CI on push to `main` |
| Shared TS modules + scripts | repo root `*.ts` | TypeScript (Deno) | `deno task seed`, `deno task backfill` |
| Database schema | `supabase/migrations/` | SQL | Applied by CI (`supabase db push`) on push to `main` |
| MAX service | `services/analytics/` | Python (FastAPI + SQLite) | `uvicorn max_analytics.main:create_default_app --factory --port 8100`; see its README |

## Prerequisites

- Deno 2.x (`winget install DenoLand.Deno`)
- Python 3.12+ for the analytics service (verified with 3.15 on Windows; CI uses 3.13)
- Rust and the Tauri CLI, only to build the desktop app
- Supabase CLI, only to run migrations or functions locally

## Environment

| File | For | Template |
|---|---|---|
| `.env` (repo root) | Deno scripts | `.env.example` |
| `services/analytics/.env` | Analytics service | `services/analytics/.env.example` |
| Supabase function secrets | Edge Functions | Names listed in `.env.example` |

`.env` files are git-ignored. Never commit real values. The service-role key must never appear in `web/` or any client code.

## Everyday checks

```bash
deno task check      # type-check every TS entry point
deno task lint       # deno lint (rules configured in deno.json)
deno task test       # unit + invariant tests

cd services/analytics
.venv/Scripts/ruff check . && .venv/Scripts/ruff format --check . && .venv/Scripts/python -m pytest
```

CI (`.github/workflows/test.yml`) runs all of these on every push.

## Deploying (what happens on push to `main`)

`deploy-backend.yml` runs when files under `supabase/` or the shared TS modules change. It:

1. Runs check, lint and tests.
2. Applies migrations.
3. Deploys every Edge Function to the **production** Supabase project.
4. Smoke-tests the live API.

There is no staging project, so anything merged to `main` goes live.

Desktop releases are built by `release.yml` when a `v*.*.*` tag is pushed. Installed apps update from this repository's GitHub Releases. The repo's `release` environment needs `TAURI_SIGNING_PRIVATE_KEY`, matching the `pubkey` in `src-tauri/tauri.conf.json`.

## Formatting

New code is formatted: `deno fmt` for new TS files, `ruff format` for Python. The older TypeScript files don't follow `deno fmt` defaults (30 of 32 differ at any line width). They are intentionally left alone so that functional diffs stay reviewable. Reformatting them should be a standalone, behaviour-free commit.

## Database migrations (MAX service)

After changing a model in `services/analytics/max_analytics/models/`, generate a migration:

```powershell
cd services/analytics
.venv\Scripts\python -c "import tempfile; from alembic import command; from max_analytics.db import make_engine; from max_analytics.migrate import alembic_config, upgrade_to_head; e = make_engine('sqlite:///' + tempfile.mkdtemp() + '/g.db'); upgrade_to_head(e); command.revision(alembic_config(e), message='describe change', autogenerate=True, rev_id='000N')"
```

Review the generated file under `max_analytics/migrations/versions/`. `tests/test_migrations_and_cli.py` fails if the models and migrations disagree.

## Health checks

| Check | How |
|---|---|
| Public API + database | `POST https://<ref>.supabase.co/functions/v1/app/data` with `{"action":"health"}` → `{"status":"ok","db":"ok","latest_msx_date":...}` |
| Analytics service liveness | `GET /api/v1/health` |
| Analytics service readiness | `GET /api/v1/ready` (200 or 503) |

## Scheduled jobs (pg_cron)

The cron schedules that call `ingest`, `refresh` and `backup` are configured in the Supabase dashboard. They are **not yet** in a migration (audit finding O2). To capture them, run this in the Supabase SQL editor:

```sql
select jobname, schedule, command from cron.job order by jobname;
```

Then add the result to a migration. Remove the `x-ingest-key` value before committing and read it from Vault instead.
