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
