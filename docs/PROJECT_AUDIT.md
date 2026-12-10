# MSX Lookout — Project Audit (Phase 0)

Audit date: 2026-12-09
Audited commit: `86e8536` (main, in sync with `origin/main`)
Scope: the whole repository, plus read-only checks against the deployed backend.

This is the baseline for turning MSX Lookout into **MAX — Market Analysis eXpert**. It records what exists today, what was verified, and what has to change before new financial features are built on top.

---

## 1. Verification performed

| Check | Command / method | Result |
|---|---|---|
| Type-check all entry points | `deno task check` (Deno 2.9.9) | **Pass** (12 entry points, 0 errors) |
| Unit + invariant tests | `deno task test` | **Pass** — 44 passed, 0 failed |
| Lint | `deno lint` | **16 findings** (style only, see §5) |
| Formatting | `deno fmt --check` | **44 of 56 files not formatted** to Deno defaults |
| Web client serves | `deno run jsr:@std/http/file-server web` → `GET /` | **HTTP 200**, 199 KB page |
| Live backend reachable | `POST …/functions/v1/app/data {"action":"companies"}` | **107 companies** returned |
| Live data freshness | `POST …/app/data {"action":"home"}` | `last_msx_date = 2026-12-09`, no fallback sources in use |
| Secrets in Git | `git ls-files` + `git grep` for JWTs, API keys, private keys | **None found** |
| Desktop build | `cargo tauri build` | **Not run** — Rust toolchain not installed on the audit machine |
| Migrations applied | `supabase db push --dry-run` | **Not run** — Supabase CLI and DB password not available locally (CI does this on push) |

---

## 2. Repository inventory

```
msx-lookout/
├── web/index.html              Single-file frontend (~3,300 lines, vanilla JS, no build step)
├── src-tauri/                  Tauri 2 desktop wrapper (Windows; MSI + NSIS; auto-updater)
├── supabase/
│   ├── config.toml             Project ref + 5 Edge Function entrypoints
│   ├── migrations/             10 SQL migrations — the source of truth for the schema
│   └── functions/              Edge Functions: app, ingest, refresh, digest, backup
├── *.ts (root)                 Shared modules (msx-client, cadence, email, excel, stockanalysis)
│                               + one-off scripts (seed, backfill) + tests
├── schema.sql, logic.sql       Read-only snapshots (superseded by migrations)
├── .github/workflows/          test, deploy-backend, release, codeql
└── docs/                       Diagrams and screenshots
```

### Stack

| Layer | Technology |
|---|---|
| Frontend | Vanilla HTML/CSS/JS in one file; KLineCharts 10.0.0 and Plotly 2.35.2 from CDNs |
| Desktop | Tauri 2.11 (Rust), plugins: updater, process, log |
| Backend | Supabase: Postgres + PostgREST + Edge Functions (Deno) + Storage + pg_cron |
| Shared code | TypeScript on Deno 2; deps: `npm:exceljs@4.4.0`, `jsr:@std/encoding`, `jsr:@std/assert` (tests) |
| Email | Resend HTTP API |
| CI/CD | GitHub Actions (SHA-pinned actions), Supabase CLI 2.117.0, tauri-action |

### Environment variables / secrets

| Name | Used by | Where it lives |
|---|---|---|
| `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` | All Edge Functions, seed/backfill/excel scripts | Supabase function secrets; local `.env` (git-ignored) |
| `INGEST_SECRET` | ingest, refresh, digest, backup (header `x-ingest-key`); app's `runNow` | Supabase function secrets + pg_cron job definitions |
| `RESEND_API_KEY`, `RESEND_FROM` | email.ts | Supabase function secrets |
| `SUPABASE_ACCESS_TOKEN`, `SUPABASE_DB_PASSWORD` | deploy-backend workflow | GitHub environment `deploy` |
| `TAURI_SIGNING_PRIVATE_KEY(_PASSWORD)` | release workflow | GitHub environment `release` |

There is **no `.env.example`** in the repo (it is listed in `.gitignore`), so the required variables are not documented anywhere a new developer would look.

---

## 3. What currently works (verified or evidenced)

| Feature | Evidence |
|---|---|
| Daily MSX end-of-day ingestion with holiday detection (RSS ground truth), 7-day catch-up, row sanity rules, fail-streak ops email | `ingest.ts`, `rules.ts` + 9 tests; live data dated today |
| Company list refresh (new listings / delistings, aliases) | `refresh.ts`; 107 live companies |
| Corporate actions from MSX circulars RSS, deduped by PDF link | `ingest.ts` + unique index |
| Dividend cache from stockanalysis.com (best-effort, honest staleness) | `stockanalysis.ts` + 6 tests |
| Watchlist, positions, buy-price verification against history | `app.ts` actions `save/watch/verify`, `verify_buy()` |
| End-of-day price alerts (fire once, then deactivate) | `checkAlerts()` + tests |
| Daily digest email, configurable cadence | `digest.ts`, `cadence.ts` + 8 tests |
| Fuzzy search, browse, period compare, weekly/monthly views | SQL functions in migrations |
| Excel export with archive in Storage | `excel.ts`, `exports` bucket |
| Weekly CSV backup of `stock_prices` (keeps 8) | `backup.ts` |
| Offline-first web client (localStorage write queue + response cache) | `index.html` §offline-first write queue |
| Windows desktop app with signed auto-updates | `tauri.conf.json`, `release.yml` |
| CI: type-check + tests on every push; migrations + functions deployed on main; post-deploy smoke test | workflows |

---

## 4. Findings

Severity: **Critical** = must fix before any multi-user / financial feature; **High** = fix early; **Medium** = schedule; **Low** = hygiene.

### 4.1 Security

| # | Severity | Finding | Location |
|---|---|---|---|
| S1 | **Critical (for MAX)** | **The public API has no authentication.** Any caller who knows the URL can add/remove watchlist rows, create alerts, change all settings (including the recipient email), and trigger ingest/refresh runs. This is a deliberate design for a single-user tool (enforced by `app_invariants_test.ts` "no operator key on /data"), but it is incompatible with user accounts, portfolios or paper trading. | `supabase/functions/app/app.ts` |
| S2 | High | **The saved email address is publicly readable**: `get_settings` returns the whole `app_settings` row, including `digest_email`. | `app.ts` `case "get_settings"` |
| S3 | High | **Unauthenticated callers can trigger server work**: `run_ingest_now` / `run_refresh_now` call the protected functions with the server's own `INGEST_SECRET`, bypassing cadence (`force: true`). Repeated calls hit MSX and Resend (rate-limit / cost / abuse risk). No rate limiting exists anywhere. | `app.ts` `runNow()` |
| S4 | Medium | **Stored-XSS exposure in the web client**: server data (company names, tickers, file names, error messages) is concatenated into `innerHTML` without HTML escaping (52 `innerHTML` sites, no escape helper). Data originates from MSX/third-party scrapes, so a poisoned upstream value would execute in the browser build. The Tauri build has a CSP without `unsafe-inline`, which mitigates this there; the GitHub Pages build has no CSP. | `web/index.html` e.g. L1292–1296, L1801–1806, L1877 |
| S5 | Medium | **HTML injection in emails**: ops-alert, price-alert and digest HTML interpolate upstream strings (problem messages, tickers) without escaping. | `ingest.ts` `opsAlert()`, `checkAlerts()` |
| S6 | Medium | `CORS: *` on the public API. Acceptable while there is no auth; must be restricted once sessions/cookies or tokens exist. | `app.ts` |
| S7 | Low | Shared-secret comparison uses `!==` (not constant-time). Low practical risk for a long random secret over the network, but trivial to harden. | ingest/refresh/digest/backup |
| S8 | Low | `withGlobalTauri: true` exposes the Tauri API (updater, process) to all page JS — raises the impact of S4 in the desktop app. | `src-tauri/tauri.conf.json` |
| S9 | Info | RLS is enabled on every table with **no policies**, so anon/authenticated PostgREST access is fully denied; all access goes through the service-role key inside Edge Functions. This is safe today but means **there is no per-user data model** yet. | migrations |

Positive security notes: GitHub Actions are SHA-pinned with least-privilege `permissions:`; deploy and release use protected environments; SQL functions pin `search_path`; app inputs that reach REST URLs go through validators (and a test enforces it); no secrets are tracked in Git; CodeQL runs weekly.

### 4.2 Data sourcing and licensing

| # | Severity | Finding |
|---|---|---|
| D1 | **High** | **MSX prices come from msx.om's undocumented internal JSON endpoint** (`APIPage.aspx/GetPageData`, `GetPageDataHistory`), not a published or licensed API. The MAX directive forbids scraping private APIs. Before MAX is distributed more widely, MSX data access must be confirmed as permitted (MSX terms / a data-vendor agreement) or replaced. The RSS feeds (`rss.aspx`) are public and lower-risk. |
| D2 | Medium | Dividend data is scraped from stockanalysis.com HTML. Already treated as best-effort and non-load-bearing, but its terms of use need review under the same rule. |
| D3 | Info | Every price row already carries `source` and `date`; there is no `ingested_at` timestamp and no live/delayed/historical/simulated classification. MAX requires both. |
| D4 | Info | All data is **end-of-day daily** only. There is no intraday data, no bid/ask and no non-MSX market. |

### 4.3 Correctness / reliability

| # | Severity | Finding | Location |
|---|---|---|---|
| C1 | Medium | `missingDays()` reads up to 1,000 `stock_prices` rows with no `order`, then decides which dates are missing. With ~100+ tickers × 5 trading days the result is near the cap; once it is exceeded some dates can be wrongly reported missing (extra MSX calls) or present. Should query `distinct date` instead. | `ingest.ts` |
| C2 | Medium | Circular dedupe loads only the newest 1,000 links. Older duplicates fall through to the unique index, which then fails the **whole batch insert**. Should use `on_conflict` / `ignore-duplicates`. | `ingest.ts` `ingestCirculars()` |
| C3 | Low | Several Supabase calls in ingest don't check `res.ok` before `res.json()` (`haveDate`, `daysSinceLatestMsx`, `getAppSettings`, `activeCompanyCount`), so a REST error surfaces as a confusing parse error. | `ingest.ts` |
| C4 | Low | `ticker → company` matching for circulars is substring-based on normalised names; a short company name can match the wrong circular. | `ingest.ts` |

### 4.4 Operations / configuration

| # | Severity | Finding |
|---|---|---|
| O1 | **High** | **The desktop auto-updater points at a different repository**: `https://github.com/icylito/msx-lookout/releases/...`, while this repo's remote is `elzahawy/msx-lookout`. Releases built from this repo will not be offered to installed apps (and installed apps follow the other repo's releases). The bundle identifier is `com.icylito.msxlookout`. This needs an owner decision. |
| O2 | High | **pg_cron schedules are not in the repo** (configured in the Supabase dashboard only). The system cannot be rebuilt from source; the schedule is undocumented. |
| O3 | Medium | The `backups` Storage bucket is created at runtime by `backup.ts`, while `exports` is created by migration — inconsistent. |
| O4 | Medium | No `.env.example`, no documented local Supabase workflow (`supabase start`), no integration tests against a database. |
| O5 | Low | `schema.sql` / `logic.sql` are manual snapshots that can drift from migrations (`logic_functions.sql` says "keep both in sync"). |
| O6 | Low | Shared modules are copied into each function directory via 4-line re-export stubs — works, but is easy to forget when adding a function. |

### 4.5 Code quality / technical debt

- **Frontend is one 3,300-line HTML file** with global functions and string-built HTML. It works and has regression tests, but it will not scale to the 15 pages MAX needs without modularisation.
- Lint: 11× `no-import-prefix` (inline `npm:`/`jsr:` specifiers instead of an import map), 4× `no-explicit-any` in `msx-client.ts`, 2× `prefer-const`, 1× unversioned `jsr:@std/encoding` import in `digest.ts` (a supply-chain hygiene issue).
- Formatting: repo does not follow `deno fmt` defaults (44 files). Adopting a formatter config is a one-time, diff-heavy change and should be its own commit.
- Tests are unit/invariant only. There are **no integration tests** (DB + functions), **no end-to-end tests**, and no coverage reporting.
- README still tells users to enter an "operator key" in Settings, which the code no longer supports.

---

## 5. What to retain

1. The Supabase-centred architecture (Postgres + migrations-as-source-of-truth + CI deploy). It fits MAX's needs for auth, RLS and storage.
2. The append-only `stock_prices` fact table and the `(ticker, date, source, period_type)` key — a good base for multi-source, multi-timeframe data.
3. The ingest design principles: ground-truth calendar, honest staleness, fail-streak alerting, "never fabricate progress".
4. Pure decision modules with unit tests (`rules.ts`, `cadence.ts`) — the pattern to follow for quant and risk code.
5. The Tauri wrapper and signed-update pipeline (once O1 is resolved).
6. Offline-first behaviour of the client.
7. CI hardening (pinned actions, environments, smoke test).

## 6. What must be added for MAX (summary)

User accounts and per-user RLS; an authenticated API; a provider abstraction for multiple markets and timeframes, using licensed data; data-quality metadata (live/delayed/historical/simulated, ingestion time); a Python quantitative engine; an AI layer with citations; signals; paper trading with risk controls; backtesting; news/calendar; and a modular UI. The sequence is in [DEVELOPMENT_ROADMAP.md](DEVELOPMENT_ROADMAP.md).

## 7. Decisions needed from the project owner

| # | Decision | Blocks |
|---|---|---|
| Q1 | Which GitHub repo/identity owns releases (`elzahawy` vs `icylito`)? Should the updater endpoint and bundle identifier change? | Any desktop release |
| Q2 | Is the current MSX data access permitted for this project's intended use? If not, which licensed MSX source will be used? | Phase 3 sign-off |
| Q3 | Which licensed data providers will be used for forex, international equities, indices, metals, commodities and crypto, and who pays? | Phase 3 live integration |
| Q4 | Which LLM provider, and where does its API key live? | Phase 6 live integration |
| Q5 | TradingView: free embeddable widgets only, or apply for the Advanced Charts / Trading Platform licence? | Phase 4 scope |
| Q6 | Where will the Python service be hosted (Fly.io, Render, Cloud Run, a VPS)? | Phase 1 deployment |
| Q7 | Moving from a single anonymous user to accounts changes how today's app behaves. How should today's shared watchlist/settings be migrated (assigned to the first admin account)? | Phase 2 |
