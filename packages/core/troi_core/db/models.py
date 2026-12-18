"""PostgreSQL schema.

Every tenant-scoped table carries ``tenant_id`` and a unique ``(tenant_id, id)`` key; foreign keys between tenant
tables are composite so a row can never reference another tenant's row. Row-level security policies (see the
migration) additionally restrict the runtime roles to ``current_setting('app.tenant_id')``.
Money is NUMERIC(28, 10); amounts are exchanged as decimal strings at the API.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

MONEY = Numeric(28, 10)
TS = DateTime(timezone=True)


class Base(DeclarativeBase):
    pass


def tenant_fk(cols: list[str], table: str, ondelete: str | None = None) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(["tenant_id", *cols], [f"{table}.tenant_id", f"{table}.id"], ondelete=ondelete)


TENANT_TABLES: list[str] = []


def tenant_table(cls: type) -> type:
    TENANT_TABLES.append(cls.__tablename__)  # type: ignore[attr-defined]
    return cls


# ---------------------------------------------------------------------------------------------------- global tables
class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    slug: Mapped[str] = mapped_column(String(60), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(20), default="standard")  # standard | demo | pilot
    industry: Mapped[str | None] = mapped_column(String(40))
    reporting_currency: Mapped[str] = mapped_column(String(3), default="USD")
    timezone: Mapped[str] = mapped_column(String(60), default="UTC")
    status: Mapped[str] = mapped_column(String(20), default="active")
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(TS)


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    email: Mapped[str] = mapped_column(String(200), unique=True)
    display_name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(Text)
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(TS)


class AuthSession(Base):
    """Opaque server-side sessions; only a SHA-256 hash of the token is stored."""

    __tablename__ = "auth_sessions"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    csrf_hash: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    tenant_id: Mapped[str | None] = mapped_column(ForeignKey("tenants.id"))
    created_at: Mapped[datetime] = mapped_column(TS)
    expires_at: Mapped[datetime] = mapped_column(TS)
    revoked_at: Mapped[datetime | None] = mapped_column(TS)
    user_agent: Mapped[str | None] = mapped_column(String(200))


class ApiKey(Base):
    """Scoped service credentials. Looked up by public prefix; secret part stored as a hash."""

    __tablename__ = "api_keys"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    prefix: Mapped[str] = mapped_column(String(24), unique=True)
    key_hash: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(120))
    scopes: Mapped[list[str]] = mapped_column(JSONB, default=list)
    source_name: Mapped[str | None] = mapped_column(String(200))
    created_by: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(TS)
    expires_at: Mapped[datetime | None] = mapped_column(TS)
    revoked_at: Mapped[datetime | None] = mapped_column(TS)
    last_used_at: Mapped[datetime | None] = mapped_column(TS)


# ---------------------------------------------------------------------------------------------------- tenant tables
class TenantMixin:
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    id: Mapped[str] = mapped_column(String(40), primary_key=True)


@tenant_table
class Membership(TenantMixin, Base):
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), UniqueConstraint("tenant_id", "user_id"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    roles: Mapped[list[str]] = mapped_column(JSONB, default=list)
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class Source(TenantMixin, Base):
    __tablename__ = "sources"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), UniqueConstraint("tenant_id", "name"))
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(40))
    description: Mapped[str | None] = mapped_column(Text)
    max_trust: Mapped[str] = mapped_column(String(20), default="reported")
    allowed_types: Mapped[list[str] | None] = mapped_column(JSONB)
    aliases: Mapped[dict[str, str] | None] = mapped_column(JSONB)
    default_task_type: Mapped[str | None] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | paused | disconnected
    connector: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # adapter + non-secret config
    secret_ref: Mapped[str | None] = mapped_column(String(200))  # reference into the secret store, never the secret
    verification: Mapped[str] = mapped_column(String(30), default="fixture-tested")
    watermark: Mapped[datetime | None] = mapped_column(TS)  # complete-through time
    healthy: Mapped[bool] = mapped_column(Boolean, default=True)
    health_note: Mapped[str | None] = mapped_column(Text)
    expected_interval_seconds: Mapped[int | None] = mapped_column(Integer)
    last_event_at: Mapped[datetime | None] = mapped_column(TS)
    cursor: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class ImportJob(TenantMixin, Base):
    __tablename__ = "import_jobs"
    __table_args__ = (UniqueConstraint("tenant_id", "id"),)
    source_name: Mapped[str] = mapped_column(String(200))
    filename: Mapped[str] = mapped_column(String(255))
    format: Mapped[str] = mapped_column(String(10))
    checksum: Mapped[str] = mapped_column(String(80))
    size_bytes: Mapped[int] = mapped_column(Integer)
    object_key: Mapped[str] = mapped_column(String(300))
    mapping: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    dry_run: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="queued")
    expected_count: Mapped[int | None] = mapped_column(Integer)
    total_rows: Mapped[int] = mapped_column(Integer, default=0)
    accepted: Mapped[int] = mapped_column(Integer, default=0)
    duplicate: Mapped[int] = mapped_column(Integer, default=0)
    conflict: Mapped[int] = mapped_column(Integer, default=0)
    rejected: Mapped[int] = mapped_column(Integer, default=0)
    cursor: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    rejected_key: Mapped[str | None] = mapped_column(String(300))
    created_by: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(TS)
    finished_at: Mapped[datetime | None] = mapped_column(TS)


@tenant_table
class Journey(TenantMixin, Base):
    __tablename__ = "journeys"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), UniqueConstraint("tenant_id", "external_ref"))
    external_ref: Mapped[str] = mapped_column(String(200))
    objective: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="open")
    opened_at: Mapped[datetime] = mapped_column(TS)
    closed_at: Mapped[datetime | None] = mapped_column(TS)
    origin_channel: Mapped[str | None] = mapped_column(String(60))
    evidence_revision: Mapped[int] = mapped_column(Integer, default=0)
    evaluated_revision: Mapped[int] = mapped_column(Integer, default=0)
    last_evaluated_at: Mapped[datetime | None] = mapped_column(TS)


@tenant_table
class Transaction(TenantMixin, Base):
    __tablename__ = "transactions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "external_ref"),
        tenant_fk(["journey_id"], "journeys"),
        Index("ix_tx_dims", "tenant_id", "channel", "team", "task_type"),
        Index("ix_tx_started", "tenant_id", "started_at"),
    )
    external_ref: Mapped[str] = mapped_column(String(200))
    journey_id: Mapped[str] = mapped_column(String(40))
    task_type: Mapped[str] = mapped_column(String(60))
    channel: Mapped[str | None] = mapped_column(String(60))
    team: Mapped[str | None] = mapped_column(String(60))
    started_at: Mapped[datetime] = mapped_column(TS)
    ended_at: Mapped[datetime | None] = mapped_column(TS)
    end_reason: Mapped[str | None] = mapped_column(String(40))
    actor_types: Mapped[list[str]] = mapped_column(JSONB, default=list)
    pinned_release: Mapped[str | None] = mapped_column(String(300))
    pinned_digest: Mapped[str | None] = mapped_column(String(80))
    state: Mapped[str] = mapped_column(String(20), default="open")
    label: Mapped[str | None] = mapped_column(String(40))
    release_label: Mapped[str | None] = mapped_column(String(120))  # model/agent release that handled it
    created_at: Mapped[datetime] = mapped_column(TS)
    updated_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class Attempt(TenantMixin, Base):
    __tablename__ = "attempts"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), UniqueConstraint("tenant_id", "transaction_id", "external_ref"),
                      tenant_fk(["transaction_id"], "transactions"))
    transaction_id: Mapped[str] = mapped_column(String(40))
    external_ref: Mapped[str] = mapped_column(String(200))
    started_at: Mapped[datetime] = mapped_column(TS)
    retries: Mapped[int] = mapped_column(Integer, default=0)


@tenant_table
class Event(TenantMixin, Base):
    __tablename__ = "events"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "source_name", "source_event_id", name="uq_event_identity"),
        tenant_fk(["journey_id"], "journeys"),
        tenant_fk(["transaction_id"], "transactions"),
        Index("ix_events_journey", "tenant_id", "journey_id"),
        Index("ix_events_tx", "tenant_id", "transaction_id"),
        Index("ix_events_type_time", "tenant_id", "type", "occurred_at"),
    )
    source_name: Mapped[str] = mapped_column(String(200))
    source_event_id: Mapped[str] = mapped_column(String(200))
    type: Mapped[str] = mapped_column(String(120))
    schema_version: Mapped[int] = mapped_column(Integer, default=1)
    occurred_at: Mapped[datetime] = mapped_column(TS)
    received_at: Mapped[datetime] = mapped_column(TS)
    sequence: Mapped[int | None] = mapped_column(Integer)
    subject: Mapped[str | None] = mapped_column(String(200))
    journey_ref: Mapped[str | None] = mapped_column(String(200))
    transaction_ref: Mapped[str | None] = mapped_column(String(200))
    journey_id: Mapped[str | None] = mapped_column(String(40))
    transaction_id: Mapped[str | None] = mapped_column(String(40))
    attempt_ref: Mapped[str | None] = mapped_column(String(200))
    trace_ref: Mapped[str | None] = mapped_column(String(200))
    actor_type: Mapped[str | None] = mapped_column(String(20))
    actor_ref: Mapped[str | None] = mapped_column(String(200))
    actor_role: Mapped[str | None] = mapped_column(String(60))
    channel: Mapped[str | None] = mapped_column(String(60))
    team: Mapped[str | None] = mapped_column(String(60))
    trust: Mapped[str] = mapped_column(String(20))
    final: Mapped[bool] = mapped_column(Boolean, default=False)
    digest: Mapped[str] = mapped_column(String(80))
    idempotency_key: Mapped[str | None] = mapped_column(String(200))
    objects: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    evidence_uri: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), default="accepted")  # accepted | unlinked | quarantined
    status_reason: Mapped[str | None] = mapped_column(Text)
    redacted: Mapped[bool] = mapped_column(Boolean, default=False)
    import_job_id: Mapped[str | None] = mapped_column(String(40))
    receipt_id: Mapped[str] = mapped_column(String(40))


@tenant_table
class BusinessObject(TenantMixin, Base):
    """Verified object -> journey index used for linking evidence that carries only business IDs."""

    __tablename__ = "business_objects"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), UniqueConstraint("tenant_id", "type", "external_id"),
                      tenant_fk(["journey_id"], "journeys"))
    type: Mapped[str] = mapped_column(String(60))
    external_id: Mapped[str] = mapped_column(String(200))
    journey_id: Mapped[str] = mapped_column(String(40))
    basis: Mapped[str] = mapped_column(String(20), default="explicit")  # explicit | verified
    first_event_id: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class Link(TenantMixin, Base):
    """Typed many-to-many relations (concerns, pays, corrects, supersedes, ...). Navigation only, never money."""

    __tablename__ = "links"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), Index("ix_links_from", "tenant_id", "from_type", "from_id"))
    from_type: Mapped[str] = mapped_column(String(40))
    from_id: Mapped[str] = mapped_column(String(200))
    relation: Mapped[str] = mapped_column(String(40))
    to_type: Mapped[str] = mapped_column(String(40))
    to_id: Mapped[str] = mapped_column(String(200))
    basis: Mapped[str] = mapped_column(String(20), default="explicit")  # explicit | verified | candidate | manual
    confidence: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | pending_review | rejected
    created_by: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class EvaluationRun(TenantMixin, Base):
    __tablename__ = "evaluation_runs"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), tenant_fk(["journey_id"], "journeys"))
    journey_id: Mapped[str] = mapped_column(String(40))
    evidence_revision: Mapped[int] = mapped_column(Integer)
    evidence_digest: Mapped[str] = mapped_column(String(80))
    manifest: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(20))  # applied | stale_discarded | failed
    warnings: Mapped[list[str]] = mapped_column(JSONB, default=list)
    postings_created: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class Decision(TenantMixin, Base):
    __tablename__ = "decisions"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), UniqueConstraint("tenant_id", "transaction_id", "revision"),
                      tenant_fk(["transaction_id"], "transactions"), Index("ix_decisions_recorded", "tenant_id", "recorded_at"))
    transaction_id: Mapped[str] = mapped_column(String(40))
    revision: Mapped[int] = mapped_column(Integer)
    label: Mapped[str | None] = mapped_column(String(40))
    state: Mapped[str] = mapped_column(String(20))
    chosen_rule: Mapped[str | None] = mapped_column(String(80))
    matched_rules: Mapped[list[str]] = mapped_column(JSONB, default=list)
    flags: Mapped[list[str]] = mapped_column(JSONB, default=list)
    reason: Mapped[str] = mapped_column(Text, default="")
    evidence_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)
    confidence_basis: Mapped[str] = mapped_column(String(30))
    policy_release: Mapped[str] = mapped_column(String(300))
    policy_digest: Mapped[str] = mapped_column(String(80))
    method: Mapped[str] = mapped_column(String(40), default="rules")
    pending_reason: Mapped[str | None] = mapped_column(Text)
    owner: Mapped[str | None] = mapped_column(String(120))
    next_check: Mapped[str | None] = mapped_column(String(40))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # facts, costs, effects, valuations
    complete_views: Mapped[list[str]] = mapped_column(JSONB, default=list)
    handling_cost: Mapped[Decimal | None] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(String(3))
    evaluation_run_id: Mapped[str] = mapped_column(String(40))
    recorded_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class Posting(TenantMixin, Base):
    """Append-only (UPDATE/DELETE blocked by trigger)."""

    __tablename__ = "postings"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "economic_key", "revision", name="uq_posting_revision"),
        tenant_fk(["transaction_id"], "transactions"),
        tenant_fk(["journey_id"], "journeys"),
        Index("ix_postings_tx", "tenant_id", "transaction_id"),
        Index("ix_postings_recorded", "tenant_id", "recorded_at"),
    )
    economic_key: Mapped[str] = mapped_column(String(300))
    revision: Mapped[int] = mapped_column(Integer)
    entry_type: Mapped[str] = mapped_column(String(20))
    transaction_id: Mapped[str] = mapped_column(String(40))
    journey_id: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(10))
    cost_type: Mapped[str | None] = mapped_column(String(20))
    basis: Mapped[str] = mapped_column(String(20))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(String(3))
    effective_at: Mapped[datetime] = mapped_column(TS)
    recorded_at: Mapped[datetime] = mapped_column(TS)
    posting_period: Mapped[str] = mapped_column(String(7))
    reverses_id: Mapped[str | None] = mapped_column(String(40))
    cause: Mapped[str] = mapped_column(String(200))
    reason: Mapped[str] = mapped_column(Text, default="")
    evidence_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)
    description: Mapped[str] = mapped_column(Text, default="")


@tenant_table
class LedgerHead(TenantMixin, Base):
    """One row per economic key: the owner and latest revision. Prevents two journeys owning one charge."""

    __tablename__ = "ledger_heads"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), UniqueConstraint("tenant_id", "economic_key", name="uq_ledger_head"))
    economic_key: Mapped[str] = mapped_column(String(300))
    journey_id: Mapped[str] = mapped_column(String(40))
    transaction_id: Mapped[str] = mapped_column(String(40))
    revision: Mapped[int] = mapped_column(Integer)
    active_amount: Mapped[Decimal] = mapped_column(MONEY)


@tenant_table
class PolicyRelease(TenantMixin, Base):
    __tablename__ = "policy_releases"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), UniqueConstraint("tenant_id", "policy_id", "version"))
    policy_id: Mapped[str] = mapped_column(String(100))
    version: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(20))
    scope: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    digest: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(30))  # draft|validated|pending_approval|approved|scheduled|active|superseded|rejected
    valid_from: Mapped[datetime | None] = mapped_column(TS)
    valid_to: Mapped[datetime | None] = mapped_column(TS)
    author_id: Mapped[str | None] = mapped_column(String(40))
    change_reason: Mapped[str] = mapped_column(Text, default="")
    monetary: Mapped[bool] = mapped_column(Boolean, default=False)
    approved_by: Mapped[str | None] = mapped_column(String(40))
    approved_at: Mapped[datetime | None] = mapped_column(TS)
    fixtures_result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    impact: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    based_on: Mapped[str | None] = mapped_column(String(40))
    rollback_of: Mapped[str | None] = mapped_column(String(40))
    lock_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(TS)
    recorded_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class EffectivePolicy(TenantMixin, Base):
    """Immutable compiled policy, addressed by digest. Transactions pin one at task start."""

    __tablename__ = "effective_policies"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), UniqueConstraint("tenant_id", "digest"))
    digest: Mapped[str] = mapped_column(String(80))
    policy_id: Mapped[str] = mapped_column(String(300))
    layers: Mapped[list[str]] = mapped_column(JSONB, default=list)
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    compiled_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class RateCardRow(TenantMixin, Base):
    __tablename__ = "rate_cards"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), UniqueConstraint("tenant_id", "card_id", "version"))
    card_id: Mapped[str] = mapped_column(String(100))
    version: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(20), default="usage")  # usage | labour
    currency: Mapped[str] = mapped_column(String(3))
    effective_from: Mapped[datetime] = mapped_column(TS)
    effective_to: Mapped[datetime | None] = mapped_column(TS)
    scope: Mapped[str] = mapped_column(String(60), default="tenant")
    items: Mapped[dict[str, Any]] = mapped_column(JSONB)
    description: Mapped[str | None] = mapped_column(Text)
    masked: Mapped[bool] = mapped_column(Boolean, default=False)
    digest: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(20), default="active")
    author_id: Mapped[str | None] = mapped_column(String(40))
    approved_by: Mapped[str | None] = mapped_column(String(40))
    recorded_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class FxRate(TenantMixin, Base):
    __tablename__ = "fx_rates"
    __table_args__ = (UniqueConstraint("tenant_id", "id"),)
    base: Mapped[str] = mapped_column(String(3))
    quote: Mapped[str] = mapped_column(String(3))
    rate: Mapped[Decimal] = mapped_column(Numeric(28, 12))
    as_of: Mapped[datetime] = mapped_column(TS)
    source: Mapped[str] = mapped_column(String(120))
    approved_by: Mapped[str | None] = mapped_column(String(40))
    recorded_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class CostPoolRow(TenantMixin, Base):
    __tablename__ = "cost_pools"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), UniqueConstraint("tenant_id", "pool_ref", "version"))
    pool_ref: Mapped[str] = mapped_column(String(120))
    version: Mapped[int] = mapped_column(Integer, default=1)
    name: Mapped[str] = mapped_column(String(200))
    currency: Mapped[str] = mapped_column(String(3))
    total: Mapped[Decimal] = mapped_column(MONEY)
    idle: Mapped[Decimal] = mapped_column(MONEY, default=Decimal(0))
    excluded: Mapped[Decimal] = mapped_column(MONEY, default=Decimal(0))
    unassigned: Mapped[Decimal] = mapped_column(MONEY, default=Decimal(0))
    driver: Mapped[str] = mapped_column(String(40))
    fallback: Mapped[str | None] = mapped_column(String(20))
    period_start: Mapped[datetime] = mapped_column(TS)
    period_end: Mapped[datetime] = mapped_column(TS)
    team: Mapped[str | None] = mapped_column(String(60))
    invoice_ref: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | superseded
    recorded_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class AllocationRun(TenantMixin, Base):
    __tablename__ = "allocation_runs"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), tenant_fk(["pool_id"], "cost_pools"))
    pool_id: Mapped[str] = mapped_column(String(40))
    method: Mapped[str] = mapped_column(String(30))
    distributable: Mapped[Decimal] = mapped_column(MONEY)
    allocated_total: Mapped[Decimal] = mapped_column(MONEY)
    unassigned: Mapped[Decimal] = mapped_column(MONEY)
    idle: Mapped[Decimal] = mapped_column(MONEY)
    excluded: Mapped[Decimal] = mapped_column(MONEY)
    measured_coverage: Mapped[Decimal] = mapped_column(MONEY)
    inputs_digest: Mapped[str] = mapped_column(String(80))
    lines: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # transaction external_ref -> amount, weight
    notes: Mapped[list[str]] = mapped_column(JSONB, default=list)
    current: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class Review(TenantMixin, Base):
    __tablename__ = "reviews"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), tenant_fk(["transaction_id"], "transactions"),
                      Index("ix_reviews_status", "tenant_id", "status"))
    transaction_id: Mapped[str | None] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(30))  # conflict|dispute|audit|exposure|unmatched|link|duplicate_effect
    status: Mapped[str] = mapped_column(String(30), default="open")
    reason: Mapped[str] = mapped_column(Text)
    exposure: Mapped[Decimal | None] = mapped_column(MONEY)
    currency: Mapped[str | None] = mapped_column(String(3))
    assignee_id: Mapped[str | None] = mapped_column(String(40))
    created_by: Mapped[str | None] = mapped_column(String(40))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    due_at: Mapped[datetime | None] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS)
    resolved_at: Mapped[datetime | None] = mapped_column(TS)
    lock_version: Mapped[int] = mapped_column(Integer, default=1)


@tenant_table
class ReviewDecision(TenantMixin, Base):
    __tablename__ = "review_decisions"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), tenant_fk(["review_id"], "reviews"))
    review_id: Mapped[str] = mapped_column(String(40))
    reviewer_id: Mapped[str] = mapped_column(String(40))
    action: Mapped[str] = mapped_column(String(30))  # adjudicate|defer|request_evidence|dismiss|assign|approve|reject
    label: Mapped[str | None] = mapped_column(String(40))
    reason_code: Mapped[str | None] = mapped_column(String(60))
    comment: Mapped[str] = mapped_column(Text, default="")
    evidence_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(String(30), default="final")  # final | awaiting_second_approval | rejected
    approved_by: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class Adjudication(TenantMixin, Base):
    __tablename__ = "adjudications"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), tenant_fk(["transaction_id"], "transactions"))
    transaction_id: Mapped[str] = mapped_column(String(40))
    label: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str] = mapped_column(Text)
    review_id: Mapped[str | None] = mapped_column(String(40))
    decided_by: Mapped[str] = mapped_column(String(40))
    approved_by: Mapped[str | None] = mapped_column(String(40))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class Snapshot(TenantMixin, Base):
    """A published, reproducible statement or report."""

    __tablename__ = "snapshots"
    __table_args__ = (UniqueConstraint("tenant_id", "id"),)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(30), default="statement")
    cutoff: Mapped[datetime] = mapped_column(TS)
    filters: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    timezone: Mapped[str] = mapped_column(String(60), default="UTC")
    manifest: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    totals: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    digest: Mapped[str] = mapped_column(String(80))
    created_by: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class Scenario(TenantMixin, Base):
    __tablename__ = "scenarios"
    __table_args__ = (UniqueConstraint("tenant_id", "id"),)
    name: Mapped[str] = mapped_column(String(200))
    base_snapshot_id: Mapped[str | None] = mapped_column(String(40))
    overrides: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    created_by: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class Experiment(TenantMixin, Base):
    __tablename__ = "experiments"
    __table_args__ = (UniqueConstraint("tenant_id", "id"),)
    name: Mapped[str] = mapped_column(String(200))
    hypothesis: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft | running | analysing | decided
    design: Mapped[str] = mapped_column(String(30), default="randomized")  # randomized | observational | repricing
    eligibility: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    variants: Mapped[list[str]] = mapped_column(JSONB, default=list)
    guardrails: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    maturity_days: Mapped[int] = mapped_column(Integer, default=7)
    decision: Mapped[str | None] = mapped_column(Text)
    linked_release: Mapped[str | None] = mapped_column(String(120))
    created_by: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class ExperimentAssignment(TenantMixin, Base):
    __tablename__ = "experiment_assignments"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), UniqueConstraint("tenant_id", "experiment_id", "journey_ref"),
                      tenant_fk(["experiment_id"], "experiments"))
    experiment_id: Mapped[str] = mapped_column(String(40))
    journey_ref: Mapped[str] = mapped_column(String(200))
    variant: Mapped[str] = mapped_column(String(60))
    exposed: Mapped[bool] = mapped_column(Boolean, default=True)
    assigned_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class AlertRule(TenantMixin, Base):
    __tablename__ = "alert_rules"
    __table_args__ = (UniqueConstraint("tenant_id", "id"),)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(40))  # source_lag | review_backlog | reconciliation_gap | loss_spike | model_budget
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    owner_id: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class Alert(TenantMixin, Base):
    __tablename__ = "alerts"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), UniqueConstraint("tenant_id", "dedupe_key"))
    rule_id: Mapped[str | None] = mapped_column(String(40))
    dedupe_key: Mapped[str] = mapped_column(String(200))
    severity: Mapped[str] = mapped_column(String(10), default="warning")
    title: Mapped[str] = mapped_column(String(300))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | acknowledged | resolved
    owner_id: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(TS)
    acknowledged_at: Mapped[datetime | None] = mapped_column(TS)
    resolved_at: Mapped[datetime | None] = mapped_column(TS)


@tenant_table
class Investigation(TenantMixin, Base):
    __tablename__ = "investigations"
    __table_args__ = (UniqueConstraint("tenant_id", "id"),)
    category: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(300))
    owner_id: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="open")
    notes: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    follow_up_at: Mapped[datetime | None] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class Reconciliation(TenantMixin, Base):
    __tablename__ = "reconciliations"
    __table_args__ = (UniqueConstraint("tenant_id", "id"),)
    kind: Mapped[str] = mapped_column(String(30))  # invoice | pool | source_count
    period: Mapped[str] = mapped_column(String(20))
    reference: Mapped[str] = mapped_column(String(200))
    source_total: Mapped[Decimal] = mapped_column(MONEY)
    ledger_total: Mapped[Decimal] = mapped_column(MONEY)
    difference: Mapped[Decimal] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[str] = mapped_column(String(20))  # matched | difference
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_by: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class Export(TenantMixin, Base):
    __tablename__ = "exports"
    __table_args__ = (UniqueConstraint("tenant_id", "id"),)
    kind: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    object_key: Mapped[str | None] = mapped_column(String(300))
    sha256: Mapped[str | None] = mapped_column(String(80))
    row_count: Mapped[int | None] = mapped_column(Integer)
    redacted: Mapped[bool] = mapped_column(Boolean, default=True)
    expires_at: Mapped[datetime | None] = mapped_column(TS)
    created_by: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class ModelRun(TenantMixin, Base):
    """Stored semantic/judge outputs for replay. Re-running a model creates a new row and a new decision."""

    __tablename__ = "model_runs"
    __table_args__ = (UniqueConstraint("tenant_id", "id"),)
    transaction_id: Mapped[str | None] = mapped_column(String(40))
    method: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(120))
    prompt_version: Mapped[str | None] = mapped_column(String(40))
    input_digest: Mapped[str] = mapped_column(String(80))
    output: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    valid: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text)
    raw_score: Mapped[Decimal | None] = mapped_column(Numeric(10, 6))
    calibrated: Mapped[Decimal | None] = mapped_column(Numeric(10, 6))
    cost: Mapped[Decimal | None] = mapped_column(MONEY)
    created_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class UsageMeter(TenantMixin, Base):
    """Subscription meter: one row per distinct eligible business transaction. Separate from customer economics."""

    __tablename__ = "usage_meter"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), UniqueConstraint("tenant_id", "transaction_ref"))
    transaction_ref: Mapped[str] = mapped_column(String(200))
    period: Mapped[str] = mapped_column(String(7))
    channel: Mapped[str | None] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class AuditRecord(TenantMixin, Base):
    """Append-only (UPDATE/DELETE blocked by trigger)."""

    __tablename__ = "audit_log"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), Index("ix_audit_time", "tenant_id", "created_at"))
    actor_id: Mapped[str | None] = mapped_column(String(40))
    actor_kind: Mapped[str] = mapped_column(String(20))
    action: Mapped[str] = mapped_column(String(80))
    target_type: Mapped[str | None] = mapped_column(String(40))
    target_id: Mapped[str | None] = mapped_column(String(200))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    request_id: Mapped[str | None] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(TS)


@tenant_table
class Job(TenantMixin, Base):
    """Transactional outbox / work queue. Workers claim with FOR UPDATE SKIP LOCKED and a lease."""

    __tablename__ = "jobs"
    __table_args__ = (UniqueConstraint("tenant_id", "id"), Index("ix_jobs_ready", "status", "run_after"),
                      Index("uq_jobs_pending_dedupe", "tenant_id", "dedupe_key", unique=True,
                            postgresql_where="status in ('queued','running') and dedupe_key is not null"))
    kind: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    dedupe_key: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued|running|done|dead
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5)
    run_after: Mapped[datetime] = mapped_column(TS)
    lease_until: Mapped[datetime | None] = mapped_column(TS)
    locked_by: Mapped[str | None] = mapped_column(String(80))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TS)
    updated_at: Mapped[datetime] = mapped_column(TS)

