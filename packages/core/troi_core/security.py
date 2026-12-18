"""Credentials, sessions, API keys and role-based permissions.

* Passwords: Argon2id (``argon2-cffi``).
* Sessions: opaque 256-bit random tokens in an HttpOnly cookie; only SHA-256 hashes are stored; revocable; CSRF
  protection uses a separate per-session token echoed in ``X-CSRF-Token`` (double submit, hash compared server-side).
* API keys: ``troi_<prefix>_<secret>``; looked up by prefix, secret compared by constant-time hash comparison;
  scoped, optionally bound to a single source, revocable and expiring.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()

ROLES = ("org_admin", "integrator", "analyst", "reviewer", "policy_author", "finance_approver", "auditor")

PERMISSIONS: dict[str, set[str]] = {
    "org_admin": {"read", "ingest", "sources.manage", "imports.manage", "policy.author", "rates.view", "scenarios.manage",
                  "exports.create", "investigations.manage", "alerts.manage", "admin.members", "admin.keys",
                  "admin.settings", "audit.view", "experiments.manage", "review.act"},
    "integrator": {"read", "ingest", "sources.manage", "imports.manage", "admin.keys"},
    "analyst": {"read", "scenarios.manage", "exports.create", "investigations.manage", "experiments.manage",
                "alerts.manage"},
    "reviewer": {"read", "review.act", "investigations.manage"},
    "policy_author": {"read", "policy.author", "scenarios.manage", "rates.draft"},
    "finance_approver": {"read", "policy.approve", "rates.view", "rates.manage", "finance.manage",
                         "statements.publish", "review.approve", "exports.create", "scenarios.manage"},
    "auditor": {"read", "rates.view", "audit.view", "exports.create"},
}

KEY_SCOPES = {"events:write": {"ingest"}, "imports:write": {"ingest", "imports.manage"}, "read": {"read"}}


def permissions_for(roles: list[str]) -> set[str]:
    out: set[str] = set()
    for role in roles:
        out |= PERMISSIONS.get(role, set())
    return out


def hash_password(password: str) -> str:
    if len(password) < 10:
        raise ValueError("password must be at least 10 characters")
    return _hasher.hash(password)


def verify_password(stored: str, password: str) -> bool:
    try:
        return _hasher.verify(stored, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def token() -> str:
    return secrets.token_urlsafe(32)


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def new_api_key() -> tuple[str, str, str]:
    """Return (full_key, prefix, secret_hash)."""
    prefix = secrets.token_hex(6)
    secret = secrets.token_urlsafe(32)
    return f"troi_{prefix}_{secret}", prefix, sha256(secret)


def parse_api_key(value: str) -> tuple[str, str] | None:
    parts = value.split("_", 2)
    if len(parts) != 3 or parts[0] != "troi" or len(parts[1]) != 12:
        return None
    return parts[1], parts[2]
