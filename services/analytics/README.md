# MAX service

The local backend for **MAX — Market Analysis eXpert**. It runs on your PC with SQLite and needs no cloud account. Features are added phase by phase; see [the roadmap](../../docs/DEVELOPMENT_ROADMAP.md). Security design: [SECURITY.md](../../docs/SECURITY.md).

## First run (Windows)

```powershell
cd services/analytics
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
copy .env.example .env
.venv\Scripts\python -m max_analytics.cli create-admin you@example.com     # prompts for a password
.venv\Scripts\python -m uvicorn max_analytics.main:create_default_app --factory --port 8100
```

- The database (`data/max.db`) is created and migrated automatically.
- In development, emails (verification, password reset) are written to `data/outbox/*.json` instead of being sent. Open the newest file to get the link.
- MSX Lookout with the MAX tab: http://127.0.0.1:8100. After this first setup, double-click `Start MAX.cmd` in the repo root.
- API docs: http://127.0.0.1:8100/docs (disabled when `MAX_APP_ENV=production`).

## Operator commands

| Command | What it does |
|---|---|
| `python -m max_analytics.cli migrate` | Bring the database to the latest schema |
| `python -m max_analytics.cli create-admin EMAIL [--password-stdin]` | Create (or promote) a verified admin account |
| `python -m max_analytics.cli backup [--out PATH]` | Consistent online backup of the SQLite database, integrity-checked |

## API (v1)

| Area | Endpoints |
|---|---|
| Health | `GET /api/v1/health`, `GET /api/v1/ready` |
| Auth | `POST /auth/register`, `/auth/verify-email`, `/auth/resend-verification`, `/auth/login`, `/auth/login/mfa`, `/auth/logout`, `/auth/logout-all`, `/auth/password/forgot`, `/auth/password/reset`, `/auth/password/change`, `/auth/mfa/setup`, `/auth/mfa/enable`, `/auth/mfa/disable`; `GET/DELETE /auth/sessions` |
| Me | `GET /me`; `GET/PATCH /me/settings`; `GET/POST/DELETE /me/watchlist`; `GET/POST/DELETE /me/alerts`; `GET /me/notifications`, `POST /me/notifications/read`; `GET/POST/DELETE /me/tradingview-webhook` |
| Webhook | `POST /webhooks/tradingview/{secret}`. See [TRADINGVIEW.md](../../docs/TRADINGVIEW.md) |
| Market | `GET /market/sources`, `/instruments`, `/candles`, `/price`, `/analysis`, `/announcements`; admin: `POST /market/ingest`, `GET /market/ingestion-runs`. See [MARKET_DATA.md](../../docs/MARKET_DATA.md) |
| Assistant | `GET /assistant/status`, `POST /assistant/ask`, `GET/DELETE /assistant/conversations`, `GET/POST/DELETE /journal`. See [ASSISTANT.md](../../docs/ASSISTANT.md) |
| Admin | `GET /admin/users`, `PATCH /admin/users/{id}/role`, `GET /admin/audit` |

All routes are under `/api/v1`. Authenticate with `Authorization: Bearer <token>` from `/auth/login`.

## Conventions

- **Errors:** `{"error": {"code", "message", "request_id"}}` everywhere. Unexpected errors return a generic 500.
- **Logging:** JSON lines with `request_id`. Secret-looking fields are redacted, and query strings are never logged.
- **Money and prices:** `Decimal`, stored as exact text, and sent and received as strings.
- **Config:** `MAX_*` environment variables (see `.env.example`). Production refuses to start without `MAX_SECRET_KEY` and real SMTP.
- **Schema changes:** edit the models, then generate a migration (see `docs/DEVELOPMENT.md`). A test fails if they drift apart.

## Checks

```powershell
.venv\Scripts\ruff check .
.venv\Scripts\ruff format --check .
.venv\Scripts\python -m pytest
.venv\Scripts\pip-audit -r requirements.txt
```
