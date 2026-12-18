"""Advisory semantic review through the real database and worker: stored runs, blind audits, no financial effect."""

from __future__ import annotations

import dataclasses
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from troi_core.config import get_settings
from troi_core.db import models as m
from troi_core.db.session import scoped
from troi_core.services import semantic
from troi_core.services.evaluation import _open_review
from troi_domain.semantic import LLMJudge

from tests.integration.pilot import make_workspace, refund_events, send, settle

pytestmark = pytest.mark.db


def _snapshot(s):
    return (sorted(s.execute(select(m.Transaction.external_ref, m.Transaction.label, m.Transaction.state)).all()),
            s.scalar(select(func.count()).select_from(m.Posting)),
            s.scalar(select(func.count()).select_from(m.Decision)))


def test_semantic_review_is_stored_advisory_and_blind_for_audits(app_url, worker_url):
    tenant = make_workspace(app_url)
    send(app_url, tenant, refund_events())
    settle(worker_url)
    with scoped(app_url, tenant) as s:
        tx = s.scalar(select(m.Transaction).where(m.Transaction.channel == "chat").limit(1)) or \
            s.scalar(select(m.Transaction).limit(1))
        tx_id = tx.id
        before = _snapshot(s)
        _open_review(s, tenant, tx, "unmatched", "ended without qualifying evidence")
        _open_review(s, tenant, tx, "audit", "random audit sample")
        assert s.scalar(select(func.count()).select_from(m.Job).where(m.Job.kind == "semantic_review",
                                                                      m.Job.status == "queued")) == 1
    settle(worker_url)

    with scoped(app_url, tenant) as s:
        runs = list(s.scalars(select(m.ModelRun).where(m.ModelRun.transaction_id == tx_id)))
        assert len(runs) == 1 and runs[0].method == "local_semantic" and runs[0].valid
        assert runs[0].input_digest.startswith("sha256:") and runs[0].cost is None
        by_kind = {r.kind: r for r in s.scalars(select(m.Review).where(m.Review.transaction_id == tx_id))}
        sem = by_kind["unmatched"].detail["semantic"]
        assert sem["advisory"] is True and sem["model_run"] == runs[0].id
        assert sem["status"] in ("ok", "abstained") and sem["escalation"]
        if sem["suggested_label"]:
            assert set(sem["evidence_ids"]) <= {e.id for e in s.scalars(select(m.Event))}
        assert "semantic" not in (by_kind["audit"].detail or {})  # audits stay blind
        assert _snapshot(s) == before  # no label, decision or posting changed
        assert s.scalar(select(func.count()).select_from(m.AuditRecord)
                        .where(m.AuditRecord.action == "semantic.reviewed")) == 1

    # A rerun is a new stored run; the earlier one is kept for replay.
    with scoped(app_url, tenant) as s:
        semantic.review_transaction(s, tenant, tx_id)
    with scoped(app_url, tenant) as s:
        ids = [r.id for r in s.scalars(select(m.ModelRun).where(m.ModelRun.transaction_id == tx_id))]
        assert len(ids) == 2 and len(set(ids)) == 2


def test_llm_judge_requires_both_operator_config_and_workspace_opt_in(app_url):
    tenant_id = make_workspace(app_url)
    base = get_settings()
    configured = dataclasses.replace(base, llm_provider="anthropic", llm_api_key="test-not-a-real-key")

    class Fake:
        name, model = "fake", "fake-model"

    with scoped(app_url, tenant_id) as s:
        tenant = s.get(m.Tenant, tenant_id)
        factory = lambda *a: Fake()  # noqa: E731
        assert not isinstance(semantic.choose_method(tenant, configured, factory)[0], LLMJudge)  # not opted in
        tenant.settings = {**tenant.settings, "entitlements": {**tenant.settings["entitlements"], "llm_judge": True}}
        assert not isinstance(semantic.choose_method(tenant, base, factory)[0], LLMJudge)  # no provider configured
        method, estimate = semantic.choose_method(tenant, configured, factory)
        assert isinstance(method, LLMJudge) and estimate > Decimal(0)
