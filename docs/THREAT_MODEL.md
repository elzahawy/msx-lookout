# MAX Threat Model

Method: STRIDE over the system's data flows. This is reviewed at the end of each phase; new components add rows.
Status key: **Mitigated** (control in place and tested) · **Partial** (control in place, known gap) · **Open** (accepted or scheduled).

## 1. System and trust boundaries (local-first deployment)

```
 [Browser / Tauri webview] --HTTP 127.0.0.1--> [MAX service (FastAPI)] ---> [SQLite file in data/]
        ^  user                                   |   |                      [data/secret.key]
        |                                          |   +--> SMTP server (email, optional)
        |                                          +------> Market-data / news / LLM providers (Phases 3, 6, 12)
 [TradingView alert servers] --HTTPS webhook (Phase 4, needs a public tunnel) --> [MAX service]
```

| # | Boundary |
|---|---|
| TB1 | Browser ↔ MAX API (user input, bearer tokens) |
| TB2 | MAX ↔ local disk (database, key, backups) |
| TB3 | MAX ↔ external providers (untrusted data in) |
| TB4 | Internet ↔ webhook endpoint (untrusted callers) |

**Assets, most valuable first:**
1. account credentials and sessions
2. users' private data (watchlists, simulated portfolios, personal finance records, AI conversations)
3. integrity of market data and computed analysis
4. the audit log
5. `MAX_SECRET_KEY`

## 2. Threats

| ID | STRIDE | Threat | Control | Status |
|---|---|---|---|---|
| T1 | Spoofing | Password guessing / credential stuffing | Argon2id, per-IP rate limit, account lockout, MFA | Mitigated |
| T2 | Spoofing | Stolen bearer token reused | 256-bit tokens, hashed at rest, idle + absolute expiry, revoke-one / revoke-all, reset revokes all | Mitigated |
| T3 | Spoofing | TOTP code phished and replayed | Code usable once (time-step tracking); short MFA challenge (5 min, single-use) | Partial: real-time phishing relays can't be stopped by TOTP. Passkeys would fix this; deferred |
| T4 | Info disclosure | Account enumeration via register/login/reset | Uniform responses and timing | Mitigated |
| T5 | Elevation | User reads/changes another user's data (IDOR) | `user_id` filter in the single data layer; 404 for foreign ids; tests | Mitigated |
| T6 | Elevation | User becomes admin | Role not settable via API body (`extra=forbid`); admin role only via CLI or an existing admin; audited | Mitigated |
| T7 | Tampering | Mass assignment of unexpected fields | Strict Pydantic models (`extra=forbid`) | Mitigated |
| T8 | Info disclosure | Secrets or PII in logs | Redaction, no query strings, tests assert no password/token in logs | Mitigated |
| T9 | Info disclosure | Stack traces / internals in responses | Generic 500 envelope | Mitigated |
| T10 | Tampering / disclosure | XSS in the MAX UI stealing tokens | Strict CSP without inline script; UI renders with `textContent` (Phase 13) | Partial until Phase 13 ships the UI |
| T11 | Info disclosure | Database file copied from disk | MFA secrets encrypted; passwords/tokens hashed; BitLocker recommended for the rest | Partial: depends on the OS's full-disk encryption |
| T12 | Info disclosure | Secrets committed to Git | `.gitignore` for `.env`/`data/`; `detect-secrets` in CI | Mitigated |
| T13 | DoS | Request floods / huge bodies | Global and auth rate limits; 1 MB body cap | Mitigated (single process) |
| T14 | Repudiation | User denies an action | Append-only audit log with request IDs | Mitigated |
| T15 | Tampering | Forged webhook alerts / replays | Per-user secret URL (hashed, hidden in logs), 5-minute window, repeats ignored, rate limit; content is only displayed | Mitigated; anyone who obtains the address can send fake alerts until it is replaced |
| T16 | Tampering | Malicious or wrong market data from a provider | Validation, source and timestamp on every record, invalid bars rejected, stale data flagged, wrong-instrument answers refused | Mitigated; a plausible but wrong price from a source is still possible |
| T17 | Tampering | LLM invents prices or indicator values | The model gets its figures from read-only lookups; every number in an answer is compared with them and unmatched ones are flagged | Partly mitigated: a real number used in the wrong place isn't caught |
| T17a | Tampering | Instructions hidden in announcements, notes or questions steer the assistant | All its tools are read-only and limited to the signed-in user; outside text arrives only as data; answers are shown as plain text without links | Mitigated for actions; misleading wording is still possible |
| T17b | Info disclosure / cost | AI key leaks or is overused | Key only in the service's `.env`, sent only to api.anthropic.com, never in errors or logs; daily limit per user | Mitigated; a spend limit at the provider is recommended |
| T18 | Elevation | Autopilot changes its own risk limits | Limits writable only through user-authenticated API; autopilot has no write path (Phase 9) | Open: Phase 9 |
| T19 | Financial harm | Paper trading mistaken for real trading | No broker code path exists; all simulated values labelled (Phases 8–13) | Mitigated by design; labelling Open until UI |
| T20 | Supply chain | Vulnerable or compromised dependency | Pinned versions, `pip-audit` in CI, SHA-pinned GitHub Actions | Partial: no hash-pinned lockfile yet |
| T21 | Info disclosure | `secret.key` lost → MFA secrets unrecoverable | Backup guidance keeps the key with backups | Partial |
| T22 | Info disclosure | Script injected through Lookout's shared, publicly writable data steals a MAX sign-in | Page policy blocks injected scripts; MAX tab never builds HTML from text; token kept per browser tab | Mitigated |

## 3. Accepted risks (local-first)

- **HTTP on localhost:** traffic never leaves the machine, so TLS isn't used. Any LAN or internet exposure requires HTTPS (enforced in deployment docs, Phase 14).
- **In-memory rate limiting:** limits reset when the service restarts. Acceptable for one process on one PC.
