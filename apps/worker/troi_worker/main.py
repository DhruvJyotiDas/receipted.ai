"""Independent worker process: claims outbox jobs and runs them inside the job's tenant context.

Run: ``uv run troi worker`` (or ``python -m troi_worker``). Handlers are idempotent; a crash mid-job leaves the lease
to expire and the job is retried; repeated failures dead-letter the job for quarantine and safe replay.
"""

from __future__ import annotations

import logging
import os
import signal
import socket
import time
import traceback
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from troi_core import jobs
from troi_core.db import models as m
from troi_core.db.session import scoped, switch_tenant
from troi_core.ids import clock
from troi_core.logging import configure_logging, log
from troi_core.services import alerts, evaluation, pools

Handler = Callable[[Session, m.Job], dict[str, Any] | None]
HANDLERS: dict[str, Handler] = {}


def handler(kind: str) -> Callable[[Handler], Handler]:
    def wrap(fn: Handler) -> Handler:
        HANDLERS[kind] = fn
        return fn
    return wrap


@handler("evaluate_journey")
def _evaluate(session: Session, job: m.Job) -> dict[str, Any]:
    return evaluation.evaluate(session, job.tenant_id, job.payload["journey_id"], job.payload.get("revision"))


@handler("semantic_review")
def _semantic(session: Session, job: m.Job) -> dict[str, Any]:
    from troi_core.services import semantic
    return semantic.review_transaction(session, job.tenant_id, job.payload["transaction_id"])


@handler("allocate_pools")
def _allocate(session: Session, job: m.Job) -> dict[str, Any]:
    return {"runs": pools.allocate_period(session, job.tenant_id, job.payload["period"])}


@handler("sweep")
def _sweep(session: Session, job: m.Job) -> dict[str, Any]:
    """Re-evaluate transactions waiting on deadlines that have passed; evaluate alert rules."""
    now = clock.now()
    due = session.scalars(select(m.Decision.transaction_id).where(m.Decision.state == "waiting",
                                                                  m.Decision.next_check <= now.isoformat()))
    journeys = set()
    for tx_id in set(due):
        tx = session.get(m.Transaction, tx_id)
        if tx and tx.state == "waiting":
            journeys.add(tx.journey_id)
    for jid in journeys:
        jobs.enqueue(session, job.tenant_id, "evaluate_journey", {"journey_id": jid, "revision": None, "cause": "deadline"},
                     dedupe_key=f"eval:{jid}")
    raised = alerts.evaluate_rules(session, job.tenant_id)
    from troi_core.services.policies import promote_scheduled
    promoted = promote_scheduled(session)
    return {"reevaluated": len(journeys), "alerts": raised, "policies_promoted": promoted}


def _register_optional() -> None:
    from troi_core.services import exports, imports  # noqa: F401  (import registers handlers below)

    @handler("import_file")
    def _import(session: Session, job: m.Job) -> dict[str, Any]:
        return imports.run_import(session, job.tenant_id, job.payload["import_id"])

    @handler("export")
    def _export(session: Session, job: m.Job) -> dict[str, Any]:
        return exports.run_export(session, job.tenant_id, job.payload["export_id"])


def process_one(url: str, worker_id: str) -> bool:
    with scoped(url) as session:
        claimed = jobs.claim(session, worker_id)
    if not claimed:
        return False
    job_id, tenant_id, kind = claimed[0].id, claimed[0].tenant_id, claimed[0].kind
    started = time.perf_counter()
    try:
        with scoped(url, tenant_id) as session:
            switch_tenant(session, tenant_id)
            job = session.get(m.Job, job_id, with_for_update=True)
            if job is None or job.locked_by != worker_id or job.status != "running":
                return True  # lease lost; another worker owns it
            fn = HANDLERS.get(kind)
            if fn is None:
                raise RuntimeError(f"no handler for job kind {kind}")
            result = fn(session, job)
            jobs.complete(session, job)
        log("job.done", job=job_id, kind=kind, tenant=tenant_id, ms=round((time.perf_counter() - started) * 1000, 1),
            result={k: v for k, v in (result or {}).items() if k in {"status", "postings", "transactions"}})
    except Exception as exc:  # noqa: BLE001 - every failure must be recorded against the job
        with scoped(url, tenant_id) as session:
            job = session.get(m.Job, job_id, with_for_update=True)
            if job is not None:
                jobs.fail(session, job, f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=5)}")
                status = job.status
            else:
                status = "missing"
        log("job.failed", level=logging.WARNING, job=job_id, kind=kind, tenant=tenant_id, error=str(exc)[:300],
            status=status)
    return True


def drain(url: str, worker_id: str = "test-worker", limit: int = 10000) -> int:
    """Process jobs until none are ready (tests and smoke checks)."""
    n = 0
    while n < limit and process_one(url, worker_id):
        n += 1
    return n


def schedule_sweeps(url: str) -> None:
    minute = clock.now().strftime("%Y%m%d%H%M")
    with scoped(url) as session:
        tenants = list(session.scalars(select(m.Tenant.id).where(m.Tenant.status == "active")))
    for tenant_id in tenants:
        with scoped(url, tenant_id) as session:
            jobs.enqueue(session, tenant_id, "sweep", {}, dedupe_key=f"sweep:{minute}")


def run_forever(url: str, poll_seconds: float = 0.25, sweep_every: timedelta = timedelta(seconds=60)) -> None:
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    stop = False

    def _stop(*_: Any) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    log("worker.started", worker=worker_id)
    last_sweep = clock.now() - sweep_every
    while not stop:
        if clock.now() - last_sweep >= sweep_every:
            try:
                schedule_sweeps(url)
            except Exception as exc:  # noqa: BLE001 - keep the worker alive; log and retry next cycle
                log("worker.sweep_failed", level=logging.WARNING, error=str(exc)[:300])
            last_sweep = clock.now()
        try:
            worked = process_one(url, worker_id)
        except Exception as exc:  # noqa: BLE001 - database restarts must not kill the worker
            log("worker.loop_error", level=logging.WARNING, error=str(exc)[:300])
            time.sleep(2)
            continue
        if not worked:
            time.sleep(poll_seconds)
    log("worker.stopped", worker=worker_id)


def main() -> None:
    from troi_core.config import get_settings

    configure_logging()
    settings = get_settings()
    _register_optional()
    run_forever(settings.worker_database_url)


try:
    _register_optional()
except ImportError:  # pragma: no cover - optional modules not yet present during bootstrap
    pass

if __name__ == "__main__":
    main()
