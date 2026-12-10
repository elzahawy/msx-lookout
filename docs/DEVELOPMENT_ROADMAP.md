# MAX Development Roadmap

Phases run strictly in order. A phase is complete only when its acceptance criteria pass, tests are green, documentation is updated, and the work is committed and pushed (commit prefix `phase-NN:`). Findings referenced as S1, D1, O1 and so on come from [PROJECT_AUDIT.md](PROJECT_AUDIT.md).

**External prerequisites** are items only the project owner can provide. Where one is missing, the phase delivers the integration interface plus tests against controlled mock responses. The live integration is reported as **not verified**, never as working.

---

## Phase 0 — Repository audit *(this phase)*
Deliverables: `PROJECT_AUDIT.md`, `ARCHITECTURE.md`, this roadmap. No code changes.

## Phase 1 — Application foundation
**Done:**
- Updater now points at `elzahawy/msx-lookout` (O1, test added).
- Lint is clean and enforced in CI. Inline `npm:`/`jsr:` specifiers are kept on purpose (see `deno.json`), and the `jsr:@std/encoding` import is now pinned.
- Ingest fixes C1 (per-day probe instead of a capped scan), C2 (a duplicate circular no longer sinks the batch) and C3 (REST errors checked), with tests.
- `.env.example` files; `health` action on the public API; Python FastAPI service in `services/analytics/` with environment-based config, JSON logging with request IDs and redaction, a single error format, `/api/v1/health` and `/api/v1/ready` (DB probe), 25 pytest tests, ruff, and a CI job.
- `docs/DEVELOPMENT.md`.

**Deferred:**
- **O2, pg_cron schedules into a migration.** The real schedules live only in the dashboard. Writing guessed ones would overwrite production on deploy. Needs the `cron.job` export (see DEVELOPMENT.md).
- **O3, backups bucket by migration.** Moved to Phase 2's storage-policy work.
- **Reformatting the older TypeScript files.** Planned as a standalone, behaviour-free commit.
- **Live DB check for `/ready`.** Proven against mocks and against the real Supabase endpoint (a bad key gets a clean 401 error). A successful live check needs the owner's service key in a local `.env`.

## Phase 2 — Authentication and security
- Supabase Auth: sign-up, email verification, login/logout, password reset, TOTP MFA.
- `profiles` and `user_roles` (user/admin). Add `user_id` to watchlist, alerts and settings (singleton → per-user), plus RLS policies. Migrate existing rows to the first admin (Q7).
- The `app` function requires a JWT for every user-scoped action. Remove the public `get_settings` email leak (S2). Restrict `run_*_now` to admins (S3). Add rate limiting, restricted CORS (S6), and constant-time secret comparison (S7).
- Frontend: an escaping helper for all `innerHTML` sinks (S4) and a CSP for the web build. Escape the email templates (S5). Review `withGlobalTauri` (S8).
- `audit_log` table; logs scrubbed of PII and tokens.
- **Tests:** RLS tests showing user A cannot read or write user B's rows; auth flow integration tests; secret scanning in CI (gitleaks).
- Docs: `SECURITY.md`, `THREAT_MODEL.md`, backup and recovery.
- This **replaces** the deliberate "no key on /data" invariant test with authenticated equivalents. That is a documented behaviour change.

## Phase 3 — Market data infrastructure
- A provider interface (`fetchInstruments`, `fetchCandles(symbol, timeframe, range)`, `fetchQuote`, `sessions`), with the existing MSX client as the first adapter.
- Schema: `instruments` (asset class, exchange, tick size, contract spec), `candles` (timeframes 1m to 1M, `data_class`, `source`, `ingested_at`), and a migration from `stock_prices`, kept for compatibility through a view.
- Validation, timestamp normalisation to UTC, duplicate handling, gap detection, session calendars, stale-data warnings.
- **Prerequisites:** Q2 (MSX licensing, D1) and Q3 (providers and keys). Without them: adapters plus mock-response tests, labelled unverified.

## Phase 4 — TradingView integration
- Embed TradingView's free widgets, or the licensed Advanced Charts library if Q5 approves it. Document what each option does **not** provide, such as raw data.
- A webhook receiver Edge Function with a shared secret (TradingView has no request signing, so the secret goes in the payload or URL), an idempotency key, a replay window, a stored alert history, and user notification.
- **Prerequisite:** Q5.

## Phase 5 — Quantitative analysis engine (Python)
- SMA, EMA, RSI (Wilder), MACD, Bollinger Bands, ATR, Fibonacci levels, support/resistance, volatility, candlestick patterns, trend, volume.
- Tests against independently computed reference values (published worked examples or a reference library) and edge cases: NaN, short series, zero ranges, gaps.
- A structured per-instrument analysis object (schema in `docs/`).

## Phase 6 — MAX AI engine
- An LLM provider abstraction with the key on the server only. Conversations, context retrieval from stored candles, indicators and news, RAG, and a decision journal.
- Output schema with timestamps, sources, supporting and contradicting evidence, uncertainty, invalidation conditions, and a separation of verified data from inference.
- Tests: stale or missing data leads to a refusal or caveat, never fabricated numbers.
- **Prerequisite:** Q4.

## Phase 7 — Signal generation
- Rule-based setups (versioned rule sets) producing LONG, SHORT or NO TRADE, with entry, stop, targets, R:R, evidence, expiry and invalidation. Deduplication and expiry. No signal on stale data. The LLM explains signals and never computes them.

## Phase 8 — Paper-trading engine
- Virtual accounts, orders, fills, positions; long and short; partial closes; costs and spread; SL/TP simulation; realised and unrealised P&L; instrument-specific pip, tick and contract maths.
- Risk limits: per trade, daily loss, open positions, exposure, leverage, losing streak, kill switch. Every execution goes into the audit log.
- Hard rule: no broker or real-money code path.

## Phase 9 — Paper-trading autopilot
- Opt-in automation (manual approval is the default). User-controlled limits that the system cannot change. An emergency stop. Feed failure halts new entries. Every decision is recorded.

## Phase 10 — Portfolio and financial tracking
- Portfolio dashboard reconciled with the trade history. A separate personal finance tracker, clearly separated from virtual balances. Reports and exports.

## Phase 11 — Backtesting
- An event-driven backtester reusing the Phase 7 rules and Phase 8 execution model. Costs, slippage, sessions, walk-forward and out-of-sample evaluation. Look-ahead-bias tests. Metrics with minimum-sample guards.

## Phase 12 — News and economic intelligence
- Licensed news and economic-calendar adapters, instrument relevance mapping, freshness labels.
- **Prerequisite:** provider choice.

## Phase 13 — Professional UI
- Modularise `web/index.html` into components. A design system. The 15 pages. Data-freshness and simulated-activity badges everywhere. Degraded mode when providers are down.

## Phase 14 — Final testing and deployment
- End-to-end tests, failure-injection tests, dependency audit, performance checks, Docker for the Python service, deployment, monitoring, and backup and recovery runbooks.

---

## Sequencing notes

- **Phase 2 must precede every financial feature.** Today's API is public (S1), so building portfolios or paper accounts before auth would expose them.
- **O1 (updater repo mismatch)** should be resolved before the next desktop release, whatever phase that falls in.
- Each phase is large. Inside a phase, work lands as small verified commits. The `phase-NN:` commit marks completion.
