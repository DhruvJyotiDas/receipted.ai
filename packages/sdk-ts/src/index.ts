/**
 * Transaction ROI TypeScript SDK: send evidence events with batching, retries, idempotency and per-event receipts.
 *
 *   const client = new TroiClient({ baseUrl: "https://troi.example.internal", apiKey: process.env.TROI_API_KEY! });
 *   const result = await client.sendEvents([makeEvent({ source: "urn:acme:helpdesk", type: "support.request.created",
 *     time: "2026-12-15T09:00:00Z", id: "tkt-881", data: { requested_amount: "40.00", currency: "USD" } })]);
 *   if (!result.ok) console.error(result.failed);
 */
export * from "./events.js";
export * from "./client.js";
