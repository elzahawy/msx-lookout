"""Field-level encryption for secrets stored in the database (e.g. TOTP secrets).

Fernet = AES-128-CBC + HMAC-SHA256 with a random IV per message. The key is derived
from the service's master secret with HKDF, under a purpose label, so the same master
secret can safely derive separate keys for other purposes later.
"""

from __future__ import annotations

import base64

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


class DecryptionError(Exception):
    pass


class FieldCipher:
    def __init__(self, master_secret: str, purpose: str = "max/field-encryption/v1") -> None:
        if len(master_secret) < 16:
            raise ValueError("master secret too short")
        key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=purpose.encode()).derive(
            master_secret.encode("utf-8")
        )
        self._fernet = Fernet(base64.urlsafe_b64encode(key))

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except InvalidToken as e:
            raise DecryptionError("cannot decrypt field (wrong key or tampered data)") from e
