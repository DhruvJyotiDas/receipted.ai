"""HTTP-level tests: authentication, CSRF, roles, tenant isolation and the refund slice through the public API."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Iterator
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from troi_core.db import models as m
from troi_core.db.session import scoped
from troi_core.services import workspaces

from tests.helpers import REFUND
from tests.integration.pilot import make_workspace, refund_events, settle

pytestmark = pytest.mark.db
PASSWORD = "test-password-1234"
EXPECTED = json.loads((REFUND / "expected.json").read_text(encoding="utf-8"))


class Session:
    """A browser-like client: cookie session plus the CSRF header on unsafe methods."""

    def __init__(self, client: TestClient, csrf: str, workspace: str):
        self.client, self.csrf, self.workspace = client, csrf, workspace

    def _h(self, extra: dict | None = None) -> dict:
        return {"x-csrf-token": self.csrf, "x-workspace": self.workspace, **(extra or {})}

    def get(self, url: str, **kw):
        return self.client.get(url, headers=self._h(kw.pop("headers", None)), **kw)

    def post(self, url: str, **kw):
        return self.client.post(url, headers=self._h(kw.pop("headers", None)), **kw)

    def put(self, url: str, **kw):
        return self.client.put(url, headers=self._h(kw.pop("headers", None)), **kw)


@pytest.fixture(scope="module")
def app(pg):  # noqa: ANN001
    from troi_api.main import create_app
    from troi_core.config import get_settings
    return create_app(get_settings())


def _users(app_url: str, tenant: str, tag: str) -> dict[str, str]:
    emails = {}
    with scoped(app_url, tenant) as s:
        for role in ("org_admin", "integrator", "analyst", "reviewer", "policy_author", "finance_approver", "auditor"):
            email = f"{role}.{tag}@test.local"
            user = workspaces.ensure_user(s, email, role.replace("_", " ").title(), PASSWORD)
            workspaces.add_member(s, tenant, user.id, [role])
            emails[role] = email
        second = workspaces.ensure_user(s, f"reviewer2.{tag}@test.local", "Second reviewer", PASSWORD)
        workspaces.add_member(s, tenant, second.id, ["reviewer", "finance_approver"])
        emails["reviewer2"] = second.email
    return emails


def login(app, email: str, workspace: str) -> Session:  # noqa: ANN001
    client = TestClient(app)
    r = client.post("/v1/auth/login", json={"email": email, "password": PASSWORD, "workspace": workspace})
    assert r.status_code == 200, r.text
    return Session(client, r.json()["csrf_token"], workspace)


@pytest.fixture(scope="module")
def world(app, pg, worker_url_module) -> Iterator[dict]:  # noqa: ANN001
    app_url = pg["TROI_DATABASE_URL"]
    tenant = make_workspace(app_url)
    other = make_workspace(app_url)
    users = _users(app_url, tenant, tenant[-6:])
    other_users = _users(app_url, other, other[-6:])
    yield {"tenant": tenant, "other": other, "users": users, "other_users": other_users, "app_url": app_url,
           "worker_url": worker_url_module}


@pytest.fixture(scope="module")
def worker_url_module(pg) -> str:  # noqa: ANN001
    return pg["TROI_WORKER_DATABASE_URL"]


def as_(app, world, role: str, other: bool = False) -> Session:  # noqa: ANN001
    users = world["other_users"] if other else world["users"]
    return login(app, users[role], world["other"] if other else world["tenant"])


def test_health_and_auth_basics(app, world):
    client = TestClient(app)
    assert client.get("/healthz").json() == {"status": "ok"}
    ready = client.get("/readyz")
    assert ready.status_code == 200 and ready.json()["status"] == "ready"
    assert client.get("/v1/transactions").status_code == 401
    bad = client.post("/v1/auth/login", json={"email": world["users"]["analyst"], "password": "wrong-password"})
    assert bad.status_code == 401 and bad.json()["error"]["code"] == "unauthorized"
    s = as_(app, world, "analyst")
    me = s.get("/v1/auth/me").json()
    assert "analyst" in me["roles"]
    # CSRF: an unsafe request without the header is refused even with a valid cookie.
    r = s.client.post("/v1/transactions/x/disputes", json={"reason": "check this one"}, headers={"x-workspace": world["tenant"]})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"
    assert r.headers["x-request-id"] and r.headers["x-schema-version"]


def test_refund_slice_through_http(app, world):
    integ = as_(app, world, "integrator")
    key = integ.post("/v1/admin/keys", json={"name": "pilot ingest", "scopes": ["events:write", "read"]})
    assert key.status_code == 201, key.text
    token = key.json()["key"]
    api = TestClient(app)
    hdr = {"authorization": f"Bearer {token}"}
    r = api.post("/v1/events:batch", json={"events": refund_events()}, headers=hdr)
    assert r.status_code == 200, r.text
    assert r.json()["counts"] == {"accepted": len(refund_events())}
    settle(world["worker_url"])
    # Idempotent redelivery.
    again = api.post("/v1/events:batch", json={"events": refund_events()[:3]}, headers=hdr).json()
    assert again["counts"] == {"duplicate": 3}

    analyst = as_(app, world, "analyst")
    views = {v: analyst.get(f"/v1/metrics?view={v}&journey=j_17").json()["totals"] for v in ("observed", "modelled", "scenario")}
    assert views["observed"]["known_cost_plus_loss"] == "5.50" and views["observed"]["roi_pct"] is None
    assert (views["modelled"]["net"], views["modelled"]["roi_pct"]) == ("0.50", "20.00")
    assert (views["scenario"]["net"], views["scenario"]["roi_pct"]) == ("-0.50", "-20.00")

    txs = analyst.get("/v1/transactions?journey=j_17&sort=started_at&order=asc").json()
    assert [t["ref"] for t in txs["items"]] == ["chat:conv_1", "voice:c55", "desk:t9"]
    assert {t["ref"]: t["label"] for t in txs["items"]} == {k: v["label"] for k, v in EXPECTED["transactions"].items()}
    page = analyst.get("/v1/transactions?journey=j_17&limit=2&sort=started_at&order=asc").json()
    assert len(page["items"]) == 2 and page["next_cursor"]
    rest = analyst.get(f"/v1/transactions?journey=j_17&limit=2&sort=started_at&order=asc&cursor={page['next_cursor']}").json()
    assert [t["ref"] for t in rest["items"]] == ["desk:t9"] and rest["next_cursor"] is None

    receipt = analyst.get("/v1/transactions/desk:t9/explain").json()
    assert receipt["decision"]["label"] == "success" and receipt["decision"]["evidence_ids"]
    labour = [c for c in receipt["costs"] if c["cost_type"] == "labour"]
    assert labour and all(c["unit_price"] is None for c in labour), "labour rates are masked for analysts"
    assert receipt["rates_masked"] is True
    assert receipt["allocation"] and receipt["allocation"][0]["amount"] == "0.30"
    assert any(e["type"] == "payment.refund.settled" for e in receipt["timeline"])
    finance = as_(app, world, "finance_approver")
    unmasked = finance.get("/v1/transactions/desk:t9/explain").json()
    assert all(c["unit_price"] is not None for c in unmasked["costs"] if c["cost_type"] == "labour")

    journey = analyst.get("/v1/journeys/j_17").json()
    assert len(journey["transactions"]) == 3 and [e["kind"] for e in journey["edges"]] == ["next", "transfer"]
    assert journey["totals"]["scenario"]["roi_pct"] == "-20.00"
    overview = analyst.get("/v1/overview").json()
    assert overview["views"]["modelled"]["roi_pct"] is not None
    assert {s["name"] for s in overview["sources"]} >= {"urn:demo:helpdesk", "urn:demo:processor"}


def test_scenarios_never_write(app, world):
    analyst = as_(app, world, "analyst")
    with scoped(world["app_url"], world["tenant"]) as s:
        postings_before = s.scalar(select(func.count()).select_from(m.Posting))
    for amount, roi in EXPECTED["scenario_penalty_sensitivity"].items():
        r = analyst.post("/v1/scenarios:run", json={"journey": "j_17", "overrides": {"effects": {"friction_loop": {"amount": amount}}}})
        assert r.status_code == 200, r.text
        assert r.json()["scenario"]["scenario"]["roi_pct"] == roi
        assert r.json()["baseline"]["scenario"]["roi_pct"] == "-20.00"
    bad = analyst.post("/v1/scenarios:run", json={"journey": "j_17", "overrides": {"effects": {"goodwill_credit": {"amount": "0"}}}})
    assert bad.status_code == 400 and "observed" in bad.json()["error"]["message"]
    floaty = analyst.post("/v1/scenarios:run", json={"journey": "j_17", "overrides": {"effects": {"friction_loop": {"amount": 0.5}}}})
    assert floaty.status_code == 400
    with scoped(world["app_url"], world["tenant"]) as s:
        assert s.scalar(select(func.count()).select_from(m.Posting)) == postings_before


def test_statement_reversal_reproduce_and_bridge(app, world):
    analyst = as_(app, world, "analyst")
    assert analyst.post("/v1/finance/statements", json={"name": "nope"}).status_code == 403
    finance = as_(app, world, "finance_approver")
    snap = finance.post("/v1/finance/statements", json={"name": "December close (synthetic)", "filters": {"journey": "j_17"}})
    assert snap.status_code == 201, snap.text
    sid = snap.json()["id"]
    integ = as_(app, world, "integrator")
    r = integ.post("/v1/events:batch", json={"events": refund_events(with_reversal=True)[-1:]})
    assert r.json()["counts"] == {"accepted": 1}
    settle(world["worker_url"])
    latest = analyst.get("/v1/metrics?view=scenario&journey=j_17").json()["totals"]
    assert (latest["net"], latest["roi_pct"]) == ("-6.50", "-260.00")
    rep = analyst.get(f"/v1/finance/statements/{sid}/reproduce").json()
    assert rep["matches"] is True and rep["reproduced"]["scenario"]["roi_pct"] == "-20.00"
    br = analyst.get(f"/v1/finance/statements/{sid}/bridge").json()
    assert br["net_delta"] == "-6.00" and br["reconciles"] is True
    receipt = analyst.get("/v1/transactions/desk:t9/explain").json()
    assert [p["entry_type"] for p in receipt["postings"]].count("reversal") == 1
    alerts = analyst.get("/v1/alerts").json()["items"]
    assert any("changed after a published statement" in a["title"] for a in alerts)


def test_dispute_and_correction(app, world):
    analyst = as_(app, world, "analyst")
    d = analyst.post("/v1/transactions/voice:c55/disputes", json={"reason": "caller asked a new question; not a loop",
                                                                   "proposed_label": "errored"})
    assert d.status_code == 201, d.text
    review_id = d.json()["review_id"]
    assert analyst.get("/v1/transactions/voice:c55/explain").json()["transaction"]["state"] == "disputed"
    # Analysts cannot adjudicate.
    assert analyst.post(f"/v1/reviews/{review_id}/decisions", json={"action": "adjudicate", "label": "errored",
                                                                     "reason_code": "x"}).status_code == 403
    reviewer = as_(app, world, "reviewer")
    queue = reviewer.get("/v1/reviews?kind=dispute").json()
    assert any(i["id"] == review_id for i in queue["items"])
    no_reason = reviewer.post(f"/v1/reviews/{review_id}/decisions", json={"action": "adjudicate", "label": "errored"})
    assert no_reason.status_code == 400
    r = reviewer.post(f"/v1/reviews/{review_id}/decisions", json={
        "action": "adjudicate", "label": "errored", "reason_code": "misclassified_loop", "comment": "new intent at turn 4"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "final" and r.json()["adjudication_id"]
    settle(world["worker_url"])
    after = analyst.get("/v1/transactions/voice:c55/explain").json()
    assert after["transaction"]["label"] == "errored" and after["transaction"]["state"] != "disputed"
    assert [h["label"] for h in after["history"]][-2:] == ["looped", "errored"]
    assert after["corrections"][0]["decided_by"]
    # Stale write is refused (optimistic concurrency) once the review moved on.
    stale = reviewer.post(f"/v1/reviews/{review_id}/decisions", json={"action": "dismiss", "comment": "x", "lock_version": 1})
    assert stale.status_code == 409


def test_policy_lifecycle_blocks_self_approval(app, world):
    author = as_(app, world, "policy_author")
    current = [p for p in author.get("/v1/policies?status=active").json()["items"]
               if p["policy_id"] == "chat-support.refund-assistance"][0]
    doc = author.get(f"/v1/policies/releases/{current['id']}").json()["document"]
    candidate = deepcopy(doc)
    major, minor, _ = (int(x) for x in doc["version"].split("."))
    candidate["version"] = f"{major}.{minor + 1}.0"  # next minor after whatever the pack ships
    candidate.pop("valid_from", None)
    for eff in candidate["effects"]:
        if eff["id"] == "closure":
            eff["amount"] = "7.00"
    report = author.post("/v1/policies/validate", json={"document": candidate}).json()
    assert report["valid"], report
    assert report["monetary"] is True and any("closure" in c["path"] for c in report["changes"])
    unsafe = deepcopy(candidate)
    unsafe["rules"][0]["script"] = "import os"
    bad = author.post("/v1/policies/validate", json={"document": unsafe}).json()
    assert not bad["valid"] and any("not allowed" in d["message"] for d in bad["diagnostics"])

    draft = author.post("/v1/policies/releases", json={"document": candidate, "change_reason": "Closure value re-estimated"})
    assert draft.status_code == 201, draft.text
    rid = draft.json()["id"]
    sim = author.post("/v1/policies/simulate", json={"release_id": rid, "journey": "j_17"}).json()
    assert sim["writes"].startswith("none") and sim["journeys"] == 1
    sub = author.post(f"/v1/policies/releases/{rid}/submit", json={}).json()
    assert sub["release"]["status"] == "pending_approval" and sub["release"]["monetary"]
    selfie = author.post(f"/v1/policies/releases/{rid}/approve", json={"comment": "lgtm"})
    assert selfie.status_code == 403
    finance = as_(app, world, "finance_approver")
    ok = finance.post(f"/v1/policies/releases/{rid}/approve", json={"comment": "checked against Q3 analysis"})
    assert ok.status_code == 200 and ok.json()["status"] == "approved"
    act = finance.post(f"/v1/policies/releases/{rid}/activate", json={})
    assert act.status_code == 200 and act.json()["release"]["status"] == "active"
    statuses = {p["version"]: p["status"] for p in author.get("/v1/policies").json()["items"]
                if p["policy_id"] == "chat-support.refund-assistance"}
    assert statuses == {doc["version"]: "superseded", candidate["version"]: "active"}
    past = finance.post(f"/v1/policies/releases/{rid}/activate", json={})
    assert past.status_code == 409


def test_roles_and_tenant_isolation(app, world):
    auditor = as_(app, world, "auditor")
    assert auditor.post("/v1/events:batch", json={"events": []}).status_code == 403
    assert auditor.get("/v1/admin/audit").status_code == 200
    analyst = as_(app, world, "analyst")
    assert analyst.get("/v1/admin/audit").status_code == 403
    assert analyst.get("/v1/rates").json()["labour_rates_masked"] is True
    # Another workspace's user cannot select this workspace.
    outsider = as_(app, world, "analyst", other=True)
    r = outsider.client.get("/v1/transactions", headers={"x-workspace": world["tenant"]})
    assert r.status_code == 403
    tx_id = analyst.get("/v1/transactions?journey=j_17").json()["items"][0]["id"]
    assert outsider.get(f"/v1/transactions/{tx_id}/explain").status_code == 404
    assert outsider.get("/v1/transactions").json()["total"] == 0
    # API keys are scoped to their workspace as well.
    admin_b = as_(app, world, "org_admin", other=True)
    made = admin_b.post("/v1/admin/keys", json={"name": "workspace b reader", "scopes": ["read"]})
    assert made.status_code == 201, made.text
    key_b = made.json()["key"]
    rb = TestClient(app).get(f"/v1/transactions/{tx_id}/explain", headers={"authorization": f"Bearer {key_b}"})
    assert rb.status_code == 404
    rb2 = TestClient(app).post("/v1/events:batch", json={"events": []}, headers={"authorization": f"Bearer {key_b}"})
    assert rb2.status_code == 403  # read-only key


def test_imports_exports_and_webhooks(app, world):
    integ = as_(app, world, "integrator")
    csv_text = ("event_id,kind,ts,case,conv,amount\n"
                "imp-1,support.request.created,2026-12-16 09:00,j_imp,,12.50\n"
                "imp-2,support.request.created,2026-12-16 09:05,j_imp2,,=HYPERLINK(1)\n"
                "imp-3,note,bad-time,j_imp3,,\n")
    mapping = {"fields": {"id": "event_id", "type": "kind", "time": "ts", "correlation.journey": "case",
                          "data.requested_amount": "amount"},
               "constants": {"data.currency": "USD"}, "time_format": "%Y-%m-%d %H:%M", "timezone": "Europe/London"}
    files = {"file": ("cases.csv", csv_text.encode(), "text/csv")}
    pre = integ.post("/v1/imports:preview", files=files, data={"source": "urn:demo:helpdesk", "format": "csv",
                                                                "mapping": json.dumps(mapping)})
    assert pre.status_code == 200, pre.text
    assert pre.json()["valid"] == 1 and pre.json()["invalid"] == 2
    assert pre.json()["suggested_mapping"]["fields"].get("correlation.journey") == "case"
    job = integ.post("/v1/imports", files=files, data={"source": "urn:demo:helpdesk", "format": "csv",
                                                        "mapping": json.dumps(mapping), "expected_count": "3"})
    assert job.status_code == 202, job.text
    settle(world["worker_url"])
    status = integ.get(f"/v1/imports/{job.json()['id']}").json()
    assert (status["accepted"], status["rejected"], status["status"]) == (1, 2, "partial")
    rejected = integ.get(f"/v1/imports/{job.json()['id']}/rejected.csv")
    assert rejected.status_code == 200 and "invalid_amount" in rejected.text
    # Re-import is idempotent.
    job2 = integ.post("/v1/imports", files=files, data={"source": "urn:demo:helpdesk", "format": "csv",
                                                         "mapping": json.dumps(mapping)})
    settle(world["worker_url"])
    assert integ.get(f"/v1/imports/{job2.json()['id']}").json()["duplicate"] == 1

    analyst = as_(app, world, "analyst")
    exp = analyst.post("/v1/exports", json={"kind": "transactions", "params": {"journey": "j_17"}})
    assert exp.status_code == 202, exp.text
    settle(world["worker_url"])
    dl = analyst.get(f"/v1/exports/{exp.json()['id']}/download")
    assert dl.status_code == 200 and dl.text.startswith("transaction,journey")
    assert hashlib.sha256(dl.content).hexdigest() == dl.headers["x-content-sha256"]
    assert "desk:t9" in dl.text

    # Signed webhook with the Shopify adapter.
    admin = as_(app, world, "org_admin")
    src = [s for s in admin.get("/v1/sources").json()["items"] if s["name"] == "urn:demo:processor"][0]
    conn = admin.post(f"/v1/sources/{src['id']}/connector", json={"adapter": "shopify"}).json()
    secret, url = conn["signing_secret"], conn["webhook_url"]
    body = json.dumps({"id": 991, "order_id": 777, "created_at": "2026-12-16T10:00:00Z",
                       "transactions": [{"id": 5551, "kind": "refund", "status": "success", "amount": "9.99",
                                         "currency": "USD", "processed_at": "2026-12-16T10:00:05Z"}]}).encode()
    ts = int(time.time())
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    ok = TestClient(app).post(url, content=body, headers={"x-troi-signature": f"t={ts},v1={sig}",
                                                          "content-type": "application/json"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["receipts"][0]["status"] == "accepted"
    forged = TestClient(app).post(url, content=body, headers={"x-troi-signature": f"t={ts},v1={'0' * 64}"})
    assert forged.status_code == 401
    old = TestClient(app).post(url, content=body, headers={"x-troi-signature": f"t={ts - 3600},v1={sig}"})
    assert old.status_code == 401


def test_people_directory_is_names_only_and_tenant_scoped(app, world):
    reviewer = as_(app, world, "reviewer")
    people = reviewer.get("/v1/people")
    assert people.status_code == 200, people.text
    items = people.json()["items"]
    assert items and all(set(i) == {"id", "name"} for i in items)  # no emails, roles or status
    names = {i["name"] for i in items}
    assert "Second reviewer" in names
    others = {i["id"] for i in as_(app, world, "reviewer", other=True).get("/v1/people").json()["items"]}
    assert not others & {i["id"] for i in items}  # another workspace's members are never listed


def test_demo_reversal_is_delivered_once(app, world):
    integ = as_(app, world, "integrator")
    status = integ.get("/v1/demo/reversal")
    assert status.status_code == 200, status.text
    if not status.json()["delivered"]:  # an earlier test may already have ingested the same processor event
        assert integ.post("/v1/demo/deliver-reversal").status_code == 200
    assert integ.get("/v1/demo/reversal").json() == {"delivered": True}
    again = integ.post("/v1/demo/deliver-reversal")
    assert again.status_code == 409 and again.json()["error"]["code"] == "already_delivered"
    assert as_(app, world, "analyst").post("/v1/demo/deliver-reversal").status_code == 403  # needs ingest


def test_guest_demo_sign_in_is_demo_only_and_never_admin(app, world):
    """The public demo offers one-click sign-in, but only for non-admin synthetic demo users and only in demo mode."""
    from dataclasses import replace

    from troi_api.main import create_app

    with scoped(world["app_url"], world["tenant"]) as s:
        for email, role in (("analyst@demo.local", "analyst"), ("admin@demo.local", "org_admin")):
            user = workspaces.ensure_user(s, email, f"Demo {role}", PASSWORD)
            workspaces.add_member(s, world["tenant"], user.id, [role])
    client = TestClient(app)
    hints = client.get("/v1/auth/hints").json()
    assert hints["demo"] and "analyst" in hints["guest_roles"] and "org_admin" not in hints["guest_roles"]
    assert client.post("/v1/auth/demo", json={"role": "org_admin"}).status_code in (400, 422)
    assert client.post("/v1/auth/demo", json={"role": "integrator"}).status_code in (400, 422)
    r = client.post("/v1/auth/demo", json={"role": "analyst", "workspace": world["tenant"]})
    assert r.status_code == 200, r.text
    s = Session(client, r.json()["csrf_token"], world["tenant"])
    me = s.get("/v1/auth/me").json()
    assert me["user"]["email"] == "analyst@demo.local" and me["roles"] == ["analyst"]
    assert "admin.members" not in me["permissions"] and "admin.keys" not in me["permissions"]
    # Outside demo mode the route does not exist.
    closed = TestClient(create_app(replace(app.state.settings, demo_mode=False)))
    assert closed.post("/v1/auth/demo", json={"role": "analyst"}).status_code == 404
    assert closed.get("/v1/auth/hints").json()["guest_roles"] == []
