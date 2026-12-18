"""HTTP client for event ingestion: batching, retries with backoff, idempotent redelivery and per-event receipts."""

from __future__ import annotations

import json
import random
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from .events import prepare

__version__ = "0.1.0"

SERVER_MAX_EVENTS = 1000
DELIVERED = frozenset({"accepted", "duplicate", "unlinked", "quarantined"})
"""Statuses meaning the server durably holds the event (``unlinked``/``quarantined`` await linking or review)."""
FAILED = frozenset({"rejected", "conflict"})


class TroiError(Exception):
    """The API refused a request, or it could not be completed within the retry policy."""

    def __init__(self, message: str, *, status: int | None = None, code: str | None = None,
                 request_id: str | None = None, detail: Any = None):
        super().__init__(message)
        self.status, self.code, self.request_id, self.detail = status, code, request_id, detail


class DeliveryError(TroiError):
    """Some chunks were not acknowledged. Re-sending ``unsent`` (or everything) is safe: the server de-duplicates."""

    def __init__(self, message: str, *, partial: BatchResult, unsent: list[dict[str, Any]], cause: TroiError):
        super().__init__(message, status=cause.status, code=cause.code, request_id=cause.request_id,
                         detail=cause.detail)
        self.partial, self.unsent, self.cause = partial, unsent, cause


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 6
    base_delay: float = 0.5
    max_delay: float = 30.0
    max_retry_after: float = 120.0
    retry_statuses: frozenset[int] = frozenset({408, 425, 429, 500, 502, 503, 504})

    def delay(self, attempt: int, rng: random.Random) -> float:
        """Exponential backoff with full jitter for retry number ``attempt`` (0-based)."""
        return rng.uniform(0, min(self.max_delay, self.base_delay * (2 ** attempt)))


@dataclass
class Receipt:
    index: int
    status: str
    receipt_id: str | None = None
    event_id: str | None = None
    source: str | None = None
    source_event_id: str | None = None
    journey: str | None = None
    transaction: str | None = None
    link_status: str | None = None
    errors: list[dict[str, Any]] = field(default_factory=list)

    @property
    def delivered(self) -> bool:
        return self.status in DELIVERED


@dataclass
class BatchResult:
    receipts: list[Receipt] = field(default_factory=list)
    requests: int = 0
    retries: int = 0

    @property
    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for r in self.receipts:
            out[r.status] = out.get(r.status, 0) + 1
        return out

    @property
    def ok(self) -> bool:
        return all(r.delivered for r in self.receipts)

    @property
    def failed(self) -> list[Receipt]:
        return [r for r in self.receipts if not r.delivered]

    def merge(self, other: BatchResult) -> None:
        self.receipts += other.receipts
        self.requests += other.requests
        self.retries += other.retries


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after")
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, when.timestamp() - time.time())


def _error_from(response: httpx.Response) -> TroiError:
    try:
        err = response.json().get("error") or {}
    except (ValueError, AttributeError):
        err = {}
    return TroiError(err.get("message") or f"HTTP {response.status_code}", status=response.status_code,
                     code=err.get("code"), request_id=response.headers.get("x-request-id"), detail=err.get("detail"))


class TroiClient:
    """Send evidence events to a Transaction ROI workspace with an API key that has the ``events:write`` scope.

    The key never leaves the ``Authorization`` header and is not included in errors or ``repr``.
    """

    def __init__(self, base_url: str, api_key: str, *, timeout: float = 30.0, retry: RetryPolicy | None = None,
                 max_batch_events: int = 500, max_batch_bytes: int = 4 * 1024 * 1024,
                 http_client: httpx.Client | None = None, sleep: Callable[[float], None] = time.sleep,
                 rng: random.Random | None = None):
        if not api_key:
            raise ValueError("api_key is required")
        if not 1 <= max_batch_events <= SERVER_MAX_EVENTS:
            raise ValueError(f"max_batch_events must be between 1 and {SERVER_MAX_EVENTS}")
        self.base_url = base_url.rstrip("/")
        self.retry = retry or RetryPolicy()
        self.max_batch_events, self.max_batch_bytes = max_batch_events, max_batch_bytes
        self._sleep, self._rng = sleep, rng or random.Random()
        self._own_client = http_client is None
        self._http = http_client or httpx.Client(timeout=timeout)
        self._headers = {"authorization": f"Bearer {api_key}", "user-agent": f"troi-sdk-python/{__version__}",
                         "content-type": "application/json"}

    def __repr__(self) -> str:
        return f"TroiClient(base_url={self.base_url!r})"

    def __enter__(self) -> TroiClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self._own_client:
            self._http.close()

    # ------------------------------------------------------------------------------------------------------ sending
    def chunks(self, events: Sequence[dict[str, Any]]) -> list[list[dict[str, Any]]]:
        """Split into request bodies bounded by event count and serialized size."""
        out: list[list[dict[str, Any]]] = []
        current: list[dict[str, Any]] = []
        size = 16
        for event in events:
            n = len(json.dumps(event, separators=(",", ":"), ensure_ascii=False).encode("utf-8")) + 1
            if current and (len(current) >= self.max_batch_events or size + n > self.max_batch_bytes):
                out.append(current)
                current, size = [], 16
            current.append(event)
            size += n
        if current:
            out.append(current)
        return out

    def send_events(self, events: Sequence[Mapping[str, Any]]) -> BatchResult:
        """Send events in bounded batches and return one receipt per input event, in input order.

        Retries transient failures (network errors, 408/425/429/5xx) with exponential backoff and full jitter,
        honouring ``Retry-After``. A 413 splits the chunk. Other 4xx errors are raised at once. Re-sending after any
        failure is safe because every event carries a stable id.
        """
        prepared = prepare(events)
        result = BatchResult()
        pending = self.chunks(prepared)
        offset = 0
        while pending:
            chunk = pending.pop(0)
            try:
                part = self._post_chunk(chunk)
            except _TooLarge:
                if len(chunk) == 1:
                    raise DeliveryError("a single event exceeds the server's request size limit", partial=result,
                                        unsent=[c for p in [chunk, *pending] for c in p],
                                        cause=TroiError("payload too large", status=413, code="payload_too_large")
                                        ) from None
                half = len(chunk) // 2
                pending[:0] = [chunk[:half], chunk[half:]]
                continue
            except TroiError as exc:
                unsent = [c for p in [chunk, *pending] for c in p]
                raise DeliveryError(f"{len(unsent)} event(s) not acknowledged: {exc}", partial=result, unsent=unsent,
                                    cause=exc) from exc
            for r in part.receipts:
                r.index += offset
            offset += len(chunk)
            result.merge(part)
        return result

    def _post_chunk(self, chunk: list[dict[str, Any]]) -> BatchResult:
        url = f"{self.base_url}/v1/events:batch"
        body = json.dumps({"events": chunk}, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        retries = 0
        last: TroiError | None = None
        for attempt in range(self.retry.max_attempts):
            if attempt:
                retries += 1
            try:
                response = self._http.post(url, content=body, headers=self._headers)
            except httpx.TransportError as exc:
                last = TroiError(f"network error: {type(exc).__name__}", code="network_error")
                if attempt + 1 < self.retry.max_attempts:
                    self._sleep(self.retry.delay(attempt, self._rng))
                continue
            if response.status_code == 200:
                payload = response.json()
                receipts = [Receipt(**{k: v for k, v in r.items() if k in Receipt.__dataclass_fields__})
                            for r in payload.get("receipts", [])]
                if len(receipts) != len(chunk):
                    raise TroiError(f"server returned {len(receipts)} receipts for {len(chunk)} events",
                                    status=200, code="receipt_mismatch",
                                    request_id=response.headers.get("x-request-id"))
                receipts.sort(key=lambda r: r.index)
                return BatchResult(receipts=receipts, requests=attempt + 1, retries=retries)
            if response.status_code == 413:
                raise _TooLarge
            last = _error_from(response)
            if response.status_code not in self.retry.retry_statuses:
                raise last
            hinted = _retry_after(response)
            wait = min(hinted, self.retry.max_retry_after) if hinted is not None else self.retry.delay(attempt, self._rng)
            if attempt + 1 < self.retry.max_attempts:
                self._sleep(wait)
        assert last is not None
        raise TroiError(f"gave up after {self.retry.max_attempts} attempts: {last}", status=last.status,
                        code=last.code, request_id=last.request_id, detail=last.detail)


class _TooLarge(Exception):
    pass


class EventBuffer:
    """Collect events and send them in batches when the buffer is full or old enough. Thread-safe.

    Use as a context manager so the remainder is flushed on exit. ``on_result`` receives each batch result;
    delivery failures propagate as :class:`DeliveryError` from ``add``/``flush`` with the unsent events attached.
    """

    def __init__(self, client: TroiClient, *, max_events: int = 500, max_age_seconds: float = 5.0,
                 on_result: Callable[[BatchResult], None] | None = None, clock: Callable[[], float] = time.monotonic):
        self.client, self.max_events, self.max_age = client, max_events, max_age_seconds
        self.on_result, self._clock = on_result, clock
        self._items: list[Mapping[str, Any]] = []
        self._first: float | None = None
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._items)

    def add(self, event: Mapping[str, Any]) -> BatchResult | None:
        prepare([event])  # fail fast on a malformed event, before it is buffered
        with self._lock:
            self._items.append(event)
            if self._first is None:
                self._first = self._clock()
            due = len(self._items) >= self.max_events or self._clock() - self._first >= self.max_age
        return self.flush() if due else None

    def flush(self) -> BatchResult | None:
        with self._lock:
            items, self._items, self._first = self._items, [], None
        if not items:
            return None
        try:
            result = self.client.send_events(items)
        except DeliveryError:
            with self._lock:  # keep everything for a later retry; re-sending is idempotent
                self._items[:0] = items
                self._first = self._first or self._clock()
            raise
        if self.on_result:
            self.on_result(result)
        return result

    def __enter__(self) -> EventBuffer:
        return self

    def __exit__(self, *exc: object) -> None:
        self.flush()
