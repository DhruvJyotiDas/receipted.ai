# troi-sdk (Python)

Sends evidence events to a Transaction ROI workspace. It splits them into bounded batches, retries transient
failures, makes redelivery safe and returns one receipt per event. Its only dependency is `httpx`.

```python
from troi_sdk import DeliveryError, EventBuffer, TroiClient, make_event

with TroiClient("https://troi.example.internal", api_key) as client:   # key needs the events:write scope
    event = make_event(
        source="urn:acme:helpdesk", type="support.request.created", time="2026-12-15T09:00:00Z",
        id="tkt-881",                       # the source system's own id: best idempotency key
        journey="j_17", actor_type="customer", actor_ref="cust_7f3",      # pseudonym, never a name or email
        data={"requested_amount": "40.00", "currency": "USD", "task_type": "refund_assistance"},
    )
    result = client.send_events([event])
    if not result.ok:
        for r in result.failed:                 # rejected or conflict, with reasons
            print(r.index, r.status, r.errors)
```

## Behaviour

| Concern | What the SDK does |
|---|---|
| Batching | Splits by event count (`max_batch_events`, default 500, server max 1000) and by serialized size (`max_batch_bytes`, 4 MiB). A `413` splits the chunk in half. |
| Retries | Network errors and `408/425/429/500/502/503/504` are retried with exponential backoff and full jitter (`RetryPolicy`: 6 attempts, 0.5 s base, 30 s cap). `Retry-After` is honoured, capped at 120 s. Other `4xx` errors are raised at once. |
| Idempotency | Every event carries an `id`. If you omit it, the SDK derives one from the event's content (same algorithm as the TypeScript SDK). The server de-duplicates on (source, id): a resend returns `duplicate` with the **original** receipt id, and the same id with a different payload returns `conflict`. Re-sending after any failure is safe. |
| Receipts | `BatchResult.receipts` has one receipt per input event, in input order, across all chunks. `accepted`, `duplicate`, `unlinked` and `quarantined` mean the server holds the event; `rejected` and `conflict` are reported in `failed` and are not raised. |
| Partial failure | `DeliveryError` carries `partial` (receipts already acknowledged) and `unsent` (events to resend). |
| Buffering | `EventBuffer(client, max_events=500, max_age_seconds=5)` flushes when the buffer is full or old enough, and on context exit. Failed flushes keep the events. It is thread-safe. |
| Local checks | Floats are refused (send `Decimal` or decimal strings). Timestamps must carry a timezone. An `amount` needs a `currency`. Actor types and trust tiers are validated. |
| Secrets | The key is sent only in the `Authorization` header. It never appears in `repr`, errors or receipts. |

Content-derived ids collapse two genuinely distinct events that have identical content. Pass `id` whenever the
source system has one.

Keep raw audio, payment credentials, free-text medical notes and employee identifiers out of `data`.

Tests: `tests/unit/test_sdk_python.py` (scripted transport) and `tests/api/test_sdk_ingest.py` (real API and
PostgreSQL: receipts, redelivery, conflicts, rejections, and backoff against the server's real `429 Retry-After`).
