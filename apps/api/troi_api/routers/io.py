"""Imports (mapping wizard), exports (download), signed webhooks and connector catalogue."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from troi_connectors import ADAPTERS, VERIFICATION, AdapterError, Options, adapt
from troi_core.db import models as m
from troi_core.db.session import scoped
from troi_core.ids import clock
from troi_core.services import exports, imports, ingest
from troi_core.services.common import Actor, NotFound, ServiceError, audit
from troi_core.storage import default_store

from ..deps import CommitRoute, Ctx, clamp_limit, require, settings_of

router = APIRouter(prefix="/v1", tags=["imports, exports & webhooks"], route_class=CommitRoute)
webhook_router = APIRouter(prefix="/v1", tags=["imports, exports & webhooks"])
SIGNATURE_TOLERANCE = 300


def _mapping(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ServiceError("invalid_mapping", "mapping must be JSON") from exc
    return value


async def _read(upload: UploadFile, limit: int) -> bytes:
    data = await upload.read(limit + 1)
    if len(data) > limit:
        raise ServiceError("payload_too_large", f"file exceeds {limit} bytes", status=413)
    return data


@router.post("/imports:preview", summary="Detect columns, suggest a mapping and validate sample rows (no writes)")
async def preview(request: Request, file: UploadFile = File(...), source: str = Form(...),
                  format: str = Form("csv"), mapping: str | None = Form(None),
                  c: Ctx = Depends(require("imports.manage"))) -> dict[str, Any]:
    data = await _read(file, settings_of(request).max_upload_bytes)
    return imports.preview(c.session, source, data, format, _mapping(mapping))


@router.post("/imports", status_code=202, summary="Queue an import; returns a job to poll")
async def create_import(request: Request, file: UploadFile = File(...), source: str = Form(...),
                        format: str = Form("csv"), mapping: str | None = Form(None), dry_run: bool = Form(False),
                        expected_count: int | None = Form(None),
                        c: Ctx = Depends(require("imports.manage"))) -> dict[str, Any]:
    data = await _read(file, settings_of(request).max_upload_bytes)
    job = imports.create(c.session, c.actor, source=source, filename=file.filename or "upload", data=data, fmt=format,
                         mapping=_mapping(mapping), dry_run=dry_run, expected_count=expected_count)
    return imports.view(job)


@router.get("/imports")
def list_imports(c: Ctx = Depends(require("read")), limit: int | None = None) -> dict[str, Any]:
    rows = c.session.scalars(select(m.ImportJob).order_by(m.ImportJob.created_at.desc()).limit(clamp_limit(limit)))
    return {"items": [imports.view(j) for j in rows]}


@router.get("/imports/{import_id}")
def get_import(import_id: str, c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    job = c.session.get(m.ImportJob, import_id)
    if job is None:
        raise NotFound("import")
    return imports.view(job)


@router.get("/imports/{import_id}/rejected.csv", summary="Download rejected rows with reasons")
def rejected(import_id: str, c: Ctx = Depends(require("imports.manage"))) -> Response:
    job = c.session.get(m.ImportJob, import_id)
    if job is None or not job.rejected_key:
        raise NotFound("rejected rows")
    data = default_store().get(c.actor.tenant_id, job.rejected_key)
    return Response(data, media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{import_id}-rejected.csv"'})


class ExportIn(BaseModel):
    kind: str
    params: dict[str, Any] = Field(default_factory=dict)


@router.post("/exports", status_code=202)
def create_export(body: ExportIn, c: Ctx = Depends(require("exports.create"))) -> dict[str, Any]:
    return exports.view(exports.create(c.session, c.actor, body.kind, body.params))


@router.get("/exports")
def list_exports(c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    rows = c.session.scalars(select(m.Export).order_by(m.Export.created_at.desc()).limit(100))
    return {"items": [exports.view(e) for e in rows]}


@router.get("/exports/{export_id}/download")
def download(export_id: str, c: Ctx = Depends(require("exports.create"))) -> Response:
    e = c.session.get(m.Export, export_id)
    if e is None or e.status != "ready" or not e.object_key:
        raise NotFound("ready export")
    if e.expires_at and e.expires_at < clock.now():
        raise ServiceError("expired", "this export has expired; create a new one", status=410)
    data = default_store().get(c.actor.tenant_id, e.object_key)
    audit(c.session, c.actor, "export.downloaded", "export", e.id)
    ext = e.object_key.rsplit(".", 1)[-1]
    return Response(data, media_type="application/json" if ext == "json" else "text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{e.kind}-{e.id}.{ext}"',
                             "X-Content-SHA256": e.sha256 or ""})


# ---------------------------------------------------------------------------------------------------- connectors
@router.get("/connectors", summary="Available adapters and their verification status")
def connectors(c: Ctx = Depends(require("read"))) -> dict[str, Any]:
    return {"items": [{"adapter": name, "verification": VERIFICATION[name],
                       "mode": "file" if name == "focus" else "webhook or file",
                       "network": "none: payloads are pushed to Transaction ROI; no outbound calls"}
                      for name in sorted(ADAPTERS)]}


class ConnectIn(BaseModel):
    adapter: str
    task_type: str | None = None
    team: str | None = None
    include_text: bool = False


@router.post("/sources/{source_id}/connector", summary="Attach an adapter and issue a webhook signing secret (shown once)")
def connect(source_id: str, body: ConnectIn, c: Ctx = Depends(require("sources.manage"))) -> dict[str, Any]:
    src = c.session.get(m.Source, source_id)
    if src is None:
        raise NotFound("source")
    if body.adapter not in ADAPTERS:
        raise ServiceError("unknown_adapter", f"adapter must be one of {sorted(ADAPTERS)}")
    secret = "whsec_" + secrets.token_urlsafe(32)
    key = f"secrets/{src.id}.webhook"
    default_store().put(c.actor.tenant_id, key, secret.encode())
    src.secret_ref = f"local:{key}"
    src.connector = {"adapter": body.adapter, "task_type": body.task_type, "team": body.team,
                     "include_text": body.include_text}
    src.verification = VERIFICATION[body.adapter]
    tenant = c.session.get(m.Tenant, c.actor.tenant_id)
    audit(c.session, c.actor, "source.connected", "source", src.id, adapter=body.adapter)
    return {"source": src.name, "adapter": body.adapter, "signing_secret": secret,
            "webhook_url": f"/v1/webhooks/{tenant.slug if tenant else c.actor.tenant_id}/{src.id}",
            "signature": "X-Troi-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, '<t>.<raw body>')>",
            "note": "The secret is shown once. Store it in the sending system's secret store."}


def _verify(secret: str, header: str, body: bytes, now: float) -> None:
    parts = dict(p.split("=", 1) for p in header.split(",") if "=" in p)
    try:
        ts = int(parts.get("t", ""))
    except ValueError as exc:
        raise ServiceError("invalid_signature", "signature timestamp missing", status=401) from exc
    if abs(now - ts) > SIGNATURE_TOLERANCE:
        raise ServiceError("stale_signature", "signature timestamp outside the 5 minute window", status=401)
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, parts.get("v1", "")):
        raise ServiceError("invalid_signature", "signature does not match", status=401)


@webhook_router.post("/webhooks/{workspace}/{source_id}", summary="Signed push endpoint for a connected source")
async def webhook(workspace: str, source_id: str, request: Request) -> dict[str, Any]:
    settings = settings_of(request)
    body = await request.body()
    if len(body) > settings.max_upload_bytes:
        raise ServiceError("payload_too_large", "payload too large", status=413)
    signature = request.headers.get("x-troi-signature", "")
    with scoped(settings.database_url) as s:
        tenant = s.scalar(select(m.Tenant).where((m.Tenant.slug == workspace) | (m.Tenant.id == workspace)))
        tenant_id = tenant.id if tenant else None
    if tenant_id is None:
        raise ServiceError("invalid_signature", "unknown endpoint", status=401)
    with scoped(settings.database_url, tenant_id) as s:
        src = s.get(m.Source, source_id)
        if src is None or not src.secret_ref or src.status != "active":
            raise ServiceError("invalid_signature", "unknown or inactive endpoint", status=401)
        secret = default_store().get(tenant_id, src.secret_ref.split(":", 1)[1]).decode()
        _verify(secret, signature, body, time.time())
        try:
            payload = json.loads(body, parse_float=str)
        except json.JSONDecodeError as exc:
            raise ServiceError("invalid_json", "body must be JSON") from exc
        actor = Actor(tenant_id, key_id=f"webhook:{src.id}", permissions={"ingest"}, source_name=src.name)
        cfg = src.connector or {}
        skipped: list[dict[str, Any]] = []
        if cfg.get("adapter"):
            try:
                result = adapt(cfg["adapter"], payload, Options(
                    source=src.name, pseudonym_key=settings.secret_key + tenant_id, include_text=bool(cfg.get("include_text")),
                    task_type=cfg.get("task_type"), team=cfg.get("team")))
            except (AdapterError, KeyError, TypeError) as exc:
                raise ServiceError("adapter_error", f"payload could not be mapped: {exc}") from exc
            events, skipped = result.events, result.skipped
        else:
            events = payload.get("events") if isinstance(payload, dict) and "events" in payload else [payload]
        receipts = ingest.ingest(s, actor, events)
        audit(s, actor, "webhook.received", "source", src.id, events=len(events), skipped=len(skipped))
        s.commit()
        return {"receipts": [r.as_dict() for r in receipts], "skipped": skipped}
