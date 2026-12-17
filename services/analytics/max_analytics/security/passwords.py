"""Password hashing (Argon2id) and password policy."""

from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

# argon2-cffi defaults are Argon2id with RFC 9106 "low memory" parameters.
_hasher = PasswordHasher()

MIN_LENGTH = 12
MAX_LENGTH = 256  # bounds hashing cost per request

# Small built-in deny list of the most common passwords that satisfy the length rule.
_COMMON = {
    "password1234",
    "123456789012",
    "qwertyuiop12",
    "iloveyou1234",
    "passwordpassword",
    "administrator",
    "letmein12345",
    "welcome12345",
    "trustno1trustno1",
    "aaaaaaaaaaaa",
}


class WeakPassword(ValueError):
    pass


def check_policy(password: str, email: str | None = None) -> None:
    if len(password) < MIN_LENGTH:
        raise WeakPassword(f"password must be at least {MIN_LENGTH} characters")
    if len(password) > MAX_LENGTH:
        raise WeakPassword(f"password must be at most {MAX_LENGTH} characters")
    lowered = password.lower()
    if lowered in _COMMON or len(set(password)) < 4:
        raise WeakPassword("password is too common or too repetitive")
    if email and email.split("@")[0].lower() in lowered and len(email.split("@")[0]) >= 4:
        raise WeakPassword("password must not contain your email name")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored_hash: str, password: str) -> bool:
    if len(password) > MAX_LENGTH:
        return False
    try:
        return _hasher.verify(stored_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(stored_hash: str) -> bool:
    return _hasher.check_needs_rehash(stored_hash)


# A real hash of a random value: verifying against it for unknown emails keeps login
# timing the same whether or not the account exists.
DUMMY_HASH = _hasher.hash("not-a-real-password-used-only-for-timing")
