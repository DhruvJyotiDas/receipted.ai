"""Python SDK behaviour against a scripted transport: batching, retry/backoff, Retry-After, 413 splits, receipts."""

from __future__ import annotations

import json
import random
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest
from troi_sdk import (
    DeliveryError,
    EventBuffer,
    EventError,
    RetryPolicy,
    TroiClient,
    TroiError,
    content_id,
    make_event,
)

KEY = "troi_abcdefghijkl_secretsecretsecret"


def ev(i: int, **kw) -> dict:
    return make_event(source="urn:test:src", type="support.request.created", time=f"2026-12-15T09:00:{i % 60:02d}Z",
                      id=f"e{i}", data={"n": i}, **kw)


class Server:
    """Scripted responses; records every request body. Default: accept everything with per-item receipts."""

    def __init__(self, script: list | None = None):
        self.script = list(script or [])
        self.bodies: list[list[dict]] = []
        self.headers: list[httpx.Headers] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        events = json.loads(request.content)["events"]
        self.bodies.append(events)
        self.headers.append(request.headers)
        step = self.script.pop(0) if self.script else "ok"
        if isinstance(step, Exception):
            raise step
        if isinstance(step, httpx.Response):
            return step
        if callable(step):
            return step(events)
        receipts = [{"index": i, "status": "accepted", "receipt_id": f"rcpt_{e['id']}", "source_event_id": e["id"]}
                    for i, e in enumerate(events)]
        receipts.reverse()  # the SDK must not rely on response order
        return httpx.Response(200, json={"receipts": receipts}, headers={"x-request-id": "req_1"})


def client(server: Server, sleeps: list[float], **kw) -> TroiClient:
    return TroiClient("http://troi.test", KEY, http_client=httpx.Client(transport=httpx.MockTransport(server)),
                      sleep=sleeps.append, rng=random.Random(7), **kw)


def err(status: int, code: str, headers: dict | None = None) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": code}}, headers=headers or {})


def test_batches_by_count_and_returns_receipts_in_input_order():
    server, sleeps = Server(), []
    result = client(server, sleeps, max_batch_events=4).send_events([ev(i) for i in range(10)])
    assert [len(b) for b in server.bodies] == [4, 4, 2]
    assert [r.index for r in result.receipts] == list(range(10))
    assert [r.source_event_id for r in result.receipts] == [f"e{i}" for i in range(10)]
    assert result.ok and result.counts == {"accepted": 10} and result.requests == 3 and not sleeps
    assert server.headers[0]["authorization"] == f"Bearer {KEY}"


def test_batches_by_size():
    server = Server()
    big = [make_event(source="urn:test:src", type="t", time="2026-12-15T09:00:00Z", id=f"b{i}", data={"x": "y" * 400})
           for i in range(6)]
    client(server, [], max_batch_bytes=1200).send_events(big)
    assert len(server.bodies) > 1 and all(len(json.dumps(b)) < 1200 for b in server.bodies)


def test_retries_429_honouring_retry_after_then_succeeds():
    server, sleeps = Server([err(429, "rate_limited", {"retry-after": "7"}), "ok"]), []
    result = client(server, sleeps).send_events([ev(1)])
    assert sleeps == [7.0] and result.retries == 1 and result.requests == 2 and result.ok
    assert server.bodies[0] == server.bodies[1]  # identical redelivery, same ids


def test_retry_after_is_capped():
    server, sleeps = Server([err(429, "rate_limited", {"retry-after": "9999"}), "ok"]), []
    client(server, sleeps, retry=RetryPolicy(max_retry_after=30)).send_events([ev(1)])
    assert sleeps == [30]


def test_exponential_backoff_with_jitter_on_5xx_and_network_errors():
    script = [err(503, "unavailable"), httpx.ConnectError("boom"), err(502, "bad_gateway"), "ok"]
    server, sleeps = Server(script), []
    result = client(server, sleeps, retry=RetryPolicy(base_delay=1, max_delay=100)).send_events([ev(1)])
    assert result.ok and result.retries == 3
    assert len(sleeps) == 3 and all(0 <= s <= 2 ** i for i, s in enumerate(sleeps))


def test_gives_up_after_max_attempts_with_unsent_events():
    server, sleeps = Server([err(503, "unavailable")] * 3), []
    c = client(server, sleeps, retry=RetryPolicy(max_attempts=3), max_batch_events=2)
    events = [ev(i) for i in range(4)]
    with pytest.raises(DeliveryError) as info:
        c.send_events(events)
    assert info.value.status == 503 and len(sleeps) == 2
    assert [e["id"] for e in info.value.unsent] == ["e0", "e1", "e2", "e3"] and info.value.partial.receipts == []


def test_partial_delivery_reports_what_is_unsent():
    server = Server(["ok", err(503, "unavailable"), err(503, "unavailable")])
    c = client(server, [], retry=RetryPolicy(max_attempts=2), max_batch_events=2)
    with pytest.raises(DeliveryError) as info:
        c.send_events([ev(i) for i in range(4)])
    assert [r.source_event_id for r in info.value.partial.receipts] == ["e0", "e1"]
    assert [e["id"] for e in info.value.unsent] == ["e2", "e3"]


def test_client_errors_are_not_retried():
    server, sleeps = Server([err(403, "forbidden")]), []
    with pytest.raises(DeliveryError) as info:
        client(server, sleeps).send_events([ev(1)])
    assert info.value.code == "forbidden" and len(server.bodies) == 1 and not sleeps


def test_payload_too_large_splits_the_chunk():
    def too_big_when_more_than_one(events):
        if len(events) > 1:
            return err(413, "payload_too_large")
        return httpx.Response(200, json={"receipts": [{"index": 0, "status": "accepted"}]})
    server = Server([too_big_when_more_than_one] * 7)
    result = client(server, [], max_batch_events=4).send_events([ev(i) for i in range(4)])
    assert result.counts == {"accepted": 4} and [r.index for r in result.receipts] == [0, 1, 2, 3]


def test_receipt_count_mismatch_is_an_error():
    server = Server([lambda events: httpx.Response(200, json={"receipts": []})])
    with pytest.raises(DeliveryError) as info:
        client(server, []).send_events([ev(1)])
    assert info.value.code == "receipt_mismatch"


def test_failed_receipts_are_reported_not_raised():
    def mixed(events):
        return httpx.Response(200, json={"receipts": [
            {"index": 0, "status": "duplicate"}, {"index": 1, "status": "conflict"},
            {"index": 2, "status": "rejected", "errors": [{"code": "unknown_source"}]}, {"index": 3, "status": "unlinked"}]})
    result = client(Server([mixed]), []).send_events([ev(i) for i in range(4)])
    assert not result.ok and [r.status for r in result.failed] == ["conflict", "rejected"]
    assert result.failed[1].errors == [{"code": "unknown_source"}]


def test_make_event_validates_and_normalises():
    e = make_event(source="urn:s", type="payment.refund.settled", time=datetime(2026, 12, 15, 9, tzinfo=UTC),
                   data={"amount": Decimal("40.00"), "currency": "USD"}, objects=[("refund", "rf_1", "subject")],
                   actor_type="system", trust="authoritative", final=True, journey="j_1")
    assert e["data"]["amount"] == "40.00" and e["evidence"] == {"trust": "authoritative", "final": True}
    assert e["objects"] == [{"type": "refund", "id": "rf_1", "relation": "subject"}]
    assert e["id"] == content_id(e) and e["id"].startswith("sdk-")
    with pytest.raises(EventError, match="floats"):
        make_event(source="urn:s", type="t", time="2026-12-15T09:00:00Z", data={"amount": 40.0, "currency": "USD"})
    with pytest.raises(EventError, match="timezone"):
        make_event(source="urn:s", type="t", time=datetime(2026, 12, 15, 9))
    with pytest.raises(EventError, match="currency"):
        make_event(source="urn:s", type="t", time="2026-12-15T09:00:00Z", data={"amount": "1.00"})
    with pytest.raises(EventError, match="actor_type"):
        make_event(source="urn:s", type="t", time="2026-12-15T09:00:00Z", actor_type="robot")


def test_content_ids_are_stable_across_runs_and_sensitive_to_content():
    a = make_event(source="urn:s", type="t", time="2026-12-15T09:00:00Z", data={"x": "1"})
    b = make_event(source="urn:s", type="t", time="2026-12-15T09:00:00Z", data={"x": "1"})
    c = make_event(source="urn:s", type="t", time="2026-12-15T09:00:00Z", data={"x": "2"})
    assert a["id"] == b["id"] != c["id"]


def test_key_is_not_in_repr_or_errors():
    server = Server([err(401, "unauthorized")])
    c = client(server, [])
    assert KEY not in repr(c)
    with pytest.raises(TroiError) as info:
        c.send_events([ev(1)])
    assert KEY not in str(info.value)


def test_buffer_flushes_on_size_age_and_exit_and_keeps_events_on_failure():
    now = [0.0]
    server = Server()
    results = []
    buf = EventBuffer(client(server, []), max_events=3, max_age_seconds=10, on_result=results.append,
                      clock=lambda: now[0])
    buf.add(ev(1))
    buf.add(ev(2))
    assert not server.bodies
    buf.add(ev(3))
    assert [len(b) for b in server.bodies] == [3]
    buf.add(ev(4))
    now[0] = 11
    buf.add(ev(5))
    assert [len(b) for b in server.bodies] == [3, 2] and len(results) == 2

    failing = EventBuffer(client(Server([err(503, "x")] * 2), [], retry=RetryPolicy(max_attempts=2)), max_events=10)
    failing.add(ev(6))
    with pytest.raises(DeliveryError):
        failing.flush()
    assert len(failing) == 1  # kept for a later, idempotent retry
    with EventBuffer(client(server, []), max_events=10) as b2:
        b2.add(ev(7))
    assert server.bodies[-1][0]["id"] == "e7"


def test_content_id_matches_typescript_sdk_vector():
    """The same event gets the same id from both SDKs (packages/sdk-ts/test/sdk.test.mjs checks the same vector)."""
    e = make_event(source="urn:s", type="support.request.created", time="2026-12-15T09:00:00Z", journey="j_1",
                   actor_type="customer", objects=[("refund", "rf_1", "creates")],
                   data={"requested_amount": "40.00", "currency": "USD", "note": "café ✓", "n": 3, "tags": ["a", "b"],
                         "nested": {"z": 1, "a": None}})
    assert e["id"] == "sdk-b5c60e4ec0d30ebf63ea0de756ef820a4a059207"
