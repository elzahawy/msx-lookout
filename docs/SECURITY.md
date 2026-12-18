# MAX Security

Scope: the MAX service (`services/analytics/`), which runs locally on the owner's PC. The legacy MSX Lookout stack (Supabase + `web/index.html`) is covered in [PROJECT_AUDIT.md](PROJECT_AUDIT.md) §4.1. MAX does not use it.

**Paper trading only.** MAX has no broker connection, no order routing and no way to move money, and no phase adds one. Any future broker integration needs a separate legal, regulatory and security review.

## 1. Authentication

| Control | Implementation |
|---|---|
| Passwords | Argon2id (argon2-cffi defaults, RFC 9106), rehashed on login if parameters change. Policy: 12–256 chars, deny-list of common passwords, no long runs of one character, must not contain the email name. |
| Email verification | Required before first login. Single-use token, 24 h expiry, stored as SHA-256. |
| Password reset | Single-use token, 30 min expiry. A successful reset revokes every session. |
| Account enumeration | Registration, reset and resend give the same response whether or not the email exists. A wrong password and an unknown email give the same error with the same timing (dummy hash). An existing owner is emailed when someone tries to re-register their address. |
| Brute force | Per-IP rate limit on auth endpoints (default 20/min). Account lock after 10 failures (default 15 min). |
| MFA | TOTP (RFC 6238, 30 s, ±1 step drift). The secret is encrypted at rest. A code is accepted at most once (stored last time-step). 8 single-use recovery codes, hashed. Disabling needs password + code. |
| Sessions | 256-bit random bearer token (`Authorization: Bearer`). Only its SHA-256 is stored. Idle timeout 12 h, absolute 7 days. Users can list and revoke sessions, or "sign out everywhere". No cookies, so no CSRF exposure. Automatic checks by an open page don't extend the idle timeout. |

## 2. Authorization

- **Roles:** `user` and `admin`. Admin-only routes (`/api/v1/admin/*`) need `admin`.
  - The first admin is created on the PC with `python -m max_analytics.cli create-admin`. There is no self-service way to become admin.
  - An admin cannot demote themselves, so the system can't be left with no admin.
- **Per-user data isolation:** every user-owned table has `user_id`. Every query in `services/user_data.py` filters on the authenticated user. A record that belongs to someone else returns the same 404 as a missing one, so ids can't be probed.
  - Tests try to read, delete and revoke another user's watchlist, alerts, settings and sessions: `tests/test_access_control.py`.
  - The same rule applies to every later feature (portfolios, paper accounts, AI conversations).

> SQLite has no row-level security, unlike Postgres/Supabase. Isolation is enforced in the single data-access layer and proven by tests. If MAX moves to PostgreSQL, adding RLS policies as a second layer is recommended.

## 3. Input, output and transport

- Request bodies are Pydantic models with `extra="forbid"` and length limits. Fields such as `role` can't be smuggled in.
- Symbols, numbers (decimal strings, finite, positive, bounded), timezones and emails are validated server-side.
- Global body-size limit (default 1 MB) and global per-IP API rate limit (default 600/min).
- Errors use one envelope. Unexpected errors return a generic 500, and details are logged server-side only.
- Security headers on every response:
  - a strict CSP: `default-src 'self'`, no inline script, `frame-ancestors 'none'`
  - `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`
  - `Cache-Control: no-store` on the API
  - HSTS in production
- The only site that may be framed is TradingView's chart (`frame-src`). None of its code runs on MAX's page.
- A request is answered only after its changes are saved.
- CORS is off unless origins are configured explicitly.
- **TLS:** locally the service listens on `127.0.0.1` over HTTP. Any non-local deployment must sit behind HTTPS (see the Phase 14 deployment docs). Production config turns on HSTS.

## 4. Secrets and data at rest

| Item | Protection |
|---|---|
| `MAX_SECRET_KEY` | Required in production (≥ 32 chars). In development it's generated once into `data/secret.key`. The whole `data/` folder is git-ignored. |
| TOTP secrets | Fernet (AES-128-CBC + HMAC-SHA256) with a key derived from `MAX_SECRET_KEY` via HKDF. |
| Passwords | Argon2id hashes only. |
| Tokens, recovery codes | SHA-256 only. |
| The SQLite file | Not encrypted by SQLite itself. **Turn on BitLocker** (Windows) for the drive holding `data/`. This is the encryption-at-rest control for the database file. |
| Logs | JSON. Fields whose names look secret are redacted, query strings aren't logged, and audit details are scrubbed. Tests check that passwords and tokens never appear in logs. |
| Git | `.env`, `data/` and keys are git-ignored. `detect-secrets` runs in CI against `.secrets.baseline`, which has 3 reviewed false positives: a secret *name* in a workflow, a fake test password, and the updater's *public* key. |

## 5. Audit log

The `audit_log` table is append-only; the application has no update or delete path. It records:
- registration, verification, login success and failure, lockouts and MFA challenges
- logouts and session revocations
- password reset and change
- MFA enable and disable
- role changes (with the acting user)
- watchlist, alert and settings changes

Each row has a time, user, actor, IP and request ID. Admins read it at `GET /api/v1/admin/audit`.

## 6. Backup and recovery

- **Back up:** `python -m max_analytics.cli backup [--out PATH]` uses SQLite's online backup API. That gives a consistent copy while the service runs, which is then checked with `PRAGMA integrity_check`.
- **Restore:**
  1. Stop the service.
  2. Copy the backup over `data/max.db` and delete `data/max.db-wal` / `max.db-shm` if present.
  3. Start the service. Migrations bring an older backup up to the current schema.
- **Keep `data/secret.key` (or `MAX_SECRET_KEY`) with the backups.** Without it, encrypted MFA secrets can't be decrypted, and users would have to reset MFA via recovery codes or an admin.
- **Recommended:** a scheduled daily backup (Windows Task Scheduler) to a second disk or cloud folder. The Phase 14 deployment docs cover monitoring and restore drills.

## 7. Webhooks

TradingView alerts arrive at a secret address per user. Only its SHA-256 is stored, and the secret part is hidden in the access log. Messages must be JSON of at most 4 KB with a time within 5 minutes of now; repeats are ignored and each user is limited to 60 a minute. The content is shown as text and is never used as a price. See [TRADINGVIEW.md](TRADINGVIEW.md).

## 8. Reporting a problem

Open a private security advisory on the GitHub repository (Security → Advisories). Do not file public issues for vulnerabilities.

## 9. Verification (Phase 2)

| Check | Result |
|---|---|
| `pytest` (64 tests incl. cross-user access, lockout, rate limits, MFA replay, encryption, log hygiene) | pass |
| `ruff check` with security rules (`S`, bandit equivalents) | pass |
| `pip-audit -r requirements.txt` | no known vulnerabilities (2026-12-17) |
| `detect-secrets` over all tracked files | no new secrets |
| Live server: register → email → verify → login → data → logout; password and tokens absent from logs | pass |
