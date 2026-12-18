// TypeScript SDK behaviour against a scripted fetch, plus an optional live run (TROI_SDK_LIVE_URL + TROI_SDK_LIVE_KEY).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { DeliveryError, EventBuffer, EventError, TroiClient, contentId, makeEvent } from "../dist/index.js";

const KEY = "troi_abcdefghijkl_secretsecretsecret";
const ev = (i) => makeEvent({ source: "urn:test:src", type: "support.request.created",
  time: `2026-12-15T09:00:${String(i % 60).padStart(2, "0")}Z`, id: `e${i}`, data: { n: i } });
const json = (status, body, headers = {}) => new Response(JSON.stringify(body), { status, headers });
const err = (status, code, headers) => json(status, { error: { code, message: code } }, headers);

function server(script = []) {
  const s = { bodies: [], headers: [] };
  s.fetch = async (_url, init) => {
    const events = JSON.parse(init.body).events;
    s.bodies.push(events);
    s.headers.push(init.headers);
    const step = script.length ? script.shift() : "ok";
    if (step instanceof Error) throw step;
    if (typeof step === "function") return step(events);
    if (step instanceof Response) return step;
    const receipts = events.map((e, i) => ({ index: i, status: "accepted", receipt_id: `rcpt_${e.id}`, source_event_id: e.id }));
    return json(200, { receipts: receipts.reverse() });
  };
  return s;
}

const client = (s, sleeps, opts = {}) => new TroiClient({ baseUrl: "http://troi.test", apiKey: KEY, fetch: s.fetch,
  sleep: async (ms) => { sleeps.push(ms); }, random: () => 0.5, ...opts });

test("batches by count and returns receipts in input order", async () => {
  const s = server(); const sleeps = [];
  const r = await client(s, sleeps, { maxBatchEvents: 4 }).sendEvents(Array.from({ length: 10 }, (_, i) => ev(i)));
  assert.deepEqual(s.bodies.map((b) => b.length), [4, 4, 2]);
  assert.deepEqual(r.receipts.map((x) => x.source_event_id), Array.from({ length: 10 }, (_, i) => `e${i}`));
  assert.deepEqual(r.counts, { accepted: 10 });
  assert.equal(r.ok, true); assert.equal(sleeps.length, 0);
  assert.equal(s.headers[0].authorization, `Bearer ${KEY}`);
});

test("honours Retry-After on 429 and redelivers the same body", async () => {
  const s = server([err(429, "rate_limited", { "retry-after": "7" }), "ok"]); const sleeps = [];
  const r = await client(s, sleeps).sendEvents([ev(1)]);
  assert.deepEqual(sleeps, [7000]); assert.equal(r.retries, 1); assert.equal(r.ok, true);
  assert.deepEqual(s.bodies[0], s.bodies[1]);
});

test("backs off exponentially with jitter on 5xx and network errors", async () => {
  const s = server([err(503, "unavailable"), new TypeError("fetch failed"), err(502, "bad_gateway"), "ok"]); const sleeps = [];
  const r = await client(s, sleeps, { retry: { baseDelayMs: 1000, maxDelayMs: 100000 } }).sendEvents([ev(1)]);
  assert.equal(r.ok, true); assert.equal(r.retries, 3);
  assert.deepEqual(sleeps, [500, 1000, 2000]); // random() = 0.5 of 1s, 2s, 4s
});

test("gives up with the unsent events after max attempts", async () => {
  const s = server([err(503, "x"), err(503, "x"), err(503, "x")]); const sleeps = [];
  await assert.rejects(client(s, sleeps, { retry: { maxAttempts: 3 }, maxBatchEvents: 2 }).sendEvents([0, 1, 2, 3].map(ev)),
    (e) => e instanceof DeliveryError && e.status === 503 && e.unsent.map((x) => x.id).join() === "e0,e1,e2,e3");
  assert.equal(sleeps.length, 2);
});

test("partial delivery keeps receipts and reports the rest as unsent", async () => {
  const s = server(["ok", err(503, "x"), err(503, "x")]);
  await assert.rejects(client(s, [], { retry: { maxAttempts: 2 }, maxBatchEvents: 2 }).sendEvents([0, 1, 2, 3].map(ev)),
    (e) => e.partial.receipts.map((r) => r.source_event_id).join() === "e0,e1" && e.unsent.map((x) => x.id).join() === "e2,e3");
});

test("4xx is not retried; 413 splits the chunk", async () => {
  const s = server([err(403, "forbidden")]); const sleeps = [];
  await assert.rejects(client(s, sleeps).sendEvents([ev(1)]), (e) => e.code === "forbidden");
  assert.equal(s.bodies.length, 1); assert.equal(sleeps.length, 0);
  const big = (events) => events.length > 1 ? err(413, "payload_too_large") : json(200, { receipts: [{ index: 0, status: "accepted" }] });
  const r = await client(server(Array(7).fill(big)), [], { maxBatchEvents: 4 }).sendEvents([0, 1, 2, 3].map(ev));
  assert.deepEqual(r.counts, { accepted: 4 }); assert.deepEqual(r.receipts.map((x) => x.index), [0, 1, 2, 3]);
});

test("failed receipts are reported, not thrown", async () => {
  const mixed = () => json(200, { receipts: [{ index: 0, status: "duplicate" }, { index: 1, status: "conflict" },
    { index: 2, status: "rejected", errors: [{ code: "unknown_source" }] }] });
  const r = await client(server([mixed]), []).sendEvents([0, 1, 2].map(ev));
  assert.equal(r.ok, false); assert.deepEqual(r.failed.map((x) => x.status), ["conflict", "rejected"]);
});

test("makeEvent validates input", () => {
  assert.throws(() => makeEvent({ source: "s", type: "t", time: "2026-12-15T09:00:00Z", data: { amount: 40.5, currency: "USD" } }), EventError);
  assert.throws(() => makeEvent({ source: "s", type: "t", time: "2026-12-15T09:00:00" }), /timezone/);
  assert.throws(() => makeEvent({ source: "s", type: "t", time: "2026-12-15T09:00:00Z", data: { amount: "1.00" } }), /currency/);
  assert.throws(() => makeEvent({ source: "s", type: "t", time: "2026-12-15T09:00:00Z", actorType: "robot" }), EventError);
});

test("content ids match the Python SDK for the same event", async () => {
  // Vector produced by troi_sdk.make_event for the identical input (see tests/unit/test_sdk_python.py).
  const e = makeEvent({ source: "urn:s", type: "support.request.created", time: "2026-12-15T09:00:00Z", journey: "j_1",
    actorType: "customer", objects: [["refund", "rf_1", "creates"]],
    data: { requested_amount: "40.00", currency: "USD", note: "café ✓", n: 3, tags: ["a", "b"], nested: { z: 1, a: null } } });
  assert.equal(await contentId(e), "sdk-b5c60e4ec0d30ebf63ea0de756ef820a4a059207");
  const r = await client(server(), []).sendEvents([e, e]);
  assert.equal(r.receipts[0].source_event_id, r.receipts[1].source_event_id);
});

test("the API key is not exposed", async () => {
  const c = client(server([err(401, "unauthorized")]), []);
  assert.ok(!JSON.stringify(c).includes(KEY));
  await assert.rejects(c.sendEvents([ev(1)]), (e) => !String(e.message).includes(KEY) && !JSON.stringify(e).includes(KEY));
});

test("buffer flushes on size and age, keeps events on failure", async () => {
  let now = 0; const s = server(); const results = [];
  const buf = new EventBuffer(client(s, []), { maxEvents: 3, maxAgeMs: 10_000, onResult: (r) => results.push(r), now: () => now });
  await buf.add(ev(1)); await buf.add(ev(2));
  assert.equal(s.bodies.length, 0);
  await buf.add(ev(3));
  assert.deepEqual(s.bodies.map((b) => b.length), [3]);
  await buf.add(ev(4)); now = 11_000; await buf.add(ev(5));
  assert.deepEqual(s.bodies.map((b) => b.length), [3, 2]); assert.equal(results.length, 2);
  const failing = new EventBuffer(client(server([err(503, "x"), err(503, "x")]), [], { retry: { maxAttempts: 2 } }), { maxEvents: 10 });
  await failing.add(ev(6));
  await assert.rejects(failing.flush(), DeliveryError);
  assert.equal(failing.size, 1);
});

const LIVE_URL = process.env.TROI_SDK_LIVE_URL;
const LIVE_KEY = process.env.TROI_SDK_LIVE_KEY;
test("live: refund journey through a running server", { skip: !(LIVE_URL && LIVE_KEY) && "set TROI_SDK_LIVE_URL and TROI_SDK_LIVE_KEY" }, async () => {
  const path = new URL("../../../demo/refund_journey/events.jsonl", import.meta.url);
  const events = readFileSync(path, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l));
  const live = new TroiClient({ baseUrl: LIVE_URL, apiKey: LIVE_KEY, maxBatchEvents: 4 });
  const first = await live.sendEvents(events);
  assert.equal(first.ok, true, JSON.stringify(first.failed));
  assert.deepEqual(first.receipts.map((r) => r.source_event_id), events.map((e) => e.id));
  const again = await live.sendEvents(events);
  assert.deepEqual(again.counts, { duplicate: events.length });
  assert.deepEqual(again.receipts.map((r) => r.receipt_id), first.receipts.map((r) => r.receipt_id));
});
