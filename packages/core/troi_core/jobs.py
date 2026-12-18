"""Transactional outbox and job queue on PostgreSQL.

* ``enqueue`` runs in the caller's transaction, so a job exists if and only if the data that requires it was committed.
* Pending jobs are deduplicated by ``dedupe_key`` (partial unique index); re-enqueueing an already queued job is a
  no-op, which coalesces bursts of events for one journey into one evaluation.
* Workers claim with ``FOR UPDATE SKIP LOCKED`` and a lease. An expired lease (crashed worker) makes the job
  claimable again. Failures retry with exponential backoff and jitter up to ``max_attempts``; then the job is
  dead-lettered (``status = 'dead'``) with its last error for quarantine and safe replay.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .db.models import Job
from .ids import clock, new_id

LEASE = timedelta(seconds=60)


def enqueue(session: Session, tenant_id: str, kind: str, payload: dict[str, Any], *, dedupe_key: str | None = None,
            delay: timedelta = timedelta(0), max_attempts: int = 5) -> None:
    now = clock.now()
    stmt = insert(Job).values(
        id=new_id("job"), tenant_id=tenant_id, kind=kind, payload=payload, dedupe_key=dedupe_key, status="queued",
        attempts=0, max_attempts=max_attempts, run_after=now + delay, created_at=now, updated_at=now,
    )
    if dedupe_key:
        stmt = stmt.on_conflict_do_nothing(
            index_elements=["tenant_id", "dedupe_key"],
            index_where=text("status in ('queued','running') and dedupe_key is not null"),
        )
    session.execute(stmt)


def claim(session: Session, worker_id: str, kinds: list[str] | None = None, limit: int = 1) -> list[Job]:
    now = clock.now()
    q = (select(Job).where(
        ((Job.status == "queued") & (Job.run_after <= now)) | ((Job.status == "running") & (Job.lease_until < now))
    ).order_by(Job.run_after).limit(limit).with_for_update(skip_locked=True))
    if kinds:
        q = q.where(Job.kind.in_(kinds))
    jobs = list(session.scalars(q))
    for job in jobs:
        job.status = "running"
        job.attempts += 1
        job.lease_until = now + LEASE
        job.locked_by = worker_id
        job.updated_at = now
    session.flush()
    return jobs


def complete(session: Session, job: Job) -> None:
    job.status = "done"
    job.lease_until = None
    job.updated_at = clock.now()


def fail(session: Session, job: Job, error: str) -> None:
    now = clock.now()
    job.last_error = error[:2000]
    job.updated_at = now
    job.lease_until = None
    if job.attempts >= job.max_attempts:
        job.status = "dead"
        return
    backoff = min(300.0, 2 ** job.attempts) * (0.5 + random.random())
    job.status = "queued"
    job.run_after = now + timedelta(seconds=backoff)


def replay_dead(session: Session, job_id: str) -> bool:
    job = session.get(Job, job_id)
    if job is None or job.status != "dead":
        return False
    job.status = "queued"
    job.attempts = 0
    job.run_after = clock.now()
    job.last_error = None
    return True


def queue_depth(session: Session) -> dict[str, int]:
    rows = session.execute(text("select status, count(*) from jobs group by status")).all()
    return {r[0]: int(r[1]) for r in rows}


def oldest_queued_age(session: Session, now: datetime | None = None) -> float | None:
    row = session.execute(text("select min(run_after) from jobs where status = 'queued'")).scalar()
    if row is None:
        return None
    return max(0.0, ((now or clock.now()) - row).total_seconds())
