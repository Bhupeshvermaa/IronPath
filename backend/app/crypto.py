"""Application-layer encryption for constraint and symptom descriptions (spec §2)."""
from __future__ import annotations

from cryptography.fernet import Fernet


class FieldCipher:
    def __init__(self, key: str) -> None:
        if not key:
            raise RuntimeError("FERNET_KEY is not set")
        self._f = Fernet(key.encode())

    def encrypt(self, text: str) -> bytes:
        return self._f.encrypt(text.encode())

    def decrypt(self, blob: bytes) -> str:
        return self._f.decrypt(bytes(blob)).decode()

    @staticmethod
    def as_pg_bytea_literal(blob: bytes) -> str:
        """bytea in the hex text form jsonb_populate_record accepts."""
        return "\\x" + blob.hex()
