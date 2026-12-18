"""Tenant policy and rate registry backed by the database."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session
from troi_domain.pricing import RateCard, find_card
from troi_policies.compiler import CompiledPolicy, PolicyError, Scope, compile_layers, select_layers

from ..db.models import EffectivePolicy, PolicyRelease, RateCardRow, Tenant
from ..ids import clock, new_id

LIVE_STATUSES = ("active", "scheduled", "superseded")


def release_doc(r: PolicyRelease) -> dict[str, Any]:
    doc = dict(r.content)
    doc["id"], doc["version"], doc["kind"] = r.policy_id, r.version, r.kind
    doc["valid_from"] = r.valid_from.isoformat() if r.valid_from else None
    doc["valid_to"] = r.valid_to.isoformat() if r.valid_to else None
    if doc["valid_from"] is None:
        doc.pop("valid_from")
    if doc["valid_to"] is None:
        doc.pop("valid_to")
    return doc


def live_layers(session: Session) -> list[dict[str, Any]]:
    rows = session.scalars(select(PolicyRelease).where(PolicyRelease.status.in_(LIVE_STATUSES)))
    return [release_doc(r) for r in rows]


def rate_cards(session: Session) -> list[RateCard]:
    rows = session.scalars(select(RateCardRow).where(RateCardRow.status.in_(("active", "superseded"))))
    return [RateCard(id=r.card_id, version=r.version, currency=r.currency, effective_from=r.effective_from,
                     effective_to=r.effective_to, items=r.items, scope=r.scope, digest=r.digest) for r in rows]


def labour_lookup(cards: list[RateCard], currency: str):
    def rate_for(role: str, at: datetime) -> tuple[Decimal, str] | None:
        card = find_card(cards, f"role:{role}", at, currency)
        if card is None:
            return None
        return Decimal(card.items[f"role:{role}"]["price"]), f"{card.id}@{card.version}"
    return rate_for


class PolicyResolver:
    """Compiles and caches effective policies for one evaluation pass."""

    def __init__(self, session: Session, tenant: Tenant, layers: list[dict[str, Any]] | None = None,
                 cards: list[RateCard] | None = None):
        self.session = session
        self.tenant = tenant
        self.layers = layers if layers is not None else live_layers(session)
        self.cards = cards if cards is not None else rate_cards(session)
        self._cache: dict[tuple[Any, ...], CompiledPolicy] = {}

    def compile(self, task_type: str, channel: str | None, at: datetime) -> CompiledPolicy:
        scope = Scope(task_type=task_type, channel=channel, industry=self.tenant.industry, tenant=self.tenant.id)
        key = (scope, at)
        if key not in self._cache:
            chosen = select_layers(self.layers, scope, at)
            roles = {k.split(":", 1)[1] for c in self.cards for k in c.items if k.startswith("role:")}
            self._cache[key] = compile_layers(chosen, rate_card_ids={c.id for c in self.cards}, labour_roles=roles)
        return self._cache[key]

    def pin(self, compiled: CompiledPolicy) -> None:
        self.session.execute(insert(EffectivePolicy).values(
            id=new_id("eff"), tenant_id=self.tenant.id, digest=compiled.digest, policy_id=compiled.content["id"],
            layers=compiled.layers, content=compiled.content, compiled_at=clock.now(),
        ).on_conflict_do_nothing(index_elements=["tenant_id", "digest"]))

    def pinned(self, digest: str) -> dict[str, Any] | None:
        row = self.session.scalar(select(EffectivePolicy).where(EffectivePolicy.digest == digest))
        return row.content if row else None


__all__ = ["PolicyResolver", "PolicyError", "live_layers", "rate_cards", "labour_lookup", "release_doc"]
