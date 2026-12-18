"""M1: the refund journey through persistent storage, the worker and the ledger, checked against hand-calculated
golden values. Events are delivered in batches, out of order, duplicated and with a late reversal."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import func, select
from troi_core.db import models as m
from troi_core.db.session import scoped
from troi_core.security import permissions_for
from troi_core.services import metrics, reports
from troi_core.services.common import Actor

from tests.helpers import REFUND
from tests.integration.pilot import make_workspace, refund_events, send, settle

pytestmark = pytest.mark.db
EXPECTED = json.loads((REFUND / "expected.json").read_text(encoding="utf-8"))


def views(app_url: str, tenant: str, cutoff=None) -> dict:
    with scoped(app_url, tenant) as s:
        return metrics.all_views(s, cutoff=cutoff)


def test_refund_journey_end_to_end(app_url, worker_url):
    tenant = make_workspace(app_url)
    events = refund_events()
    # Deliver out of order: processor records before the transactions that created the refunds.
    processor = [e for e in events if "processor" in e["source"]]
    rest = [e for e in events if "processor" not in e["source"]]
    receipts = send(app_url, tenant, processor[:1])
    assert receipts[0]["status"] == "accepted" and receipts[0]["link_status"] == "unlinked"
    send(app_url, tenant, rest[:6])
    settle(worker_url)
    send(app_url, tenant, rest[6:] + processor[1:])
    settle(worker_url)

    v = views(app_url, tenant)
    assert v["observed"]["handling_cost_known"] == "2.50"
    assert v["observed"]["known_cost_plus_loss"] == "5.50"
    assert v["observed"]["net"] is None and v["observed"]["roi_pct"] is None
    assert (v["modelled"]["net"], v["modelled"]["roi_pct"]) == ("0.50", "20.00")
    assert (v["scenario"]["net"], v["scenario"]["roi_pct"]) == ("-0.50", "-20.00")

    with scoped(app_url, tenant) as s:
        labels = dict(s.execute(select(m.Transaction.external_ref, m.Transaction.label)).all())
        assert labels == {k: e["label"] for k, e in EXPECTED["transactions"].items()}
        assert s.scalar(select(func.count()).select_from(m.Event).where(m.Event.status == "unlinked")) == 0

    # Redelivery of everything: duplicate receipts, no new postings.
    with scoped(app_url, tenant) as s:
        before = s.scalar(select(func.count()).select_from(m.Posting))
    again = send(app_url, tenant, events)
    assert {r["status"] for r in again} == {"duplicate"}
    settle(worker_url)
    with scoped(app_url, tenant) as s:
        assert s.scalar(select(func.count()).select_from(m.Posting)) == before

    # Publish the statement, then the late reversal arrives twice.
    finance = Actor(tenant, user_id="usr_fin", roles=["finance_approver"], permissions=permissions_for(["finance_approver"]))
    with scoped(app_url, tenant) as s:
        snap = reports.publish(s, finance, "December close (synthetic)", {})
        snap_id = snap.id
    reversal = refund_events(with_reversal=True)[-1:]
    send(app_url, tenant, reversal)
    assert send(app_url, tenant, reversal)[0]["status"] == "duplicate"
    settle(worker_url)

    v = views(app_url, tenant)
    assert (v["scenario"]["net"], v["scenario"]["roi_pct"]) == ("-6.50", "-260.00")
    with scoped(app_url, tenant) as s:
        rep = reports.reproduce(s, snap_id)
        assert rep["matches"], rep
        assert rep["reproduced"]["scenario"]["roi_pct"] == "-20.00"
        br = reports.bridge(s, snap_id)
        assert br["net_delta"] == "-6.00" and br["reconciles"] is True
        assert [i["entry_type"] for i in br["items"]] == ["reversal"]
        # Append-only ledger: one reversal entry, no deletions.
        assert s.scalar(select(func.count()).select_from(m.Posting).where(m.Posting.entry_type == "reversal")) == 1


def test_changed_payload_conflicts(app_url, worker_url):
    tenant = make_workspace(app_url)
    events = refund_events()
    send(app_url, tenant, events[:1])
    changed = json.loads(json.dumps(events[0]))
    changed["data"]["requested_amount"] = "41.00"
    r = send(app_url, tenant, [changed])[0]
    assert r["status"] == "conflict" and r["errors"][0]["code"] == "identity_conflict"


def test_rejections_are_per_item(app_url):
    tenant = make_workspace(app_url)
    bad = [
        {"id": "x1", "source": "urn:demo:helpdesk", "type": "t", "time": "2026-12-15T09:00:00"},  # no timezone
        {"id": "x2", "source": "urn:unknown", "type": "t", "time": "2026-12-15T09:00:00Z"},
        {"id": "x3", "source": "urn:demo:helpdesk", "type": "t", "time": "2026-12-15T09:00:00Z",
         "data": {"amount": 1.5, "currency": "USD"}},  # float amount
        {"id": "x4", "source": "urn:demo:helpdesk", "type": "t", "time": "2026-12-15T09:00:00Z",
         "data": {"amount": "NaN", "currency": "USD"}},
        {"id": "ok", "source": "urn:demo:helpdesk", "type": "note", "time": "2026-12-15T09:00:00Z",
         "correlation": {"journey": "j_x"}},
    ]
    receipts = send(app_url, tenant, bad)
    codes = [r.get("errors", [{}])[0].get("code") if r["status"] == "rejected" else r["status"] for r in receipts]
    assert codes == ["missing_timezone", "unknown_source", "float_amount", "invalid_amount", "accepted"]
