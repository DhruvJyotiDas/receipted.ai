"""Workspace (tenant) provisioning and demo seeding.

A new workspace receives the shipped policy packs and rate cards as its baseline registry. Shipped packs are recorded
as releases authored and approved by ``system:pack-installer``; any later change goes through the normal
draft -> approval lifecycle with independent approval.
"""

from __future__ import annotations

import json
import re
import secrets
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from troi_policies.compiler import digest_of
from troi_policies.packs import layer_documents, rate_card_documents

from ..config import ROOT
from ..db import models as m
from ..ids import clock, new_id
from ..security import ROLES, hash_password
from .alerts import DEFAULT_RULES
from .common import Actor, Conflict, ServiceError, audit

INSTALLER = "system:pack-installer"
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,58}[a-z0-9]$")


def _ts(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def install_packs(session: Session, tenant_id: str) -> int:
    now = clock.now()
    n = 0
    for doc in layer_documents():
        content = {k: v for k, v in doc.items() if k not in {"id", "version", "kind", "valid_from", "valid_to"}}
        session.add(m.PolicyRelease(
            id=new_id("rel"), tenant_id=tenant_id, policy_id=doc["id"], version=doc["version"], kind=doc["kind"],
            scope=doc.get("scope") or {}, content=content, digest=digest_of(doc), status="active",
            valid_from=_ts(doc.get("valid_from")), valid_to=_ts(doc.get("valid_to")), author_id=INSTALLER,
            change_reason="Shipped pack baseline", monetary=True, approved_by=INSTALLER, approved_at=now,
            created_at=now, recorded_at=now,
        ))
        n += 1
    for doc in rate_card_documents():
        session.add(m.RateCardRow(
            id=new_id("rc"), tenant_id=tenant_id, card_id=doc["id"], version=str(doc["version"]),
            kind=doc.get("kind", "usage"), currency=doc["currency"], effective_from=_ts(doc["effective_from"]),
            effective_to=_ts(doc.get("effective_to")), scope=doc.get("scope", "tenant"), items=doc["items"],
            description=doc.get("description"), masked=bool(doc.get("masked")), digest=digest_of(doc),
            status="active", author_id=INSTALLER, approved_by=INSTALLER, recorded_at=now,
        ))
    for rule in DEFAULT_RULES:
        session.add(m.AlertRule(id=new_id("arl"), tenant_id=tenant_id, name=rule["name"], kind=rule["kind"],
                                params=rule["params"], enabled=True, created_at=now))
    return n


def create_workspace(session: Session, *, name: str, slug: str, industry: str | None, currency: str = "USD",
                     timezone: str = "UTC", kind: str = "standard", owner_user_id: str | None = None,
                     entitlements: dict[str, Any] | None = None) -> m.Tenant:
    if not SLUG.match(slug):
        raise ServiceError("invalid_slug", "slug must be 3-60 lowercase letters, digits or hyphens")
    if session.scalar(select(m.Tenant.id).where(m.Tenant.slug == slug)):
        raise Conflict("slug_taken", "a workspace with this slug already exists")
    tenant = m.Tenant(id=new_id("ten"), slug=slug, name=name, kind=kind, industry=industry,
                      reporting_currency=currency, timezone=timezone, status="active",
                      settings={"entitlements": entitlements or {"plan": "local_evaluation", "max_transactions_month": 100000,
                                                                 "llm_judge": False, "connectors": True},
                                "retention_days": {"evidence": 400, "postings": 3650},
                                "model_budget_month": "50.00", "subscription": {"collection_enabled": False,
                                                                               "price_per_1000_transactions": "0.00"}},
                      created_at=clock.now())
    session.add(tenant)
    session.flush()
    session.info["tenant_id"] = tenant.id
    from ..db.session import switch_tenant
    switch_tenant(session, tenant.id)
    if owner_user_id:
        session.add(m.Membership(id=new_id("mem"), tenant_id=tenant.id, user_id=owner_user_id, roles=["org_admin"],
                                 created_at=clock.now()))
    install_packs(session, tenant.id)
    audit(session, Actor(tenant.id, owner_user_id), "workspace.created", "tenant", tenant.id, name=name, kind=kind)
    return tenant


def ensure_user(session: Session, email: str, display_name: str, password: str) -> m.User:
    user = session.scalar(select(m.User).where(m.User.email == email))
    if user is None:
        user = m.User(id=new_id("usr"), email=email, display_name=display_name, password_hash=hash_password(password),
                      created_at=clock.now())
        session.add(user)
        session.flush()
    return user


def add_member(session: Session, tenant_id: str, user_id: str, roles: list[str]) -> m.Membership:
    bad = [r for r in roles if r not in ROLES]
    if bad:
        raise ServiceError("invalid_role", f"unknown roles {bad}")
    existing = session.scalar(select(m.Membership).where(m.Membership.user_id == user_id, m.Membership.tenant_id == tenant_id))
    if existing:
        existing.roles = sorted(set(existing.roles) | set(roles))
        return existing
    mem = m.Membership(id=new_id("mem"), tenant_id=tenant_id, user_id=user_id, roles=roles, created_at=clock.now())
    session.add(mem)
    return mem


def add_sources(session: Session, tenant_id: str, sources: list[dict[str, Any]]) -> None:
    for s in sources:
        if session.scalar(select(m.Source.id).where(m.Source.name == s["name"])):
            continue
        session.add(m.Source(id=new_id("src"), tenant_id=tenant_id, name=s["name"], kind=s.get("kind", "custom"),
                             description=s.get("description"), max_trust=s.get("max_trust", "reported"),
                             allowed_types=s.get("allowed_types"), aliases=s.get("aliases"),
                             default_task_type=s.get("default_task_type"), status="active",
                             connector=s.get("connector"), verification=s.get("verification", "fixture-tested"),
                             expected_interval_seconds=s.get("expected_interval_seconds"), healthy=True,
                             watermark=_ts(s.get("watermark")), created_at=clock.now()))


def add_pools(session: Session, tenant_id: str, pools: list[dict[str, Any]]) -> None:
    for p in pools:
        session.add(m.CostPoolRow(
            id=new_id("pool"), tenant_id=tenant_id, pool_ref=p["id"], version=int(p.get("version", 1)), name=p["name"],
            currency=p["currency"], total=Decimal(p["total"]), idle=Decimal(p.get("idle", "0")),
            excluded=Decimal(p.get("excluded", "0")), unassigned=Decimal(p.get("unassigned", "0")),
            driver=p.get("driver", "active_seconds"), fallback=p.get("fallback"),
            period_start=_ts(p["period_start"]), period_end=_ts(p["period_end"]), team=p.get("team"),
            invoice_ref=p.get("invoice_ref"), status="active", recorded_at=clock.now(),
        ))


DEMO_USERS = [
    ("admin@demo.local", "Demo Admin", ["org_admin"]),
    ("integrator@demo.local", "Demo Integrator", ["integrator"]),
    ("analyst@demo.local", "Demo Analyst", ["analyst"]),
    ("reviewer@demo.local", "Demo Reviewer", ["reviewer"]),
    ("author@demo.local", "Demo Policy Author", ["policy_author"]),
    ("finance@demo.local", "Demo Finance Approver", ["finance_approver"]),
    ("auditor@demo.local", "Demo Auditor", ["auditor"]),
]


def demo_password(explicit: str = "") -> str:
    """Demo password: explicit setting, else a random one stored in var/demo-credentials.txt (gitignored)."""
    if explicit:
        return explicit
    path = ROOT / "var" / "demo-credentials.txt"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("password="):
                return line.split("=", 1)[1]
    pw = "demo-" + secrets.token_urlsafe(12)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# Local demo credentials (synthetic workspaces only). Do not reuse elsewhere.", f"password={pw}"]
    lines += [f"user={email} roles={','.join(roles)}" for email, _, roles in DEMO_USERS]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return pw


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
