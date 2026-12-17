"""Random tokens and their at-rest representation (SHA-256; tokens are high-entropy,
so a fast hash is appropriate — unlike passwords)."""

from __future__ import annotations

import hashlib
import hmac
import secrets


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def new_recovery_code() -> str:
    # 10 chars from an unambiguous alphabet, shown as XXXXX-XXXXX
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    raw = "".join(secrets.choice(alphabet) for _ in range(10))
    return f"{raw[:5]}-{raw[5:]}"


def normalize_recovery_code(code: str) -> str:
    c = code.strip().upper().replace(" ", "")
    if len(c) == 10 and "-" not in c:
        c = f"{c[:5]}-{c[5:]}"
    return c
