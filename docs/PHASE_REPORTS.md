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
- **Security checks:** ruff security rules pass; `pip-audit`: no known vulnerabilities; `detect-secrets`: no new secrets (3 reviewed false positives baselined).
- **Application run:** a live uvicorn server went through register → outbox email → verify → login → `/me` → watchlist → logout. The password and tokens appeared in the logs 0 times.
- **Known issues:**
  - The TOTP code is not phishing-resistant (passkeys deferred).
  - The SQLite file depends on BitLocker for at-rest encryption.
  - Rate limits are in-memory.
