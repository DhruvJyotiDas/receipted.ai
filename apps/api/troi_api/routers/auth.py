"""Authentication and workspace administration."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from troi_core.db import models as m
from troi_core.db.session import scoped
from troi_core.ids import clock, new_id
from troi_core.security import (
    ROLES,
    hash_password,
    new_api_key,
    sha256,
    token,
    verify_password,
)
from troi_core.services import workspaces
from troi_core.services.common import Actor, Conflict, NotFound, ServiceError, audit

from ..deps import SESSION_COOKIE, CommitRoute, Ctx, Unauthorized, ctx, require, settings_of

router = APIRouter(prefix="/v1", tags=["auth & administration"], route_class=CommitRoute)
_DUMMY_HASH = hash_password("timing-equalizer-not-a-password")


class LoginIn(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)
    workspace: str | None = None


def _workspaces(settings, user_id: str) -> list[dict[str, Any]]:  # noqa: ANN001
    with scoped(settings.database_url, None, user_id) as s:
        rows = s.execute(select(m.Membership, m.Tenant).join(m.Tenant, m.Tenant.id == m.Membership.tenant_id)
                         .where(m.Membership.user_id == user_id, m.Membership.disabled.is_(False))).all()
        return [{"id": t.id, "slug": t.slug, "name": t.name, "kind": t.kind, "industry": t.industry,
                 "currency": t.reporting_currency, "timezone": t.timezone, "roles": mem.roles} for mem, t in rows]


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response) -> dict[str, Any]:
    settings = settings_of(request)
    with scoped(settings.database_url) as s:
        user = s.scalar(select(m.User).where(m.User.email == body.email.strip().lower()))
        ok = verify_password(user.password_hash if user else _DUMMY_HASH, body.password)
        if not user or not ok or user.disabled:
            raise Unauthorized("email or password is incorrect")
        user_id, name, email = user.id, user.display_name, user.email
    spaces = _workspaces(settings, user_id)
    if not spaces:
        raise ServiceError("no_workspace", "this account has no workspace memberships", status=403)
    return _start_session(request, response, settings, user_id, name, email, spaces, body.workspace, "auth.login")


def _start_session(request: Request, response: Response, settings, user_id: str, name: str, email: str,  # noqa: ANN001, PLR0913
                   spaces: list[dict[str, Any]], workspace: str | None, action: str) -> dict[str, Any]:
    chosen = next((w for w in spaces if workspace in (w["id"], w["slug"])), spaces[0])
    session_token, csrf = token(), token()
    now = clock.now()
    with scoped(settings.database_url) as s:
        s.add(m.AuthSession(id=new_id("ses"), token_hash=sha256(session_token), csrf_hash=sha256(csrf), user_id=user_id,
                            tenant_id=chosen["id"], created_at=now,
                            expires_at=now + timedelta(hours=settings.session_ttl_hours),
                            user_agent=(request.headers.get("user-agent") or "")[:200]))
    with scoped(settings.database_url, chosen["id"], user_id) as s:
        audit(s, Actor(chosen["id"], user_id), action, "user", user_id)
    response.set_cookie(SESSION_COOKIE, session_token, httponly=True, secure=settings.cookie_secure, samesite="strict",
                        max_age=settings.session_ttl_hours * 3600, path="/")
    return {"user": {"id": user_id, "name": name, "email": email}, "csrf_token": csrf, "workspaces": spaces,
            "workspace": chosen}


# One-click guest sign-in for the public synthetic demo. Admin and integrator accounts stay password-only, so guests
# cannot manage members, API keys, sources or workspace settings.
GUEST_ROLES: dict[str, str] = {
    "analyst": "analyst@demo.local",
    "reviewer": "reviewer@demo.local",
    "policy_author": "author@demo.local",
    "finance_approver": "finance@demo.local",
    "auditor": "auditor@demo.local",
}


class GuestIn(BaseModel):
    role: str = "analyst"
    workspace: str | None = "northwind-demo"  # the richest synthetic workspace; falls back to the first membership


@router.post("/auth/demo", summary="Demo only: sign in as a synthetic demo user without a password")
def demo_login(body: GuestIn, request: Request, response: Response) -> dict[str, Any]:
    settings = settings_of(request)
    if not settings.demo_mode:
        raise NotFound("route")
    email = GUEST_ROLES.get(body.role)
    if email is None:
        raise ServiceError("invalid_role", f"guest roles are {sorted(GUEST_ROLES)}")
    with scoped(settings.database_url) as s:
        user = s.scalar(select(m.User).where(m.User.email == email))
        if not user or user.disabled:
            raise ServiceError("demo_not_ready", "the demo is still being prepared; try again in a minute", status=503)
        user_id, name = user.id, user.display_name
    spaces = _workspaces(settings, user_id)
    if not spaces:
        raise ServiceError("demo_not_ready", "the demo is still being prepared; try again in a minute", status=503)
    return _start_session(request, response, settings, user_id, name, email, spaces, body.workspace, "auth.demo_login")


@router.post("/auth/logout")
def logout(response: Response, c: Ctx = Depends(ctx)) -> dict[str, str]:
    if c.auth_session is not None:
        with scoped(c.settings.database_url) as s:
            sess = s.get(m.AuthSession, c.auth_session.id)
            if sess:
                sess.revoked_at = clock.now()
        audit(c.session, c.actor, "auth.logout", "user", c.actor.user_id)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"status": "signed_out"}


@router.get("/auth/hints", summary="Public sign-in hints: whether this is a demo and whether it is hosted")
def hints(request: Request) -> dict[str, Any]:
    settings = settings_of(request)
    return {"demo": settings.demo_mode, "hosted": settings.is_hosted,
            "guest_roles": list(GUEST_ROLES) if settings.demo_mode else []}


@router.get("/auth/me")
def me(c: Ctx = Depends(ctx)) -> dict[str, Any]:
    tenant = c.session.get(m.Tenant, c.actor.tenant_id)
    spaces = _workspaces(c.settings, c.actor.user_id) if c.actor.user_id else []
    return {
        "user": {"id": c.user.id, "name": c.user.display_name, "email": c.user.email} if c.user else None,
        "key": c.actor.key_id, "workspace": {"id": tenant.id, "slug": tenant.slug, "name": tenant.name, "kind": tenant.kind,
                                             "industry": tenant.industry, "currency": tenant.reporting_currency,
                                             "timezone": tenant.timezone} if tenant else None,
        "roles": c.actor.roles, "permissions": sorted(c.actor.permissions), "workspaces": spaces,
        "demo_mode": c.settings.demo_mode,
    }


class SwitchIn(BaseModel):
    workspace: str


@router.post("/auth/switch")
def switch(body: SwitchIn, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    if c.auth_session is None or not c.actor.user_id:
        raise ServiceError("not_supported", "API keys are bound to one workspace")
    spaces = _workspaces(c.settings, c.actor.user_id)
    target = next((w for w in spaces if body.workspace in (w["id"], w["slug"])), None)
    if target is None:
        raise ServiceError("forbidden", "you are not a member of that workspace", status=403)
    with scoped(c.settings.database_url) as s:
        sess = s.get(m.AuthSession, c.auth_session.id)
        if sess:
            sess.tenant_id = target["id"]
    return {"workspace": target}


class WorkspaceIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    slug: str = Field(min_length=3, max_length=60)
    industry: str | None = None
    currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    timezone: str = "UTC"


@router.post("/workspaces", status_code=201)
def create_workspace(body: WorkspaceIn, request: Request, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    if not c.actor.user_id:
        raise ServiceError("forbidden", "workspaces are created by signed-in users", status=403)
    settings = settings_of(request)
    with scoped(settings.database_url, None, c.actor.user_id) as s:
        tenant = workspaces.create_workspace(s, name=body.name, slug=body.slug, industry=body.industry,
                                             currency=body.currency, timezone=body.timezone,
                                             owner_user_id=c.actor.user_id)
        return {"id": tenant.id, "slug": tenant.slug, "name": tenant.name, "kind": tenant.kind}


@router.get("/people", summary="Display names of this workspace's members, for showing who did what")
def people(c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    """Names only: no emails, roles or status, so any member can resolve ids shown in the UI."""
    rows = c.session.execute(select(m.User.id, m.User.display_name).join(
        m.Membership, m.Membership.user_id == m.User.id)).all()
    return {"items": [{"id": uid, "name": name} for uid, name in rows]}


@router.get("/admin/members")
def members(c: Ctx = Depends(require("admin.members"))) -> dict[str, Any]:
    rows = c.session.execute(select(m.Membership, m.User).join(m.User, m.User.id == m.Membership.user_id)).all()
    return {"items": [{"id": mem.id, "user_id": u.id, "name": u.display_name, "email": u.email, "roles": mem.roles,
                       "disabled": mem.disabled} for mem, u in rows], "roles": list(ROLES)}


class MemberIn(BaseModel):
    email: str
    display_name: str = "Invited member"
    roles: list[str]
    initial_password: str | None = Field(default=None, min_length=10, max_length=200)


@router.post("/admin/members", status_code=201)
def add_member(body: MemberIn, c: Ctx = Depends(require("admin.members"))) -> dict[str, Any]:
    email = body.email.strip().lower()
    user = c.session.scalar(select(m.User).where(m.User.email == email))
    if user is None:
        if not body.initial_password:
            raise ServiceError("password_required", "new users need an initial password (no email is sent)")
        user = m.User(id=new_id("usr"), email=email, display_name=body.display_name,
                      password_hash=hash_password(body.initial_password), created_at=clock.now())
        c.session.add(user)
        c.session.flush()
    mem = workspaces.add_member(c.session, c.actor.tenant_id, user.id, body.roles)
    audit(c.session, c.actor, "member.added", "membership", mem.id, roles=body.roles)
    return {"id": mem.id, "user_id": user.id, "roles": mem.roles}


class RolesIn(BaseModel):
    roles: list[str]
    disabled: bool = False


@router.put("/admin/members/{member_id}")
def update_member(member_id: str, body: RolesIn, c: Ctx = Depends(require("admin.members"))) -> dict[str, Any]:
    mem = c.session.get(m.Membership, member_id)
    if mem is None:
        raise NotFound("member")
    bad = [r for r in body.roles if r not in ROLES]
    if bad:
        raise ServiceError("invalid_role", f"unknown roles {bad}")
    if mem.user_id == c.actor.user_id and "org_admin" not in body.roles:
        admins = c.session.scalar(select(func.count()).select_from(m.Membership).where(
            m.Membership.roles.contains(["org_admin"]), m.Membership.disabled.is_(False)))
        if (admins or 0) <= 1:
            raise Conflict("last_admin", "a workspace must keep at least one admin")
    mem.roles, mem.disabled = body.roles, body.disabled
    audit(c.session, c.actor, "member.updated", "membership", mem.id, roles=body.roles, disabled=body.disabled)
    return {"id": mem.id, "roles": mem.roles, "disabled": mem.disabled}


class KeyIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    scopes: list[str]
    source_name: str | None = None
    expires_days: int | None = Field(default=90, ge=1, le=730)


@router.get("/admin/keys")
def list_keys(c: Ctx = Depends(require("admin.keys"))) -> dict[str, Any]:
    rows = c.session.scalars(select(m.ApiKey).where(m.ApiKey.tenant_id == c.actor.tenant_id).order_by(m.ApiKey.created_at.desc()))
    return {"items": [{"id": k.id, "name": k.name, "prefix": k.prefix, "scopes": k.scopes, "source": k.source_name,
                       "created_at": k.created_at, "expires_at": k.expires_at, "revoked_at": k.revoked_at,
                       "last_used_at": k.last_used_at} for k in rows]}


@router.post("/admin/keys", status_code=201)
def create_key(body: KeyIn, c: Ctx = Depends(require("admin.keys"))) -> dict[str, Any]:
    bad = [s for s in body.scopes if s not in {"events:write", "imports:write", "read"}]
    if bad or not body.scopes:
        raise ServiceError("invalid_scope", "scopes must be from events:write, imports:write, read")
    if body.source_name and not c.session.scalar(select(m.Source.id).where(m.Source.name == body.source_name)):
        raise ServiceError("unknown_source", "bind keys to a registered source")
    full, prefix, secret_hash = new_api_key()
    now = clock.now()
    key = m.ApiKey(id=new_id("key"), tenant_id=c.actor.tenant_id, prefix=prefix, key_hash=secret_hash, name=body.name,
                   scopes=body.scopes, source_name=body.source_name, created_by=c.actor.ref, created_at=now,
                   expires_at=now + timedelta(days=body.expires_days) if body.expires_days else None)
    c.session.add(key)
    audit(c.session, c.actor, "key.created", "api_key", key.id, scopes=body.scopes, source=body.source_name)
    return {"id": key.id, "prefix": prefix, "key": full, "note": "Store this key now; it is shown only once."}


@router.post("/admin/keys/{key_id}/revoke")
def revoke_key(key_id: str, c: Ctx = Depends(require("admin.keys"))) -> dict[str, Any]:
    key = c.session.scalar(select(m.ApiKey).where(m.ApiKey.id == key_id, m.ApiKey.tenant_id == c.actor.tenant_id))
    if key is None:
        raise NotFound("key")
    key.revoked_at = clock.now()
    audit(c.session, c.actor, "key.revoked", "api_key", key.id)
    return {"id": key.id, "revoked_at": key.revoked_at}


@router.get("/admin/settings")
def get_settings(c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    t = c.session.get(m.Tenant, c.actor.tenant_id)
    return {"name": t.name, "slug": t.slug, "industry": t.industry, "currency": t.reporting_currency,
            "timezone": t.timezone, "settings": t.settings}


class SettingsIn(BaseModel):
    retention_days: dict[str, int] | None = None
    model_budget_month: str | None = None
    llm_judge_opt_in: bool | None = None
    timezone: str | None = None


@router.put("/admin/settings")
def put_settings(body: SettingsIn, c: Ctx = Depends(require("admin.settings"))) -> dict[str, Any]:
    t = c.session.get(m.Tenant, c.actor.tenant_id)
    settings = dict(t.settings or {})
    if body.retention_days is not None:
        if any(v < 30 for v in body.retention_days.values()):
            raise ServiceError("invalid_retention", "retention must be at least 30 days")
        settings["retention_days"] = body.retention_days
    if body.model_budget_month is not None:
        settings["model_budget_month"] = body.model_budget_month
    if body.llm_judge_opt_in is not None:
        settings.setdefault("entitlements", {})["llm_judge"] = body.llm_judge_opt_in
    if body.timezone:
        t.timezone = body.timezone
    t.settings = settings
    audit(c.session, c.actor, "settings.updated", "tenant", t.id, changes=body.model_dump(exclude_none=True))
    return {"settings": t.settings, "timezone": t.timezone}


@router.get("/admin/audit")
def audit_log(limit: int = 100, action: str | None = None, c: Ctx = Depends(require("audit.view"))) -> dict[str, Any]:
    q = select(m.AuditRecord).order_by(m.AuditRecord.created_at.desc()).limit(min(max(limit, 1), 500))
    if action:
        q = q.where(m.AuditRecord.action.startswith(action))
    return {"items": [{"id": a.id, "at": a.created_at, "actor": a.actor_id, "actor_kind": a.actor_kind,
                       "action": a.action, "target_type": a.target_type, "target_id": a.target_id,
                       "detail": a.detail, "request_id": a.request_id} for a in c.session.scalars(q)]}


@router.get("/admin/usage")
def usage(c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    rows = c.session.execute(select(m.UsageMeter.period, m.UsageMeter.channel, func.count())
                             .group_by(m.UsageMeter.period, m.UsageMeter.channel).order_by(m.UsageMeter.period)).all()
    t = c.session.get(m.Tenant, c.actor.tenant_id)
    ent = (t.settings or {}).get("entitlements", {})
    sub = (t.settings or {}).get("subscription", {})
    periods: dict[str, dict[str, Any]] = {}
    for period, channel, n in rows:
        p = periods.setdefault(period, {"period": period, "billable_transactions": 0, "by_channel": {}})
        p["billable_transactions"] += n
        p["by_channel"][channel or "unknown"] = n
    return {"unit": "distinct eligible business transaction",
            "excludes": ["duplicate deliveries", "internal retries", "simulations", "replays", "reviewer actions"],
            "periods": list(periods.values()), "entitlements": ent, "subscription": sub,
            "collection_enabled": bool(sub.get("collection_enabled")),
            "note": "Subscription metering is separate from customer transaction economics. Collection is disabled."}
