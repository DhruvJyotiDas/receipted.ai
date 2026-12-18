"""Shared service helpers: audit records, typed service errors and actor context."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from ..db.models import AuditRecord
from ..ids import clock, new_id


class ServiceError(Exception):
    """Typed error mapped to an HTTP response by the API layer."""

    status = 400

    def __init__(self, code: str, message: str, *, status: int | None = None, detail: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail
        if status is not None:
            self.status = status


class NotFound(ServiceError):
    def __init__(self, what: str):
        super().__init__("not_found", f"{what} not found", status=404)


class Forbidden(ServiceError):
    def __init__(self, message: str = "permission denied"):
        super().__init__("forbidden", message, status=403)


class Conflict(ServiceError):
    def __init__(self, code: str, message: str, detail: Any = None):
        super().__init__(code, message, status=409, detail=detail)


@dataclass
class Actor:
    tenant_id: str
    user_id: str | None = None
    key_id: str | None = None
    roles: list[str] = field(default_factory=list)
    permissions: set[str] = field(default_factory=set)
    source_name: str | None = None  # API keys may be bound to one source
    request_id: str | None = None

    @property
    def kind(self) -> str:
        return "user" if self.user_id else "key" if self.key_id else "system"

    @property
    def ref(self) -> str:
        return self.user_id or self.key_id or "system"

    def require(self, permission: str) -> None:
        if permission not in self.permissions:
            raise Forbidden(f"missing permission {permission}")


SYSTEM = "system"


def audit(session: Session, actor: Actor, action: str, target_type: str | None = None, target_id: str | None = None,
          **detail: Any) -> None:
    session.add(AuditRecord(
        id=new_id("aud"), tenant_id=actor.tenant_id, actor_id=actor.ref, actor_kind=actor.kind, action=action,
        target_type=target_type, target_id=target_id, detail=detail, request_id=actor.request_id,
        created_at=clock.now(),
    ))
