/**
 * Build ingestion envelopes and give them stable idempotency identities.
 *
 * The server de-duplicates on (source, id): the same id and payload is acknowledged as `duplicate` with the
 * original receipt, the same id with a different payload is a `conflict`. Pass the source system's own event id when
 * it has one. Otherwise the SDK derives one from the event's content at send time (identical to the Python SDK's),
 * so a retry or restart re-sends the same id. Two distinct events with identical content would then collapse.
 */

export type ActorType = "customer" | "ai" | "human" | "system";
export type Trust = "authoritative" | "reported" | "derived";
export type Relation = "creates" | "acts_on" | "asserts" | "concerns" | "subject";
export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };

export interface ObjectRef { type: string; id: string; relation?: Relation }

export interface Envelope {
  id?: string;
  source: string;
  type: string;
  time: string;
  objects?: ObjectRef[];
  correlation?: { journey?: string; transaction?: string; attempt?: string; trace_id?: string };
  actor?: { type?: ActorType; ref?: string; role?: string };
  sequence?: number;
  channel?: string;
  team?: string;
  subject?: string;
  evidence?: { trust?: Trust; final?: boolean; uri?: string };
  data: { [key: string]: Json };
  [extra: string]: unknown;
}

export class EventError extends Error {
  constructor(message: string) { super(message); this.name = "EventError"; }
}

const ACTORS = new Set(["customer", "ai", "human", "system"]);
const TRUSTS = new Set(["authoritative", "reported", "derived"]);
const RELATIONS = new Set(["creates", "acts_on", "asserts", "concerns", "subject"]);
const OFFSET = /(Z|[+-]\d{2}:?\d{2})$/;

/** Reject non-integer numbers: the server refuses floats so money is never rounded in transit. */
export function checkPlain(node: unknown, path: string): void {
  if (node === null || typeof node === "string" || typeof node === "boolean") return;
  if (typeof node === "number") {
    if (!Number.isSafeInteger(node)) {
      throw new EventError(`${path}: send decimals as strings (e.g. "40.00"), not floating-point numbers`);
    }
    return;
  }
  if (Array.isArray(node)) { node.forEach((v, i) => checkPlain(v, `${path}[${i}]`)); return; }
  if (typeof node === "object") {
    for (const [k, v] of Object.entries(node as Record<string, unknown>)) {
      if (v !== undefined) checkPlain(v, `${path}.${k}`);
    }
    return;
  }
  throw new EventError(`${path}: unsupported value of type ${typeof node}`);
}

function isoTime(value: Date | string): string {
  if (value instanceof Date) {
    if (Number.isNaN(value.getTime())) throw new EventError("time: invalid date");
    return value.toISOString();
  }
  if (!OFFSET.test(value) || Number.isNaN(Date.parse(value))) {
    throw new EventError(`time: expected an ISO-8601 timestamp with a timezone offset, got ${JSON.stringify(value)}`);
  }
  return value;
}

/** Canonical JSON (sorted keys, no whitespace); matches Python's json.dumps(sort_keys=True, separators=(",", ":")). */
export function canonical(node: unknown): string {
  if (node === null || typeof node !== "object") return JSON.stringify(node);
  if (Array.isArray(node)) return `[${node.map(canonical).join(",")}]`;
  const entries = Object.entries(node as Record<string, unknown>).filter(([, v]) => v !== undefined)
    .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
  return `{${entries.map(([k, v]) => `${JSON.stringify(k)}:${canonical(v)}`).join(",")}}`;
}

/** Deterministic id from everything except `id` and `idempotency_key` (Web Crypto: Node 18+ and browsers). */
export async function contentId(event: Envelope): Promise<string> {
  const { id: _id, idempotency_key: _key, ...body } = event;
  const bytes = new TextEncoder().encode(canonical(body));
  const digest = new Uint8Array(await globalThis.crypto.subtle.digest("SHA-256", bytes));
  return "sdk-" + Array.from(digest, (b) => b.toString(16).padStart(2, "0")).join("").slice(0, 40);
}

export interface EventInput {
  source: string;
  type: string;
  time: Date | string;
  data?: { [key: string]: Json };
  id?: string;
  journey?: string;
  transaction?: string;
  attempt?: string;
  traceId?: string;
  sequence?: number;
  objects?: Array<ObjectRef | [string, string, Relation]>;
  /** A pseudonym only: never a name, email address or employee number. */
  actorRef?: string;
  actorType?: ActorType;
  actorRole?: string;
  channel?: string;
  team?: string;
  trust?: Trust;
  final?: boolean;
  subject?: string;
  evidenceUri?: string;
}

/** Build one envelope. Keep raw audio, payment credentials and free-text medical notes out of `data`. */
export function makeEvent(input: EventInput): Envelope {
  if (!input.source || !input.type) throw new EventError("source and type are required");
  if (input.actorType !== undefined && !ACTORS.has(input.actorType)) throw new EventError("invalid actorType");
  if (input.trust !== undefined && !TRUSTS.has(input.trust)) throw new EventError("invalid trust");
  if (input.sequence !== undefined && (!Number.isSafeInteger(input.sequence) || input.sequence < 0)) {
    throw new EventError("sequence must be a nonnegative integer");
  }
  const event: Envelope = { source: input.source, type: input.type, time: isoTime(input.time), data: {} };
  const objects = (input.objects ?? []).map((o, i) => {
    const ref: ObjectRef = Array.isArray(o) ? { type: o[0], id: o[1], relation: o[2] } : { ...o };
    if (ref.relation !== undefined && !RELATIONS.has(ref.relation)) throw new EventError(`objects[${i}]: invalid relation`);
    return ref;
  });
  if (objects.length) event.objects = objects;
  const correlation = clean({ journey: input.journey, transaction: input.transaction, attempt: input.attempt,
                              trace_id: input.traceId });
  if (correlation) event.correlation = correlation;
  const actor = clean({ type: input.actorType, ref: input.actorRef, role: input.actorRole });
  if (actor) event.actor = actor;
  if (input.sequence !== undefined) event.sequence = input.sequence;
  if (input.channel !== undefined) event.channel = input.channel;
  if (input.team !== undefined) event.team = input.team;
  if (input.subject !== undefined) event.subject = input.subject;
  const evidence = clean({ trust: input.trust, final: input.final, uri: input.evidenceUri });
  if (evidence) event.evidence = evidence;
  const data = { ...(input.data ?? {}) };
  checkPlain(data, "data");
  const amount = ["amount", "requested_amount"].find((k) => k in data);
  if (amount && !("currency" in data)) throw new EventError(`data.${amount} needs data.currency`);
  event.data = data;
  if (input.id) event.id = input.id;
  return event;
}

function clean<T extends Record<string, unknown>>(obj: T): T | undefined {
  const out = Object.fromEntries(Object.entries(obj).filter(([, v]) => v !== undefined)) as T;
  return Object.keys(out).length ? out : undefined;
}

/** Copy, check and give every event an id (content-derived when missing). */
export async function prepare(events: readonly Envelope[]): Promise<Envelope[]> {
  return Promise.all(events.map(async (raw, i) => {
    if (!raw || typeof raw !== "object") throw new EventError(`events[${i}] must be an object`);
    if (!raw.source || !raw.type || !raw.time) throw new EventError(`events[${i}]: source, type and time are required`);
    checkPlain(raw, `events[${i}]`);
    const event: Envelope = structuredClone(raw);
    if (!event.id) event.id = await contentId(event);
    return event;
  }));
}
