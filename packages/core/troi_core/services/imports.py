"""CSV / JSONL imports with a declarative column mapping.

The mapping only names target fields from an allowlist and optional constant values or value maps: no expressions.
Rows without an id get a deterministic id derived from their content, so re-importing the same file is idempotent.
Imports run in the worker in chunks; per-row results are counted on the job, rejected rows are written (encrypted) to
a downloadable CSV, and an expected row count can be checked for completeness.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy.orm import Session
from troi_domain.envelope import EnvelopeError, canonical

from .. import jobs
from ..db import models as m
from ..ids import clock, new_id
from ..storage import default_store
from .common import Actor, ServiceError, audit
from .ingest import ingest, source_policies

FIXED_TARGETS = {
    "id", "type", "time", "subject", "sequence", "correlation.journey", "correlation.transaction",
    "correlation.attempt", "correlation.trace_id", "actor.type", "actor.ref", "actor.role", "channel", "team",
    "evidence.trust", "evidence.final", "evidence.uri",
}
DATA_TARGET = re.compile(r"^data\.[a-z_][a-z0-9_]{0,40}$")
OBJECT_TARGET = re.compile(r"^objects\.[a-z_][a-z0-9_]{0,40}(\.(creates|acts_on|asserts|subject|concerns|pays|corrects))?$")
CHUNK = 500
PREVIEW_ROWS = 20

SUGGEST = {
    "id": ("id", "event_id", "eventid", "record_id"), "type": ("type", "event_type", "event", "action"),
    "time": ("time", "timestamp", "occurred_at", "created_at", "date"),
    "correlation.journey": ("journey", "journey_id", "case_id", "case", "customer_case"),
    "correlation.transaction": ("transaction", "transaction_id", "conversation_id", "call_id", "ticket_id", "task_id"),
    "actor.type": ("actor_type", "actor"), "actor.ref": ("actor_ref", "agent", "agent_id", "user_id"),
    "actor.role": ("role", "actor_role"), "channel": ("channel",), "team": ("team", "queue", "group"),
    "data.amount": ("amount", "value"), "data.currency": ("currency",), "data.task_type": ("task_type", "intent_type"),
    "data.text": ("text", "message", "utterance"),
}


def suggest_mapping(columns: list[str]) -> dict[str, Any]:
    lower = {c.lower().strip(): c for c in columns}
    fields: dict[str, Any] = {}
    for target, names in SUGGEST.items():
        for n in names:
            if n in lower:
                fields[target] = lower[n]
                break
    return {"fields": fields, "value_maps": {}, "timezone": None, "time_format": None}


def validate_mapping(mapping: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(mapping, Mapping):
        raise ServiceError("invalid_mapping", "mapping must be an object")
    unknown = set(mapping) - {"fields", "value_maps", "timezone", "time_format", "constants"}
    if unknown:
        raise ServiceError("invalid_mapping", f"unknown mapping keys {sorted(unknown)}")
    fields = dict(mapping.get("fields") or {})
    constants = dict(mapping.get("constants") or {})
    for target in list(fields) + list(constants):
        if target not in FIXED_TARGETS and not DATA_TARGET.match(target) and not OBJECT_TARGET.match(target):
            raise ServiceError("invalid_mapping", f"target {target!r} is not allowed",
                               detail={"allowed": sorted(FIXED_TARGETS) + ["data.<name>", "objects.<type>[.<relation>]"]})
    for target, col in fields.items():
        if not isinstance(col, str):
            raise ServiceError("invalid_mapping", f"fields.{target} must name a column")
    for target, value in constants.items():
        if not isinstance(value, (str, bool, int)) or isinstance(value, float):
            raise ServiceError("invalid_mapping", f"constants.{target} must be a string, integer or boolean")
    tz = mapping.get("timezone")
    if tz:
        try:
            ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ServiceError("invalid_mapping", f"unknown timezone {tz!r}") from exc
    fmt = mapping.get("time_format")
    if fmt is not None and (not isinstance(fmt, str) or len(fmt) > 40 or "%" not in fmt):
        raise ServiceError("invalid_mapping", "time_format must be a strftime pattern such as %d/%m/%Y %H:%M")
    value_maps = mapping.get("value_maps") or {}
    for target, vm in value_maps.items():
        if not isinstance(vm, Mapping) or not all(isinstance(k, str) and isinstance(v, str) for k, v in vm.items()):
            raise ServiceError("invalid_mapping", f"value_maps.{target} must map strings to strings")
    return {"fields": fields, "constants": constants, "value_maps": dict(value_maps), "timezone": tz, "time_format": fmt}


def _set(env: dict[str, Any], path: str, value: Any) -> None:
    node = env
    parts = path.split(".")
    for p in parts[:-1]:
        node = node.setdefault(p, {})
    node[parts[-1]] = value


def _time(value: str, mapping: Mapping[str, Any]) -> str:
    fmt, tz = mapping.get("time_format"), mapping.get("timezone")
    parsed = datetime.strptime(value, fmt) if fmt else datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        if not tz:
            raise EnvelopeError("missing_timezone", f"time {value!r} has no offset and the mapping sets no timezone", "time")
        parsed = parsed.replace(tzinfo=ZoneInfo(tz))
    return parsed.isoformat()


def row_to_envelope(row: Mapping[str, Any], mapping: Mapping[str, Any], source: str) -> dict[str, Any]:
    env: dict[str, Any] = {"source": source}
    objects: list[dict[str, str]] = []
    values: dict[str, Any] = dict(mapping.get("constants") or {})
    for target, col in (mapping.get("fields") or {}).items():
        if col not in row:
            raise EnvelopeError("missing_column", f"column {col!r} is not in the file", target)
        raw = row[col]
        if raw is None or (isinstance(raw, str) and raw.strip() == ""):
            continue
        values[target] = raw.strip() if isinstance(raw, str) else raw
    for target, value in values.items():
        vm = (mapping.get("value_maps") or {}).get(target)
        if vm is not None and isinstance(value, str):
            if value not in vm:
                raise EnvelopeError("unmapped_value", f"{target}: value {value!r} has no mapping", target)
            value = vm[value]
        if target.startswith("objects."):
            parts = target.split(".")
            objects.append({"type": parts[1], "id": str(value), "relation": parts[2] if len(parts) > 2 else "concerns"})
            continue
        if target == "time":
            value = _time(str(value), mapping)
        elif target == "sequence":
            try:
                value = int(value)
            except (TypeError, ValueError) as exc:
                raise EnvelopeError("invalid_field", "sequence must be an integer", "sequence") from exc
        elif target == "evidence.final":
            value = str(value).lower() in {"1", "true", "yes"}
        _set(env, target, value)
    if objects:
        env["objects"] = objects
    if "id" not in env:
        basis = json.dumps({k: v for k, v in env.items() if k != "source"}, sort_keys=True, default=str)
        env["id"] = "row-" + hashlib.sha256(basis.encode()).hexdigest()[:24]
    return env


def parse_file(data: bytes, fmt: str) -> tuple[list[str], list[dict[str, Any]]]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ServiceError("invalid_file", "file must be UTF-8 encoded") from exc
    if fmt == "csv":
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise ServiceError("invalid_file", "CSV has no header row")
        if len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ServiceError("invalid_file", "CSV has duplicate column names")
        return list(reader.fieldnames), [dict(r) for r in reader]
    if fmt == "jsonl":
        rows: list[dict[str, Any]] = []
        for i, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line, parse_float=lambda s: {"__float__": s})
            except json.JSONDecodeError as exc:
                rows.append({"__parse_error__": f"line {i}: {exc.msg}"})
                continue
            rows.append(obj if isinstance(obj, dict) else {"__parse_error__": f"line {i}: not an object"})
        cols = sorted({k for r in rows for k in r if not k.startswith("__")})
        return cols, rows
    raise ServiceError("invalid_format", "format must be csv or jsonl")


def _unfloat(node: Any) -> Any:
    """JSON numbers with a fraction were captured as {'__float__': text}; keep them as decimal strings."""
    if isinstance(node, dict):
        if set(node) == {"__float__"}:
            return node["__float__"]
        return {k: _unfloat(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_unfloat(v) for v in node]
    return node


def _envelope(row: Mapping[str, Any], mapping: Mapping[str, Any] | None, fmt: str, source: str) -> dict[str, Any]:
    if "__parse_error__" in row:
        raise EnvelopeError("invalid_json", str(row["__parse_error__"]))
    if fmt == "jsonl" and not mapping:
        env = _unfloat(dict(row))
        if env.get("source") not in (None, source):
            raise EnvelopeError("source_not_permitted", "row source differs from the import's source", "source")
        env["source"] = source
        return env
    if not mapping:
        raise EnvelopeError("mapping_required", "CSV imports need a column mapping")
    return row_to_envelope(_unfloat(dict(row)), mapping, source)


def preview(session: Session, source: str, data: bytes, fmt: str, mapping: Mapping[str, Any] | None) -> dict[str, Any]:
    columns, rows = parse_file(data, fmt)
    mapping = validate_mapping(mapping) if mapping else None
    policies = source_policies(session)
    if source not in policies:
        raise ServiceError("unknown_source", f"source {source!r} is not registered")
    _, policy = policies[source]
    results = []
    valid = 0
    for i, row in enumerate(rows):
        try:
            env = _envelope(row, mapping, fmt, source)
            canonical(env, policy)
            valid += 1
            if i < PREVIEW_ROWS:
                results.append({"row": i + 1, "status": "valid", "envelope": env})
        except (EnvelopeError, ValueError) as exc:
            if len(results) < PREVIEW_ROWS * 2:
                results.append({"row": i + 1, "status": "invalid", "code": getattr(exc, "code", "invalid_row"),
                                "field": getattr(exc, "field", None), "message": str(exc)})
    return {"columns": columns, "rows": len(rows), "valid": valid, "invalid": len(rows) - valid,
            "suggested_mapping": suggest_mapping(columns) if fmt == "csv" else None, "sample": results}


def create(session: Session, actor: Actor, *, source: str, filename: str, data: bytes, fmt: str,
           mapping: Mapping[str, Any] | None, dry_run: bool, expected_count: int | None) -> m.ImportJob:
    actor.require("imports.manage")
    if actor.source_name and actor.source_name != source:
        raise ServiceError("source_not_permitted", "credential is bound to another source", status=403)
    if fmt not in ("csv", "jsonl"):
        raise ServiceError("invalid_format", "format must be csv or jsonl")
    checked = validate_mapping(mapping) if mapping else None
    if fmt == "csv" and checked is None:
        raise ServiceError("mapping_required", "CSV imports need a column mapping (use the preview to get a suggestion)")
    if source not in source_policies(session):
        raise ServiceError("unknown_source", f"source {source!r} is not registered")
    job_id = new_id("imp")
    key = f"imports/{job_id}.{fmt}"
    default_store().put(actor.tenant_id, key, data)
    job = m.ImportJob(id=job_id, tenant_id=actor.tenant_id, source_name=source, filename=filename[:255], format=fmt,
                      checksum="sha256:" + hashlib.sha256(data).hexdigest(), size_bytes=len(data), object_key=key,
                      mapping=checked, dry_run=dry_run, status="queued", expected_count=expected_count,
                      created_by=actor.ref, created_at=clock.now(), errors=[])
    session.add(job)
    session.flush()
    jobs.enqueue(session, actor.tenant_id, "import_file", {"import_id": job.id}, dedupe_key=f"import:{job.id}")
    audit(session, actor, "import.created", "import", job.id, filename=filename, size=len(data), dry_run=dry_run)
    return job


def run_import(session: Session, tenant_id: str, import_id: str) -> dict[str, Any]:
    job = session.get(m.ImportJob, import_id, with_for_update=True)
    if job is None or job.status in ("completed", "partial", "failed"):
        return {"status": "skipped"}
    store = default_store()
    _, rows = parse_file(store.get(tenant_id, job.object_key), job.format)
    job.status, job.total_rows = "running", len(rows)
    actor = Actor(tenant_id, key_id=f"import:{job.id}", permissions={"ingest"})
    policies = source_policies(session)
    _, policy = policies[job.source_name]
    rejected: list[tuple[int, Mapping[str, Any], str]] = [(e["row"], {}, e["message"]) for e in job.errors]
    start = job.cursor
    for chunk_start in range(start, len(rows), CHUNK):
        chunk = rows[chunk_start:chunk_start + CHUNK]
        envs: list[dict[str, Any]] = []
        index: list[int] = []
        for offset, row in enumerate(chunk):
            rownum = chunk_start + offset + 1
            try:
                env = _envelope(row, job.mapping, job.format, job.source_name)
                if job.dry_run:
                    canonical(env, policy)
                    job.accepted += 1
                    continue
                envs.append(env)
                index.append(rownum)
            except (EnvelopeError, ValueError) as exc:
                job.rejected += 1
                rejected.append((rownum, row, f"{getattr(exc, 'code', 'invalid_row')}: {exc}"))
        if envs:
            for rownum, receipt in zip(index, ingest(session, actor, envs, import_job_id=job.id, policies=policies),
                                       strict=True):
                if receipt.status == "accepted":
                    job.accepted += 1
                elif receipt.status == "duplicate":
                    job.duplicate += 1
                elif receipt.status == "conflict":
                    job.conflict += 1
                    rejected.append((rownum, chunk[rownum - chunk_start - 1], "identity_conflict"))
                else:
                    job.rejected += 1
                    msg = "; ".join(f"{e.get('code')}: {e.get('message')}" for e in receipt.errors)
                    rejected.append((rownum, chunk[rownum - chunk_start - 1], msg))
        job.cursor = chunk_start + len(chunk)
        session.flush()
    job.errors = [{"row": r, "message": msg} for r, _, msg in rejected[:200]]
    if rejected:
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["row", "error", "content"])
        for r, row, msg in rejected:
            writer.writerow([r, msg, json.dumps(row, default=str)[:2000]])
        job.rejected_key = f"imports/{job.id}.rejected.csv"
        store.put(tenant_id, job.rejected_key, buf.getvalue().encode())
    complete = job.expected_count is None or job.expected_count == job.total_rows
    job.status = "completed" if not rejected and complete else "partial"
    if not complete:
        job.errors = [{"row": 0, "message": f"expected {job.expected_count} rows, file has {job.total_rows}"}, *job.errors]
    job.finished_at = clock.now()
    return {"status": job.status, "accepted": job.accepted, "rejected": job.rejected}


def view(job: m.ImportJob) -> dict[str, Any]:
    return {"id": job.id, "source": job.source_name, "filename": job.filename, "format": job.format,
            "checksum": job.checksum, "size_bytes": job.size_bytes, "mapping": job.mapping, "dry_run": job.dry_run,
            "status": job.status, "expected_count": job.expected_count, "total_rows": job.total_rows,
            "processed": job.cursor, "accepted": job.accepted, "duplicate": job.duplicate, "conflict": job.conflict,
            "rejected": job.rejected, "errors": job.errors[:50], "has_rejected_file": bool(job.rejected_key),
            "created_by": job.created_by, "created_at": job.created_at, "finished_at": job.finished_at}
