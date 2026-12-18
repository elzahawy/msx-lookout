# Phase completion reports

One entry per phase, newest last. Each records what was verified, not just what was written.

---

## Phase 0: Repository audit
- **Status:** complete
- **Commit:** `0282832`
- **Delivered:** `PROJECT_AUDIT.md`, `ARCHITECTURE.md`, `DEVELOPMENT_ROADMAP.md`
- **Tests:** existing suite 44/44; type check clean

## Phase 1: Application foundation
- **Status:** complete. CI couldn't run because GitHub Actions is disabled on the fork.
- **Commit:** `b29e29b`
- **Delivered:**
  - updater pointed at `elzahawy/msx-lookout`
  - lint clean and enforced
  - ingest fixes C1–C3
  - `health` action
  - FastAPI service foundation
  - `.env.example` files and `DEVELOPMENT.md`
- **Tests:** Deno 51/51, pytest 25/25, live server checked

## Phase 2: Authentication and security
- **Status:** complete
- **Commit:** `b554593`
- **Decision:** local-first. SQLite + own auth instead of Supabase (owner's choice, 2026-12-17).
- **Delivered:**
  - **Database:** SQLAlchemy + Alembic migrations (`0001_auth`).
  - **Accounts:** register, email verification, login/logout, reset/change password, TOTP MFA with recovery codes and replay protection.
  - **Sessions and roles:** bearer sessions (hashed, idle/absolute expiry, revocation) and roles.
  - **Per-user data:** watchlist, alerts and settings with enforced ownership.
  - **Hardening:** rate limits, lockout, body cap, security headers/CSP, append-only audit log, field encryption, CLI (`migrate`, `create-admin`, `backup`).
  - **Docs:** `SECURITY.md`, `THREAT_MODEL.md`.
- **Database changes:** new SQLite schema with 8 tables (migration `0001_auth`).
- **Tests:**
  - pytest **64/64**, including:
    - cross-user access attempts
    - admin role enforcement
    - lockout and rate limits
    - MFA replay
    - tampered ciphertext
    - log hygiene
    - migration ↔ model drift
    - CLI backup integrity
  - Deno 51/51 (unchanged).
- **Security checks:** ruff security rules pass; `pip-audit`: no known vulnerabilities; `detect-secrets`: no new secrets (3 reviewed false positives baselined). *Correction in Phase 3: that scan skipped files not yet tracked by Git, so this phase's new files were not covered. They have since been scanned; the flagged lines are test passwords and a code alphabet, not secrets. The scan now includes untracked files.*
- **Application run:** a live uvicorn server went through register → outbox email → verify → login → `/me` → watchlist → logout. The password and tokens appeared in the logs 0 times.
- **Known issues:**
  - The TOTP code is not phishing-resistant (passkeys deferred).
  - The SQLite file depends on BitLocker for at-rest encryption.
  - Rate limits are in-memory.

## Phase 3: Market data infrastructure
- **Commit:** `9a00aeb`
- **Status:** complete, with two sources not verified live (below)
- **Delivered:** 5 price sources behind one interface, 9 timeframes, validation, duplicate/correction/gap handling, staleness warnings, MSX announcements, background scheduler, market API, CLI commands, `MARKET_DATA.md`
- **Fixed:** the `/docs` page was blank because the security policy blocked its script
- **Database changes:** 5 tables (migration `0002_market_data`)
- **Tests:** pytest **137/137**; tests cannot reach the network
- **Live check (2026-12-17):** Binance 730 daily, 1,440 hourly and 1,440 one-minute bars with no gaps; ECB about 510 daily rates, with gaps on holidays and one missing same-day rate; 20 MSX announcements, none duplicated on a second run
- **Known issues:**
  - Twelve Data (no key) and MSX prices (not opted in) are tested only with controlled responses
  - Exchange holidays are not modelled
  - News articles are moved to Phase 12

## MAX tab in MSX Lookout (between Phases 3 and 4)
- **Why:** the owner asked for MAX to be part of Lookout rather than a separate app
- **Delivered:** a fifth tab (`web/max.js`): sign-in, registration, password reset, MFA, market list and search, price, chart, announcements. The MAX service serves the Lookout page, and `Start MAX.cmd` starts it.
- **Not included:** signals, paper trading and the AI assistant, which aren't built yet
- **Security:** injected scripts are blocked by a page policy (own script by hash, libraries by exact URL); text is never inserted as HTML; the sign-in token is dropped when the browser tab closes
- **Tests:** pytest **150/150**, Deno 51/51
- **Checked in Edge:** register, confirm, wrong password, sign in, Bitcoin and EUR/USD charts, missing-key message, phone width, sign out. Lookout's Charts tab gave the same result for BKMB before and after. MFA and password-reset screens were not clicked through.
- **Known limits:** on the public website and in the desktop app the tab only explains how to start MAX

## Phase 5: Quantitative analysis engine
- **Commit:** `9aae251`
- **Status:** complete. Built before Phase 4 because the AI assistant (Phase 6) depends on it; the owner agreed.
- **Delivered:**
  - averages, RSI, MACD, Bollinger, ATR, volatility, support/resistance, Fibonacci, trend, candlestick patterns, volume
  - `GET /api/v1/market/analysis`
  - an analysis panel under each chart in the MAX tab
  - `ANALYSIS.md`
- **Database changes:** none
- **Tests:** pytest **167/167**, Deno 51/51. RSI and EMA match published worked examples; a test confirms later bars can't change earlier values.
- **Security checks:** ruff security rules, `pip-audit` and the secrets scan pass
- **Checked in Edge with live prices (2026-12-17):** Bitcoin daily and hourly, EUR/USD daily, phone width
- **Known issues:**
  - The other indicators are tested against hand-made cases, not published examples
  - None of the rules is tested for profitability (Phase 11)

## Phase 6: MAX AI engine
- **Commit:** `75d0750`
- **Status:** built and tested with controlled responses. **Not verified with the real AI service**, because there is no API key yet.
- **Delivered:**
  - provider interface with a Claude implementation; key on the server only
  - 8 read-only lookups, stored with each answer as its sources
  - number check with one automatic correction, then a visible warning
  - conversations, decision journal, daily limit per user
  - "Ask MAX" and "My journal" screens in the MAX tab
  - `ASSISTANT.md`
- **Database changes:** 3 tables (migration `0003`)
- **Tests:** pytest **211/211**, Deno 51/51, covering invented numbers, stale and missing data, refusals, service errors, key leaks, user isolation, limits and instructions hidden in data
- **Security checks:** ruff security rules, `pip-audit` and the secrets scan pass
- **Checked in Edge with a stand-in for the AI and live Bitcoin data (2026-12-17):** asking, sources, invented-number warning, service failure, saving to and deleting from the journal, reopening and deleting a conversation, phone width; HTML in an answer stayed plain text
- **Known issues:**
  - Answer quality, cost and speed are unknown until a key is set
  - The check can't catch a real number used in the wrong place
  - No news articles (Phase 12)

## Phase 4: TradingView integration and price alerts
- **Status:** complete, except that no real TradingView message has been received (below). Built after Phases 5 and 6.
- **Delivered:**
  - price alerts that fire, with a background check about once a minute
  - Alerts screen, unread count on the MAX tab, optional pop-ups and email
  - TradingView chart for every market except MSX shares
  - receiver for TradingView alerts with a secret address per user
  - `TRADINGVIEW.md`
- **Fixed:** the service could answer "done" just before the change was saved. It now saves first, on every endpoint.
- **Database changes:** 2 tables and 4 columns on `price_alerts` (migration `0004`)
- **Tests:** pytest **251/251**, Deno 51/51, covering early, repeated and stale firing, other users, deleted alerts, source failures, forged, repeated and old webhook messages, and the secret staying out of logs
- **Security checks:** ruff security rules, `pip-audit` and the secrets scan pass
- **Checked in Edge with live prices (2026-12-17):** an alert fired on Bitcoin, the unread count, deleting, creating and removing the webhook address, messages posted to it from this PC, TradingView chart, phone width, sign-out. Every TradingView symbol in use was also opened on its own and showed prices.
- **Not verified:**
  - an alert sent by TradingView itself: MAX has no public address
  - browser pop-ups and real email delivery
- **Known issues:**
  - alerts work only while MAX runs and the PC is awake
  - one test run during which the PC went to sleep had 3 failures; four runs on an awake PC passed. The failing tests weren't recorded; the likely cause is the clock jumping during sleep.

## Between phases: market briefing, reading aloud, easier to find
- **Status:** built and tested with a stand-in for the AI. **The real AI briefing hasn't been tried**, because there is no API key yet.
- **Asked for:** the AI couldn't be found, it should look at the market by itself and talk, and gold and USD charts were missing.
- **Delivered:**
  - briefing card at the top of Markets: a free table worked out on this PC, plus an AI briefing renewed at most every 4 hours
  - read aloud with the browser's voice, on by default, can be switched off, plus Read aloud and Stop on every answer
  - the sign-in screen says what MAX does; a larger "Ask MAX a question" button
  - markets without MAX prices (gold before a Twelve Data key) open the TradingView candle chart straight away
- **Not done, on purpose:** trading with real money. The project rules allow only virtual money (paper trading, Phase 8).
- **Database changes:** 1 column, `user_settings.speak_aloud` (migration `0005`)
- **Fixed:** the price formatter crashed on numbers, and the overview crashed when a price source wasn't set up at all. Tests and the browser check found these.
- **Tests:** pytest **256/256**, Deno 51/51; new tests for the 4-hour reuse, failed briefings, other users, a missing key, the overview order and the voice setting
- **Checked in Edge with live prices (2026-12-18):** the briefing appeared and was read aloud once; it was reused without speaking again; Read aloud; the gold chart; switching the voice off; phone width.
- **Not verified:** how the voices sound. The browser check replaced the voice with a recorder.
