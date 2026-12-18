"""The Python SDK against the real API and database: receipts, redelivery, conflicts, rejections and rate limits."""

from __future__ import annotations

import dataclasses
import random

import pytest
from fastapi.testclient import TestClient
from troi_core.db.session import scoped
from troi_core.services import workspaces
from troi_sdk import DeliveryError, RetryPolicy, TroiClient, make_event

from tests.integration.pilot import make_workspace, refund_events

pytestmark = pytest.mark.db
PASSWORD = "test-password-1234"


def _api_key(app, app_url: str) -> str:  # noqa: ANN001
    tenant = make_workspace(app_url)
    email = f"integrator.sdk{tenant[-6:]}@test.local"
    with scoped(app_url, tenant) as s:
        user = workspaces.ensure_user(s, email, "SDK integrator", PASSWORD)
        workspaces.add_member(s, tenant, user.id, ["integrator"])
    web = TestClient(app)
    login = web.post("/v1/auth/login", json={"email": email, "password": PASSWORD, "workspace": tenant})
    assert login.status_code == 200, login.text
    made = web.post("/v1/admin/keys", json={"name": "sdk test", "scopes": ["events:write"]},
                    headers={"x-csrf-token": login.json()["csrf_token"], "x-workspace": tenant})
    assert made.status_code == 201, made.text
    return made.json()["key"]


@pytest.fixture(scope="module")
def app(pg):  # noqa: ANN001
    from troi_api.main import create_app
    from troi_core.config import get_settings
    return create_app(get_settings())


def sdk(app, key: str, sleeps: list | None = None, **kw) -> TroiClient:  # noqa: ANN001
    return TroiClient("http://testserver", key, http_client=TestClient(app), rng=random.Random(1),
                      sleep=(sleeps.append if sleeps is not None else (lambda _: None)), **kw)


def test_sdk_round_trip_against_real_api(app, pg):  # noqa: ANN001
    key = _api_key(app, pg["TROI_DATABASE_URL"])
    client = sdk(app, key, max_batch_events=4)
    events = refund_events()
    first = client.send_events(events)
    assert first.ok and first.counts == {"accepted": len(events)}
    assert first.requests == -(-len(events) // 4)  # ceil: several chunks
    assert [r.source_event_id for r in first.receipts] == [e["id"] for e in events]
    assert all(r.receipt_id for r in first.receipts)

    # Redelivery of everything (e.g. after a timeout) is acknowledged with the original receipts.
    again = client.send_events(events)
    assert again.counts == {"duplicate": len(events)}
    assert [r.receipt_id for r in again.receipts] == [r.receipt_id for r in first.receipts]

    # Same id, different payload: a conflict, reported per event rather than silently overwritten.
    changed = dict(events[0], data={**events[0]["data"], "requested_amount": "41.00"})
    conflict = client.send_events([changed])
    assert not conflict.ok and conflict.receipts[0].status == "conflict"

    # Content-derived ids make a retry of an event without an id idempotent too.
    no_id = make_event(source="urn:demo:helpdesk", type="support.note.added", time="2026-12-15T09:30:00Z",
                       journey="j_17", actor_type="human", actor_ref="agent_x", data={"note_kind": "callback"})
    assert client.send_events([no_id]).counts == {"accepted": 1}
    assert client.send_events([no_id]).counts == {"duplicate": 1}

    # A bad event is rejected with reasons while the rest of the batch is accepted.
    bad = make_event(source="urn:not:registered", type="x.y", time="2026-12-15T09:00:00Z", id="bad-1")
    good = make_event(source="urn:demo:helpdesk", type="support.note.added", time="2026-12-15T09:31:00Z",
                      id="good-1", journey="j_17")
    mixed = client.send_events([bad, good])
    assert [r.status for r in mixed.receipts] == ["rejected", "accepted"]
    assert mixed.receipts[0].errors and mixed.failed == [mixed.receipts[0]]


def test_sdk_backs_off_on_real_rate_limit(pg):  # noqa: ANN001
    from troi_api.main import create_app
    from troi_core.config import get_settings
    limited = create_app(dataclasses.replace(get_settings(), rate_limit_per_minute=2))
    key = _api_key(limited, pg["TROI_DATABASE_URL"])
    raw = TestClient(limited)
    for _ in range(2):
        raw.post("/v1/events:batch", json={"events": []}, headers={"authorization": f"Bearer {key}"})
    blocked = raw.post("/v1/events:batch", json={"events": []}, headers={"authorization": f"Bearer {key}"})
    assert blocked.status_code == 429 and 1 <= int(blocked.headers["retry-after"]) <= 60

    sleeps: list[float] = []
    client = sdk(limited, key, sleeps, retry=RetryPolicy(max_attempts=3))
    with pytest.raises(DeliveryError) as info:
        client.send_events(refund_events()[:2])
    assert info.value.code == "rate_limited" and len(info.value.unsent) == 2
    assert len(sleeps) == 2 and all(1 <= s <= 60 for s in sleeps)  # waited as told by Retry-After
