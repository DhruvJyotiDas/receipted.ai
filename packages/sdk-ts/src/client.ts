/** HTTP client for event ingestion: batching, retries with backoff, idempotent redelivery and per-event receipts. */

import { type Envelope, prepare } from "./events.js";

export const VERSION = "0.1.0";
export const SERVER_MAX_EVENTS = 1000;
/** Statuses meaning the server durably holds the event (`unlinked`/`quarantined` await linking or review). */
export const DELIVERED = new Set(["accepted", "duplicate", "unlinked", "quarantined"]);

export interface Receipt {
  index: number;
  status: "accepted" | "duplicate" | "unlinked" | "quarantined" | "rejected" | "conflict" | string;
  receipt_id?: string;
  event_id?: string;
  source?: string;
  source_event_id?: string;
  journey?: string;
  transaction?: string;
  link_status?: string;
  errors?: Array<{ code?: string; field?: string; message?: string }>;
}

export class BatchResult {
  receipts: Receipt[] = [];
  requests = 0;
  retries = 0;

  get counts(): Record<string, number> {
    const out: Record<string, number> = {};
    for (const r of this.receipts) out[r.status] = (out[r.status] ?? 0) + 1;
    return out;
  }
  get ok(): boolean { return this.receipts.every((r) => DELIVERED.has(r.status)); }
  get failed(): Receipt[] { return this.receipts.filter((r) => !DELIVERED.has(r.status)); }
}

export class TroiError extends Error {
  constructor(message: string, readonly status?: number, readonly code?: string, readonly requestId?: string,
              readonly detail?: unknown) {
    super(message);
    this.name = "TroiError";
  }
}

/** Some chunks were not acknowledged. Re-sending `unsent` (or everything) is safe: the server de-duplicates. */
export class DeliveryError extends TroiError {
  constructor(message: string, readonly partial: BatchResult, readonly unsent: Envelope[], readonly cause: TroiError) {
    super(message, cause.status, cause.code, cause.requestId, cause.detail);
    this.name = "DeliveryError";
  }
}

export interface RetryPolicy {
  maxAttempts: number;
  baseDelayMs: number;
  maxDelayMs: number;
  maxRetryAfterMs: number;
  retryStatuses: ReadonlySet<number>;
}

export const DEFAULT_RETRY: RetryPolicy = {
  maxAttempts: 6, baseDelayMs: 500, maxDelayMs: 30_000, maxRetryAfterMs: 120_000,
  retryStatuses: new Set([408, 425, 429, 500, 502, 503, 504]),
};

export interface ClientOptions {
  baseUrl: string;
  apiKey: string;
  timeoutMs?: number;
  retry?: Partial<RetryPolicy>;
  maxBatchEvents?: number;
  maxBatchBytes?: number;
  /** Injected for tests or custom agents; defaults to the global fetch (Node 18+, browsers). */
  fetch?: typeof fetch;
  sleep?: (ms: number) => Promise<void>;
  random?: () => number;
}

class TooLarge extends Error {}

function retryAfterMs(value: string | null): number | undefined {
  if (!value) return undefined;
  const seconds = Number(value);
  if (Number.isFinite(seconds)) return Math.max(0, seconds * 1000);
  const when = Date.parse(value);
  return Number.isNaN(when) ? undefined : Math.max(0, when - Date.now());
}

const encoder = new TextEncoder();

export class TroiClient {
  readonly baseUrl: string;
  readonly retry: RetryPolicy;
  readonly maxBatchEvents: number;
  readonly maxBatchBytes: number;
  readonly #apiKey: string;
  readonly #fetch: typeof fetch;
  readonly #sleep: (ms: number) => Promise<void>;
  readonly #random: () => number;
  readonly #timeoutMs: number;

  constructor(options: ClientOptions) {
    if (!options.apiKey) throw new Error("apiKey is required");
    const maxBatch = options.maxBatchEvents ?? 500;
    if (maxBatch < 1 || maxBatch > SERVER_MAX_EVENTS) throw new Error(`maxBatchEvents must be 1..${SERVER_MAX_EVENTS}`);
    this.baseUrl = options.baseUrl.replace(/\/+$/, "");
    this.retry = { ...DEFAULT_RETRY, ...options.retry };
    this.maxBatchEvents = maxBatch;
    this.maxBatchBytes = options.maxBatchBytes ?? 4 * 1024 * 1024;
    this.#apiKey = options.apiKey;
    this.#fetch = options.fetch ?? globalThis.fetch.bind(globalThis);
    this.#sleep = options.sleep ?? ((ms) => new Promise((resolve) => setTimeout(resolve, ms)));
    this.#random = options.random ?? Math.random;
    this.#timeoutMs = options.timeoutMs ?? 30_000;
  }

  /** The key is held in a private field and never appears in errors, logs or JSON. */
  toJSON(): object { return { baseUrl: this.baseUrl }; }

  /** Exponential backoff with full jitter for retry number `attempt` (0-based). */
  backoffMs(attempt: number): number {
    return this.#random() * Math.min(this.retry.maxDelayMs, this.retry.baseDelayMs * 2 ** attempt);
  }

  chunks(events: Envelope[]): Envelope[][] {
    const out: Envelope[][] = [];
    let current: Envelope[] = [];
    let size = 16;
    for (const event of events) {
      const n = encoder.encode(JSON.stringify(event)).length + 1;
      if (current.length && (current.length >= this.maxBatchEvents || size + n > this.maxBatchBytes)) {
        out.push(current);
        current = [];
        size = 16;
      }
      current.push(event);
      size += n;
    }
    if (current.length) out.push(current);
    return out;
  }

  /**
   * Send events in bounded batches; returns one receipt per input event, in input order. Retries network errors
   * and 408/425/429/5xx with backoff (honouring Retry-After), splits on 413, and throws other 4xx at once.
   */
  async sendEvents(events: readonly Envelope[]): Promise<BatchResult> {
    const prepared = await prepare(events);
    const result = new BatchResult();
    const pending = this.chunks(prepared);
    let offset = 0;
    while (pending.length) {
      const chunk = pending.shift()!;
      let part: BatchResult;
      try {
        part = await this.#postChunk(chunk);
      } catch (err) {
        const unsent = [chunk, ...pending].flat();
        if (err instanceof TooLarge) {
          if (chunk.length === 1) {
            throw new DeliveryError("a single event exceeds the server's request size limit", result, unsent,
                                    new TroiError("payload too large", 413, "payload_too_large"));
          }
          const half = Math.floor(chunk.length / 2);
          pending.unshift(chunk.slice(0, half), chunk.slice(half));
          continue;
        }
        const cause = err instanceof TroiError ? err : new TroiError(String(err));
        throw new DeliveryError(`${unsent.length} event(s) not acknowledged: ${cause.message}`, result, unsent, cause);
      }
      for (const r of part.receipts) r.index += offset;
      offset += chunk.length;
      result.receipts.push(...part.receipts);
      result.requests += part.requests;
      result.retries += part.retries;
    }
    return result;
  }

  async #postChunk(chunk: Envelope[]): Promise<BatchResult> {
    const body = JSON.stringify({ events: chunk });
    let last: TroiError | undefined;
    for (let attempt = 0; attempt < this.retry.maxAttempts; attempt++) {
      const final = attempt + 1 >= this.retry.maxAttempts;
      let response: Response;
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), this.#timeoutMs);
      try {
        response = await this.#fetch(`${this.baseUrl}/v1/events:batch`, {
          method: "POST", body, signal: controller.signal,
          headers: { authorization: `Bearer ${this.#apiKey}`, "content-type": "application/json",
                     "x-troi-sdk": `ts/${VERSION}` },
        });
      } catch (err) {
        last = new TroiError(`network error: ${(err as Error)?.name ?? "unknown"}`, undefined, "network_error");
        if (!final) await this.#sleep(this.backoffMs(attempt));
        continue;
      } finally {
        clearTimeout(timer);
      }
      const requestId = response.headers.get("x-request-id") ?? undefined;
      if (response.status === 200) {
        const payload = (await response.json()) as { receipts?: Receipt[] };
        const receipts = [...(payload.receipts ?? [])].sort((a, b) => a.index - b.index);
        if (receipts.length !== chunk.length) {
          throw new TroiError(`server returned ${receipts.length} receipts for ${chunk.length} events`, 200,
                              "receipt_mismatch", requestId);
        }
        const out = new BatchResult();
        out.receipts = receipts;
        out.requests = attempt + 1;
        out.retries = attempt;
        return out;
      }
      if (response.status === 413) throw new TooLarge();
      let error: { code?: string; message?: string; detail?: unknown } = {};
      try { error = ((await response.json()) as { error?: typeof error }).error ?? {}; } catch { /* not JSON */ }
      last = new TroiError(error.message ?? `HTTP ${response.status}`, response.status, error.code, requestId, error.detail);
      if (!this.retry.retryStatuses.has(response.status)) throw last;
      const hinted = retryAfterMs(response.headers.get("retry-after"));
      const wait = hinted !== undefined ? Math.min(hinted, this.retry.maxRetryAfterMs) : this.backoffMs(attempt);
      if (!final) await this.#sleep(wait);
    }
    throw new TroiError(`gave up after ${this.retry.maxAttempts} attempts: ${last?.message}`, last?.status, last?.code,
                        last?.requestId, last?.detail);
  }
}

export interface BufferOptions {
  maxEvents?: number;
  maxAgeMs?: number;
  onResult?: (result: BatchResult) => void;
  now?: () => number;
}

/** Collects events and sends them when full or old enough. Call `flush()` before shutdown. */
export class EventBuffer {
  #items: Envelope[] = [];
  #first: number | undefined;
  #flushing: Promise<BatchResult | undefined> = Promise.resolve(undefined);
  readonly maxEvents: number;
  readonly maxAgeMs: number;
  readonly #onResult?: (result: BatchResult) => void;
  readonly #now: () => number;

  constructor(readonly client: TroiClient, options: BufferOptions = {}) {
    this.maxEvents = options.maxEvents ?? 500;
    this.maxAgeMs = options.maxAgeMs ?? 5_000;
    this.#onResult = options.onResult;
    this.#now = options.now ?? Date.now;
  }

  get size(): number { return this.#items.length; }

  async add(event: Envelope): Promise<BatchResult | undefined> {
    await prepare([event]); // fail fast on a malformed event, before it is buffered
    this.#items.push(event);
    this.#first ??= this.#now();
    if (this.#items.length >= this.maxEvents || this.#now() - this.#first >= this.maxAgeMs) return this.flush();
    return undefined;
  }

  /** Flushes are serialised; on failure the events are kept for a later (idempotent) retry and the error is thrown. */
  flush(): Promise<BatchResult | undefined> {
    this.#flushing = this.#flushing.catch(() => undefined).then(async () => {
      const items = this.#items;
      this.#items = [];
      this.#first = undefined;
      if (!items.length) return undefined;
      try {
        const result = await this.client.sendEvents(items);
        this.#onResult?.(result);
        return result;
      } catch (err) {
        this.#items = [...items, ...this.#items];
        this.#first ??= this.#now();
        throw err;
      }
    });
    return this.#flushing;
  }
}
