"""Encryption and deterministic HMAC hashing for student records at rest."""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

from cryptography.fernet import Fernet


class RecordCrypto:
    """Encrypts sensitive student payloads at rest using Fernet symmetric encryption."""

    def __init__(self, fernet_key: str, hash_secret: str) -> None:
        if not fernet_key or fernet_key == "generate_a_fernet_key_and_paste_here":
            raise ValueError(
                "ENCRYPTION_KEY must be set to a valid Fernet key. "
                "Generate one with: python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
            )
        self._fernet = Fernet(fernet_key.encode("utf-8"))
        self._hash_secret = hash_secret.encode("utf-8")

    def encrypt_text(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    def decrypt_text(self, ciphertext: str) -> str:
        return self._fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")

    def encrypt_json(self, payload: Any) -> str:
        serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        return self.encrypt_text(serialized)

    def decrypt_json(self, ciphertext: str) -> Any:
        return json.loads(self.decrypt_text(ciphertext))

    def hash_student_id(self, student_id: str) -> str:
        normalized = student_id.strip().upper()
        return hmac.new(self._hash_secret, normalized.encode("utf-8"), hashlib.sha256).hexdigest()
