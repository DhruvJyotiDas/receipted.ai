"""Source adapters: map vendor payloads to Transaction ROI envelopes.

Every adapter is a pure function (no network calls, no writes) and is tested against synthetic fixtures modelled on
the vendors' public payload documentation. None is certified against a live account: each declares
``verification = "fixture-tested"`` and the UI shows that status. Employee identifiers are pseudonymised with a keyed
hash before they leave the adapter; free text is dropped unless the source explicitly opts in.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any


class AdapterError(ValueError):
    pass


@dataclass
class AdapterResult:
    events: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class Options:
    source: str
    pseudonym_key: str = "local-dev"
    include_text: bool = False
    default_role: str = "support_specialist"
    task_type: str | None = None
    team: str | None = None
    currency: str = "USD"


def pseudonym(key: str, value: Any, prefix: str = "wkr") -> str | None:
    if value is None or value == "":
        return None
    digest = hmac.new(key.encode(), str(value).encode(), hashlib.sha256).hexdigest()[:12]
    return f"{prefix}_{digest}"


def _iso(value: Any) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = value / 1000 if value > 10_000_000_000 else value
        return datetime.fromtimestamp(seconds, tz=UTC).isoformat().replace("+00:00", "Z")
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise AdapterError(f"timestamp {value!r} has no timezone")
        return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")
    raise AdapterError(f"unsupported timestamp {value!r}")


def _nanos(value: Any) -> str:
    return datetime.fromtimestamp(int(value) / 1e9, tz=UTC).isoformat().replace("+00:00", "Z")


def _money(value: Any, *, cents: bool = False) -> str:
    try:
        d = Decimal(str(value))
    except InvalidOperation as exc:
        raise AdapterError(f"amount {value!r} is not a decimal") from exc
    if not d.is_finite():
        raise AdapterError(f"amount {value!r} is not a finite decimal")
    if cents:
        d = d.scaleb(-2)  # exact: 18.75 cents -> 0.1875
    return f"{d:f}"  # keep the source's precision ("40.00" stays "40.00")


def _env(opts: Options, eid: str, etype: str, time: str, *, journey: str | None, tx: str | None, actor_type: str,
         actor_ref: str | None = None, role: str | None = None, channel: str | None = None,
         objects: list[dict[str, str]] | None = None, data: dict[str, Any] | None = None, trust: str = "reported",
         final: bool = False, sequence: int | None = None, trace: str | None = None) -> dict[str, Any]:
    env: dict[str, Any] = {"id": eid, "source": opts.source, "type": etype, "time": time,
                           "correlation": {k: v for k, v in (("journey", journey), ("transaction", tx),
                                                             ("trace_id", trace)) if v},
                           "actor": {k: v for k, v in (("type", actor_type), ("ref", actor_ref), ("role", role)) if v},
                           "evidence": {"trust": trust, "final": final}, "data": data or {}}
    if channel:
        env["channel"] = channel
    if opts.team:
        env["team"] = opts.team
    if objects:
        env["objects"] = objects
    if sequence is not None:
        env["sequence"] = sequence
    return env


# ---------------------------------------------------------------------------------------------------- Zendesk
def zendesk(payload: Mapping[str, Any], opts: Options) -> AdapterResult:
    """Zendesk-style ticket webhook (ticket.created / comment_added / time_tracked / solved)."""
    out = AdapterResult()
    kind = payload.get("type")
    ticket = payload.get("ticket") or {}
    if not ticket.get("id"):
        raise AdapterError("ticket.id is required")
    tid = f"zd-{ticket['id']}"
    tx = f"desk:{tid}"
    tags = ticket.get("tags") or []
    journey = next((t.split(":", 1)[1] for t in tags if isinstance(t, str) and t.startswith("journey:")), None)
    objects = [{"type": "ticket", "id": tid, "relation": "creates" if kind == "ticket.created" else "acts_on"}]
    for t in tags:
        if isinstance(t, str) and t.startswith("order:"):
            objects.append({"type": "order", "id": t.split(":", 1)[1], "relation": "concerns"})
    channel = (ticket.get("via") or {}).get("channel") or "service_desk"
    assignee = pseudonym(opts.pseudonym_key, ticket.get("assignee_id"))
    if kind == "ticket.created":
        data = {"queue": ticket.get("group") or "default"}
        if opts.task_type:
            data["task_type"] = opts.task_type
        out.events.append(_env(opts, f"{tid}:created", "work.item.opened", _iso(ticket["created_at"]), journey=journey,
                               tx=tx, actor_type="human" if assignee else "system", actor_ref=assignee,
                               role=opts.default_role if assignee else None, channel="service_desk",
                               objects=objects, data=data))
    elif kind == "ticket.comment_added":
        c = payload.get("comment") or {}
        is_agent = c.get("author_role") in ("agent", "admin")
        data: dict[str, Any] = {"public": bool(c.get("public", True)), "length": len(c.get("body") or "")}
        if opts.include_text:
            data["text"] = (c.get("body") or "")[:4000]
        out.events.append(_env(opts, f"{tid}:comment:{c.get('id')}", "conversation.turn", _iso(c["created_at"]),
                               journey=journey, tx=tx, actor_type="human" if is_agent else "customer",
                               actor_ref=pseudonym(opts.pseudonym_key, c.get("author_id"),
                                                   "wkr" if is_agent else "cust"),
                               role=opts.default_role if is_agent else None, channel=channel, objects=objects, data=data))
    elif kind == "ticket.time_tracked":
        te = payload.get("time_entry") or {}
        agent = pseudonym(opts.pseudonym_key, te.get("agent_id"))
        if not (te.get("start") and te.get("end") and agent):
            out.skipped.append({"reason": "time entry needs start, end and agent_id", "id": te.get("id")})
        else:
            out.events.append(_env(opts, f"{tid}:time:{te.get('id')}", "work.interval", _iso(te["start"]),
                                   journey=journey, tx=tx, actor_type="human", actor_ref=agent,
                                   role=te.get("role") or opts.default_role, channel="service_desk", objects=objects,
                                   data={"start": _iso(te["start"]), "end": _iso(te["end"]),
                                         "state": te.get("state", "active")}, trust="authoritative"))
    elif kind == "ticket.solved":
        out.events.append(_env(opts, f"{tid}:solved", "work.item.closed", _iso(ticket.get("updated_at") or ticket["solved_at"]),
                               journey=journey, tx=tx, actor_type="human" if assignee else "system", actor_ref=assignee,
                               role=opts.default_role if assignee else None, channel="service_desk", objects=objects,
                               data={"resolution": ticket.get("status", "solved")}))
    else:
        out.skipped.append({"reason": f"unsupported Zendesk event type {kind!r}"})
    return out


# ---------------------------------------------------------------------------------------------------- Shopify
SHOPIFY_STATUS = {"success": "payment.refund.settled", "failure": "payment.refund.failed", "error": "payment.refund.failed",
                  "pending": "payment.refund.pending"}


def shopify(payload: Mapping[str, Any], opts: Options) -> AdapterResult:
    """Shopify-style ``refunds/create`` webhook: one settlement event per refund transaction."""
    out = AdapterResult()
    refund_id = payload.get("id")
    order_id = payload.get("order_id")
    if not refund_id or not order_id:
        raise AdapterError("refund id and order_id are required")
    journey = (payload.get("note_attributes") or {}).get("journey") if isinstance(payload.get("note_attributes"), dict) else None
    ref = str((payload.get("note_attributes") or {}).get("refund_ref", f"shp-rf-{refund_id}")) \
        if isinstance(payload.get("note_attributes"), dict) else f"shp-rf-{refund_id}"
    for t in payload.get("transactions") or []:
        if t.get("kind") != "refund":
            out.skipped.append({"reason": f"transaction kind {t.get('kind')!r} ignored", "id": t.get("id")})
            continue
        etype = SHOPIFY_STATUS.get(t.get("status", ""))
        if etype is None:
            out.skipped.append({"reason": f"unknown status {t.get('status')!r}", "id": t.get("id")})
            continue
        out.events.append(_env(
            opts, f"shp-txn-{t['id']}", etype, _iso(t.get("processed_at") or payload["created_at"]), journey=journey,
            tx=None, actor_type="system", channel=None,
            objects=[{"type": "refund", "id": ref, "relation": "subject"},
                     {"type": "order", "id": f"o_{order_id}", "relation": "concerns"}],
            data={"amount": _money(t["amount"]), "currency": t.get("currency", opts.currency),
                  "processor_ref": str(t["id"])},
            trust="authoritative", final=etype != "payment.refund.pending"))
    return out


# ---------------------------------------------------------------------------------------------------- Retell
def retell(payload: Mapping[str, Any], opts: Options) -> AdapterResult:
    """Retell-style ``call_ended``/``call_analyzed`` webhook. Costs are read as US cents (see INTEGRATIONS.md)."""
    out = AdapterResult()
    if payload.get("event") not in ("call_ended", "call_analyzed"):
        out.skipped.append({"reason": f"event {payload.get('event')!r} ignored"})
        return out
    call = payload.get("call") or {}
    cid = call.get("call_id")
    if not cid:
        raise AdapterError("call.call_id is required")
    meta = call.get("metadata") or {}
    journey = meta.get("journey")
    tx = f"voice:{cid}"
    agent = call.get("agent_id")
    start, end = _iso(call["start_timestamp"]), _iso(call["end_timestamp"])
    data: dict[str, Any] = {"direction": call.get("direction", "inbound")}
    if opts.task_type or meta.get("task_type"):
        data["task_type"] = meta.get("task_type") or opts.task_type
    objects = [{"type": "call", "id": cid, "relation": "creates"}]
    if meta.get("order_ref"):
        objects.append({"type": "order", "id": meta["order_ref"], "relation": "concerns"})
    if payload.get("event") == "call_ended":
        out.events.append(_env(opts, f"{cid}:start", "call.started", start, journey=journey, tx=tx,
                               actor_type="customer", channel="voice", objects=objects, data=data, sequence=0))
        at_ms = int(call["start_timestamp"])
        for i, u in enumerate(call.get("transcript_object") or [], start=1):
            words = u.get("words") or []
            if words:  # a turn without word timings keeps the previous turn's time, never earlier
                at_ms = max(at_ms, int(call["start_timestamp"]) + int(Decimal(str(words[0]["start"])) * 1000))
            at = _iso(at_ms)
            turn: dict[str, Any] = {"length": len(u.get("content") or "")}
            if opts.include_text:
                turn["text"] = (u.get("content") or "")[:4000]
            out.events.append(_env(opts, f"{cid}:turn:{i}", "conversation.turn", at, journey=journey, tx=tx,
                                   actor_type="ai" if u.get("role") == "agent" else "customer",
                                   actor_ref=agent if u.get("role") == "agent" else None, channel="voice",
                                   objects=[{"type": "call", "id": cid, "relation": "acts_on"}], data=turn, sequence=i))
        reason = call.get("disconnection_reason") or "completed"
        etype = "call.transferred" if reason in ("call_transfer", "transfer") else "call.ended"
        out.events.append(_env(opts, f"{cid}:end", etype, end, journey=journey, tx=tx, actor_type="system",
                               channel="voice", objects=[{"type": "call", "id": cid, "relation": "acts_on"}],
                               data={"reason": reason}, sequence=10_000))
    cost = call.get("call_cost")
    if cost and cost.get("combined_cost") is not None:
        comps = [{"component": p["product"], "unit": f"voice.{p['product']}", "quantity": "1",
                  "amount": _money(p["cost"], cents=True)} for p in cost.get("product_costs") or []]
        out.events.append(_env(opts, f"{cid}:cost", "charge.recorded", end, journey=journey, tx=tx, actor_type="system",
                               channel="voice", data={"provider": "retell", "charge_id": f"retell-{cid}",
                                                      "amount": _money(cost["combined_cost"], cents=True),
                                                      "currency": "USD", "components": comps},
                               trust="authoritative", final=True, sequence=10_001))
    return out


# ---------------------------------------------------------------------------------------------------- OpenTelemetry
def _attrs(items: list[Mapping[str, Any]] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for a in items or []:
        v = a.get("value") or {}
        for k in ("stringValue", "intValue", "doubleValue", "boolValue"):
            if k in v:
                out[a["key"]] = v[k]
                break
    return out


def otel(payload: Mapping[str, Any], opts: Options) -> AdapterResult:
    """OTLP/JSON traces using the OpenTelemetry GenAI semantic conventions (token usage and tool execution)."""
    out = AdapterResult()
    for rs in payload.get("resourceSpans") or []:
        res = _attrs((rs.get("resource") or {}).get("attributes"))
        for ss in rs.get("scopeSpans") or []:
            for span in ss.get("spans") or []:
                a = {**res, **_attrs(span.get("attributes"))}
                journey = a.get("troi.journey")
                tx = a.get("troi.transaction") or (f"chat:{a['gen_ai.conversation.id']}" if a.get("gen_ai.conversation.id") else None)
                trace, sid = span.get("traceId"), span.get("spanId")
                if not tx:
                    out.skipped.append({"reason": "span has no troi.transaction or gen_ai.conversation.id", "span": sid})
                    continue
                at = _nanos(span.get("endTimeUnixNano") or span.get("startTimeUnixNano"))
                provider = a.get("gen_ai.provider.name") or a.get("gen_ai.system") or "unknown"
                agent = a.get("gen_ai.agent.name") or a.get("service.name")
                op = a.get("gen_ai.operation.name")
                if op == "execute_tool":
                    out.events.append(_env(opts, f"otel:{sid}:tool", "tool.call", at, journey=journey, tx=tx,
                                           actor_type="ai", actor_ref=agent, channel=a.get("troi.channel"),
                                           data={"tool": a.get("gen_ai.tool.name", "unknown")}, trace=trace))
                    out.events.append(_env(opts, f"otel:{sid}:tool-usage", "usage.recorded", at, journey=journey,
                                           tx=tx, actor_type="ai", actor_ref=agent, channel=a.get("troi.channel"),
                                           data={"unit": "tool.call", "quantity": "1", "provider": "tool-runtime",
                                                 "charge_id": f"otel-{sid}"}, trace=trace))
                    continue
                for attr, unit, comp in (("gen_ai.usage.input_tokens", "llm.input_token", "input"),
                                         ("gen_ai.usage.output_tokens", "llm.output_token", "output")):
                    if a.get(attr) is None:
                        continue
                    out.events.append(_env(opts, f"otel:{sid}:{comp}", "usage.recorded", at, journey=journey, tx=tx,
                                           actor_type="ai", actor_ref=agent, channel=a.get("troi.channel"),
                                           data={"unit": unit, "quantity": str(int(a[attr])), "provider": provider,
                                                 "charge_id": f"otel-{sid}", "component": comp,
                                                 "model": a.get("gen_ai.request.model")}, trace=trace))
    return out


# ---------------------------------------------------------------------------------------------------- FOCUS / OpenCost
FOCUS_REQUIRED = ("BilledCost", "BillingCurrency", "ChargePeriodStart", "ChargePeriodEnd")


def focus(csv_text: str, opts: Options) -> AdapterResult:
    """FOCUS-format cost export. Rows tagged with ``troi_transaction`` become ``charge.recorded`` events; the rest are
    totalled as unattributed spend for invoice reconciliation or a shared pool."""
    out = AdapterResult()
    reader = csv.DictReader(io.StringIO(csv_text.lstrip("﻿")))
    missing = [c for c in FOCUS_REQUIRED if c not in (reader.fieldnames or [])]
    if missing:
        raise AdapterError(f"FOCUS export is missing columns {missing}")
    totals: dict[str, Decimal] = {}
    unattributed: dict[str, Decimal] = {}
    for i, row in enumerate(reader, start=2):
        try:
            amount = Decimal(row["BilledCost"] or "0")
        except InvalidOperation:
            out.skipped.append({"row": i, "reason": "BilledCost is not a decimal"})
            continue
        cur = row["BillingCurrency"]
        totals[cur] = totals.get(cur, Decimal(0)) + amount
        tags: dict[str, str] = {}
        raw_tags = row.get("Tags") or ""
        for part in raw_tags.replace(";", ",").split(","):
            if "=" in part:
                k, v = part.split("=", 1)
                tags[k.strip()] = v.strip()
        tx = tags.get("troi_transaction")
        if not tx:
            unattributed[cur] = unattributed.get(cur, Decimal(0)) + amount
            continue
        charge_id = row.get("ResourceId") or f"row{i}"
        out.events.append(_env(opts, f"focus:{charge_id}:{row['ChargePeriodStart']}", "charge.recorded",
                               _iso(row["ChargePeriodEnd"]), journey=tags.get("troi_journey"), tx=tx,
                               actor_type="system",
                               data={"provider": row.get("ProviderName") or row.get("ServiceName") or "cloud",
                                     "charge_id": f"focus-{charge_id}-{row['ChargePeriodStart']}",
                                     "amount": _money(amount), "currency": cur,
                                     "unit": row.get("ConsumedUnit") or "charge"},
                               trust="authoritative", final=True))
    out.extra = {"billed_total": {k: f"{v:f}" for k, v in totals.items()},
                 "unattributed": {k: f"{v:f}" for k, v in unattributed.items()}}
    return out


def opencost(payload: Mapping[str, Any], opts: Options) -> AdapterResult:
    """OpenCost allocation response -> proposed shared cost pools (one per allocation key and window)."""
    out = AdapterResult()
    pools = []
    for block in payload.get("data") or []:
        for name, alloc in (block or {}).items():
            window = alloc.get("window") or {}
            if not window.get("start") or alloc.get("totalCost") is None:
                out.skipped.append({"reason": "allocation lacks window or totalCost", "name": name})
                continue
            pools.append({"pool_ref": f"opencost.{name}.{window['start'][:10]}", "name": f"Infrastructure: {name}",
                          "currency": opts.currency, "total": _money(alloc["totalCost"]),
                          "idle": _money(alloc.get("idleCost", 0)), "period_start": _iso(window["start"]),
                          "period_end": _iso(window["end"]), "driver": "transactions", "team": opts.team})
    out.extra = {"pools": pools}
    return out


ADAPTERS: dict[str, Callable[..., AdapterResult]] = {
    "zendesk": zendesk, "shopify": shopify, "retell": retell, "otel": otel, "focus": focus, "opencost": opencost,
}
VERIFICATION = {name: "fixture-tested" for name in ADAPTERS}


def adapt(name: str, payload: Any, opts: Options) -> AdapterResult:
    fn = ADAPTERS.get(name)
    if fn is None:
        raise AdapterError(f"unknown adapter {name!r}; available: {sorted(ADAPTERS)}")
    return fn(payload, opts)
