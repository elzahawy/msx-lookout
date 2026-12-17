# Architecture

This document describes the system **as it is today** (MSX Lookout, audited 2026-12-09) and the **target architecture for MAX**. Sections marked *Target* are not built yet.

---

## 1. Current architecture (MSX Lookout)

```
                 ┌────────────────────────────┐        ┌──────────────────────┐
                 │ msx.om                     │        │ stockanalysis.com    │
                 │  APIPage.aspx (JSON)       │        │  dividend HTML       │
                 │  rss.aspx (Daily/Circulars)│        └─────────┬────────────┘
                 └─────────────┬──────────────┘                  │
                               │ HTTPS (server-side only)        │
┌──────────────────────────────▼─────────────────────────────────▼───────────────┐
│ Supabase project                                                                │
│                                                                                 │
│  pg_cron ──x-ingest-key──►  Edge Functions (Deno, service-role key)             │
│                              ingest   prices, catch-up, circulars, dividends,   │
│                                       alerts, fail-streak ops email → digest    │
│                              refresh  companies (listings/delistings)           │
│                              digest   daily summary email                       │
│                              backup   weekly CSV → Storage "backups"            │
│                              app      PUBLIC JSON API (/data, /excel), no auth  │
│                                  │                                              │
│                                  ▼                                              │
│  Postgres: companies, stock_prices, corporate_actions, dividends, watchlist,    │
│            alerts, app_settings (singleton) — RLS on, no policies               │
│            SQL functions: search_companies, latest_price, price_trend,          │
│            trading_week, compare_periods, verify_buy, fallback_state,           │
│            watchlist_view, ticker_actions, all_stocks_view; views weekly/monthly│
│  Storage:  exports (Excel archive), backups (CSV)                               │
└──────────────────────────────────▲──────────────────────────────────────────────┘
                                   │ POST /functions/v1/app/data {action:...}
             ┌─────────────────────┴────────────────────┐
             │ web/index.html (static, GitHub Pages)    │──► Resend (email, from functions)
             │  offline write queue + response cache    │
             └─────────────────────▲────────────────────┘
                                   │ same files (frontendDist = ../web)
             ┌─────────────────────┴────────────────────┐
             │ Tauri 2 desktop shell (Windows)          │──► GitHub Releases (updater)
             └──────────────────────────────────────────┘
```

### 1.1 Request flow — reading a stock

1. The UI calls `POST /functions/v1/app/data {"action":"detail","ticker":"BKMB"}`.
2. `app.ts` validates the ticker, then calls SQL functions (`latest_price`, `price_trend`, `ticker_actions`) and tables over PostgREST using the service-role key.
3. If the stock's newest row is older than 7 days, `fillGapIfStale` asks MSX history for the last 7 weekdays and upserts anything found.
4. JSON goes back; the client caches it in `localStorage`.

### 1.2 Scheduled ingestion

1. pg_cron (configured in the Supabase dashboard, **not in the repo**) POSTs to `ingest` with `x-ingest-key`.
2. `isCadenceDue` checks `app_settings`, so the configured cadence wins over the cron frequency.
3. The newest "Daily Statistics" item in MSX's RSS feed is the trading calendar. If today isn't published yet, the run doesn't count as a failure.
4. Today's market watch is fetched, then validated (`priceRowIssue`) and upserted. Missing days in the last week are caught up.
5. Circulars, dividends (own cadence) and alerts run next. On success the digest is triggered.
6. Problems increment `price_ingest_fail_streak`; an ops email is sent, escalating after 3 failures in a row.

### 1.3 Data model

| Table | Key | Notes |
|---|---|---|
| `companies` | `ticker` | `aliases text[]` for fuzzy search (pg_trgm) |
| `stock_prices` | `(ticker, date, source, period_type)` | Append-only. `open` is null for history days |
| `corporate_actions` | `id`; unique on `details->>'link'` | `ticker` may be null if unmatched |
| `dividends` | `(ticker, ex_date)` | Cache; `source`, `fetched_at` |
| `watchlist` | `id` | Quantity/price nullable (watch-only rows) |
| `alerts` | `id` | Fire once → `active=false`, `fired_at` |
| `app_settings` | `id = 1` | Single-user preferences and job state |

### 1.4 Trust boundaries today

| Boundary | Control |
|---|---|
| Internet → `app` function | **None** (public by design); input validators only |
| pg_cron → job functions | Shared secret header `x-ingest-key` |
| Functions → Postgres | Service-role key (bypasses RLS) |
| Anon key → PostgREST | Denied by RLS (no policies) |
| Desktop app → updates | Minisign-signed artifacts verified by the Tauri updater |

---

## 2. Target architecture (MAX): local-first

Decision 2026-12-17: MAX runs entirely on the owner's PC with no Supabase dependency. The legacy stack in §1 is untouched.

```
 Market data providers (MSX, ECB FX, crypto public APIs, keyed vendors)    TradingView widgets + alert webhooks
                 │ server-side fetch                                              │ secret URL, replay-protected
                 ▼                                                                ▼
 ┌──────────────────────────────────────────────────────────────────────────────────────────────┐
 │ MAX service: Python, FastAPI, 127.0.0.1:8100                                                 │
 │  api/v1/      versioned routes, error envelope, request IDs, rate limits, security headers  │
 │  services/    auth · user data · market data · quant · signals · paper trading · autopilot  │
 │               · portfolio · backtest · news · AI (provider abstraction, grounding checks)   │
 │  scheduler    ingestion, alerts, autopilot cycles                                           │
 │  web/         MAX UI (static, served by the service; Phase 13)                               │
 └───────────────┬──────────────────────────────────────────────────────┬───────────────────────┘
                 │ SQLAlchemy (Alembic migrations)                       │ server-side keys only
                 ▼                                                       ▼
        SQLite: data/max.db (WAL)                               LLM provider (optional)
        data/secret.key · data/outbox · data/backups            SMTP (optional)
```

### 2.1 Cross-cutting rules

| Concern | Rule |
|---|---|
| Data provenance | Every market record carries `source`, market timestamp, `ingested_at` and `data_class` = `live` / `delayed` / `historical` / `simulated` |
| Identity | Bearer session on every user-facing call; every user-owned query filters on `user_id` |
| Secrets | Provider, LLM and SMTP keys live only in the service's environment; never in the UI |
| Money | Paper trading only. No broker or order-routing code path exists. Amounts use `Decimal`, stored as exact text |
| AI | Numbers come only from computed data; AI output is checked against its sources; it refuses when data is stale or missing |
| Audit | Append-only `audit_log` for auth events, settings changes, simulated executions and autopilot decisions |
