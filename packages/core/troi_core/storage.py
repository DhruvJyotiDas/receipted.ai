"""Object storage interface with an encrypted local implementation.

Objects are encrypted with AES-256-GCM before they touch disk. Keys are tenant-prefixed; reads check the prefix so a
caller can never read another tenant's object by guessing a key. A cloud implementation (S3-compatible with SSE-KMS)
would implement the same interface; it is not included and is documented as an integration point.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
from pathlib import Path
from typing import Protocol

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_SAFE = re.compile(r"^[a-zA-Z0-9_.\-/]+$")


class ObjectStore(Protocol):
    def put(self, tenant_id: str, key: str, data: bytes) -> str: ...
    def get(self, tenant_id: str, key: str) -> bytes: ...
    def delete(self, tenant_id: str, key: str) -> None: ...


class LocalEncryptedStore:
    def __init__(self, root: Path, key_b64: str, secret_fallback: str = ""):
        self.root = root
        if key_b64:
            key = base64.b64decode(key_b64)
        else:  # development only: derive from the (dev) secret so restarts can read prior objects
            key = hashlib.sha256(("troi-storage:" + secret_fallback).encode()).digest()
        if len(key) != 32:
            raise ValueError("storage key must be 32 bytes (base64)")
        self._aead = AESGCM(key)

    def _path(self, tenant_id: str, key: str) -> Path:
        if not _SAFE.match(key) or ".." in key or key.startswith("/"):
            raise ValueError("unsafe object key")
        if not _SAFE.match(tenant_id):
            raise ValueError("unsafe tenant id")
        return self.root / tenant_id / key

    def put(self, tenant_id: str, key: str, data: bytes) -> str:
        path = self._path(tenant_id, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        nonce = os.urandom(12)
        blob = nonce + self._aead.encrypt(nonce, data, tenant_id.encode())
        path.write_bytes(blob)
        return f"{tenant_id}/{key}"

    def get(self, tenant_id: str, key: str) -> bytes:
        blob = self._path(tenant_id, key).read_bytes()
        return self._aead.decrypt(blob[:12], blob[12:], tenant_id.encode())

    def delete(self, tenant_id: str, key: str) -> None:
        path = self._path(tenant_id, key)
        if path.exists():
            path.unlink()


def default_store() -> LocalEncryptedStore:
    from .config import get_settings

    s = get_settings()
    return LocalEncryptedStore(s.storage_dir, s.storage_key, s.secret_key)
