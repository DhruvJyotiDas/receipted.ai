"""Request context: authentication, tenant scoping, permissions and pagination."""

from __future__ import annotations

import base64
import functools
import inspect
import json
import typing
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from fastapi import Depends, Header, Request
from fastapi.routing import APIRoute
from sqlalchemy import select
from sqlalchemy.orm import Session
from troi_core.config import Settings
from troi_core.db import models as m
from troi_core.db.session import scoped
from troi_core.ids import clock
from troi_core.logging import request_id
from troi_core.security import KEY_SCOPES, parse_api_key, permissions_for, same, sha256
from troi_core.services.common import Actor, Forbidden, ServiceError

SESSION_COOKIE = "troi_session"
CSRF_HEADER = "x-csrf-token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


class Unauthorized(ServiceError):
    def __init__(self, message: str = "authentication required"):
        super().__init__("unauthorized", message, status=401)


@dataclass
class Ctx:
    actor: Actor
    session: Session
    settings: Settings
    user: m.User | None
    auth_session: m.AuthSession | None


def settings_of(request: Request) -> Settings:
    return request.app.state.settings


def _key_actor(settings: Settings, value: str) -> tuple[Actor, None]:
    parsed = parse_api_key(value)
    if parsed is None:
        raise Unauthorized("malformed API key")
    prefix, secret = parsed
    with scoped(settings.database_url) as s:
        key = s.scalar(select(m.ApiKey).where(m.ApiKey.prefix == prefix))
        now = clock.now()
        if key is None or not same(key.key_hash, sha256(secret)) or key.revoked_at is not None or (
                key.expires_at is not None and key.expires_at < now):
            raise Unauthorized("invalid, revoked or expired API key")
        if key.last_used_at is None or now - key.last_used_at > timedelta(minutes=1):
            key.last_used_at = now
        perms: set[str] = set()
        for scope in key.scopes:
            perms |= KEY_SCOPES.get(scope, set())
        return Actor(key.tenant_id, key_id=key.id, roles=[f"key:{s_}" for s_ in key.scopes], permissions=perms,
                     source_name=key.source_name, request_id=request_id.get()), None


def _session_actor(settings: Settings, token: str, workspace: str | None) -> tuple[Actor, m.AuthSession, m.User]:
    with scoped(settings.database_url) as s:
        sess = s.scalar(select(m.AuthSession).where(m.AuthSession.token_hash == sha256(token)))
        now = clock.now()
        if sess is None or sess.revoked_at is not None or sess.expires_at < now:
            raise Unauthorized("session expired or signed out")
        user = s.get(m.User, sess.user_id)
        if user is None or user.disabled:
            raise Unauthorized("user disabled")
        tenant_id = workspace or sess.tenant_id
        if tenant_id is None:
            return Actor("", user_id=user.id, request_id=request_id.get()), sess, user
    with scoped(settings.database_url, tenant_id, user.id) as s:
        mem = s.scalar(select(m.Membership).where(m.Membership.user_id == user.id, m.Membership.tenant_id == tenant_id))
        if mem is None or mem.disabled:
            raise Forbidden("you are not a member of this workspace")
        roles = list(mem.roles)
    return Actor(tenant_id, user_id=user.id, roles=roles, permissions=permissions_for(roles),
                 request_id=request_id.get()), sess, user


def ctx(request: Request, authorization: str | None = Header(default=None),
        x_workspace: str | None = Header(default=None)) -> Iterator[Ctx]:
    settings = settings_of(request)
    auth_session: m.AuthSession | None = None
    user: m.User | None = None
    if authorization and authorization.lower().startswith("bearer "):
        actor, _ = _key_actor(settings, authorization[7:].strip())
    else:
        token = request.cookies.get(SESSION_COOKIE)
        if not token:
            raise Unauthorized()
        actor, auth_session, user = _session_actor(settings, token, x_workspace)
        if request.method not in SAFE_METHODS:
            csrf = request.headers.get(CSRF_HEADER, "")
            if not csrf or not same(auth_session.csrf_hash, sha256(csrf)):
                raise ServiceError("csrf_failed", "missing or invalid CSRF token", status=403)
    if not actor.tenant_id:
        raise ServiceError("no_workspace", "select a workspace first", status=409)
    with scoped(settings.database_url, actor.tenant_id, actor.user_id) as session:
        yield Ctx(actor=actor, session=session, settings=settings, user=user, auth_session=auth_session)


def _committing(endpoint: Callable[..., Any]) -> Callable[..., Any]:
    """Commit the request's unit of work before the response is produced.

    Dependency teardown may run after the response has been sent, so a failed commit there could follow a success
    acknowledgement. Committing inside the endpoint guarantees a 2xx means the write is durable.
    """
    if inspect.iscoroutinefunction(endpoint):
        @functools.wraps(endpoint)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            result = await endpoint(*args, **kwargs)
            for value in kwargs.values():
                if isinstance(value, Ctx):
                    value.session.commit()
            return result
        return async_wrapper

    @functools.wraps(endpoint)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        result = endpoint(*args, **kwargs)
        for value in kwargs.values():
            if isinstance(value, Ctx):
                value.session.commit()
        return result
    return wrapper


def _resolved(endpoint: Callable[..., Any], wrapper: Callable[..., Any]) -> Callable[..., Any]:
    # The wrapper lives in this module, so string annotations must be resolved against the endpoint's own module.
    hints = typing.get_type_hints(endpoint, include_extras=True)
    sig = inspect.signature(endpoint)
    params = [p.replace(annotation=hints.get(p.name, p.annotation)) for p in sig.parameters.values()]
    wrapper.__signature__ = sig.replace(parameters=params,  # type: ignore[attr-defined]
                                        return_annotation=hints.get("return", sig.return_annotation))
    return wrapper


class CommitRoute(APIRoute):
    def __init__(self, path: str, endpoint: Callable[..., Any], **kwargs: Any):
        super().__init__(path, _resolved(endpoint, _committing(endpoint)), **kwargs)


def require(permission: str):
    def dep(c: Ctx = Depends(ctx)) -> Ctx:
        c.actor.require(permission)
        return c
    return dep


def encode_cursor(values: list[Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(values, default=str).encode()).decode()


def decode_cursor(cursor: str | None) -> list[Any] | None:
    if not cursor:
        return None
    try:
        return json.loads(base64.urlsafe_b64decode(cursor.encode()).decode())
    except (ValueError, json.JSONDecodeError) as exc:
        raise ServiceError("invalid_cursor", "cursor is malformed") from exc


def clamp_limit(limit: int | None, default: int = 50, maximum: int = 200) -> int:
    if limit is None:
        return default
    if limit < 1 or limit > maximum:
        raise ServiceError("invalid_limit", f"limit must be between 1 and {maximum}")
    return limit
