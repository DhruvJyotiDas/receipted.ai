"""Helpers that build the refund pilot workspace through the real services (no shortcuts into the ledger)."""

from __future__ import annotations

import json
import secrets
from typing import Any

from troi_core.db.session import scoped
from troi_core.security import permissions_for
from troi_core.services import ingest, workspaces
from troi_core.services.common import Actor
from troi_worker.main import drain

from tests.helpers import REFUND, read_jsonl


def make_workspace(app_url: str, *, with_refund_config: bool = True, industry: str = "ecommerce",
                   slug: str | None = None) -> str:
    config = json.loads((REFUND / "config.json").read_text(encoding="utf-8"))
    with scoped(app_url) as s:
        tenant = workspaces.create_workspace(s, name="Refund pilot (synthetic)", slug=slug or f"pilot-{secrets.token_hex(3)}",
                                             industry=industry, kind="pilot")
        if with_refund_config:
            workspaces.add_sources(s, tenant.id, config["sources"])
            workspaces.add_pools(s, tenant.id, config["cost_pools"])
        return tenant.id


def integrator(tenant_id: str) -> Actor:
    return Actor(tenant_id, user_id="usr_test_integrator", roles=["integrator"], permissions=permissions_for(["integrator"]))


def send(app_url: str, tenant_id: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    with scoped(app_url, tenant_id) as s:
        receipts = ingest.ingest(s, integrator(tenant_id), items)
    return [r.as_dict() for r in receipts]


def refund_events(with_reversal: bool = False) -> list[dict[str, Any]]:
    items = read_jsonl(REFUND / "events.jsonl")
    if with_reversal:
        items += read_jsonl(REFUND / "reversal.jsonl")
    return items


def settle(worker_url: str) -> int:
    return drain(worker_url)
