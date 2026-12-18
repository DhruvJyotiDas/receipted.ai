# @troi/sdk (TypeScript)

Sends evidence events to a Transaction ROI workspace from Node 18+ (or any runtime with `fetch` and Web Crypto). It
has no runtime dependencies and behaves like the Python SDK.

```ts
import { DeliveryError, EventBuffer, TroiClient, makeEvent } from "@troi/sdk";

const client = new TroiClient({ baseUrl: "https://troi.example.internal", apiKey: process.env.TROI_API_KEY! });
const result = await client.sendEvents([
  makeEvent({
    source: "urn:acme:helpdesk", type: "support.request.created", time: "2026-12-15T09:00:00Z",
    id: "tkt-881", journey: "j_17", actorType: "customer", actorRef: "cust_7f3",
    data: { requested_amount: "40.00", currency: "USD", task_type: "refund_assistance" },
  }),
]);
if (!result.ok) console.error(result.failed);   // rejected / conflict receipts, with reasons
```

## Behaviour

- **Batching** by event count (`maxBatchEvents`, default 500, max 1000) and size (`maxBatchBytes`, 4 MiB). A `413` splits the chunk.
- **Retries** of network errors and `408/425/429/5xx` use exponential backoff with full jitter. `Retry-After` is honoured, capped at 120 s. Other `4xx` errors throw at once.
- **Idempotency:** every event gets an `id`, content-derived when missing, using the same canonical JSON and SHA-256 as the Python SDK, so both SDKs give an event the same id. A resend returns `duplicate` with the original receipt; the same id with a changed payload returns `conflict`.
- **Receipts:** one per input event, in input order. `ok` and `failed` separate held events (`accepted`, `duplicate`, `unlinked`, `quarantined`) from `rejected` and `conflict`.
- **Partial failure:** `DeliveryError` exposes `partial` and `unsent`.
- **`EventBuffer`** flushes on size or age. Flushes are serialised, and a failed flush keeps its events. Call `flush()` before shutdown.
- **Safety:** non-integer numbers are refused (send decimals as strings), timestamps need an offset, and an `amount` needs a `currency`. The API key lives in a private field and is never serialised.

Content-derived ids are computed from the exact strings sent. A `Date` is sent as `...Z`, so pass the same string
form in both SDKs if you need matching ids.

## Develop

```sh
npm install && npm test          # builds with tsc, then runs node:test over the built output
TROI_SDK_LIVE_URL=http://127.0.0.1:8000 TROI_SDK_LIVE_KEY=... npm test   # adds the live round trip
```
