"""Demo workspaces for the industry packs, built from each pack's reviewed synthetic fixtures.

Each fixture is one journey written to exercise one case (success, contradicted claim, loop, late reversal, ...).
The seeder replays every fixture several times as separate journeys: ids, journeys, transactions and business
objects get a per-copy suffix so copies never link to each other, and each copy is shifted back in time so the
workspace has a few weeks of history. Data is synthetic only, and the fixture's expected outcome is never ingested:
the engine decides every label from the events, exactly as it would for a customer.

Seeded sources are healthy and report a current watermark, so fixtures whose expected outcome is "waiting because
source coverage is incomplete" are left out: with healthy sources the same silence correctly becomes no_answer.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from troi_policies.packs import pack_fixtures

FIXTURE_DAY = date(2026, 12, 15)
ID_FIELDS = ("charge_id",)  # every industry fixture is written on this day


@dataclass(frozen=True)
class IndustryDemo:
    pack: str
    slug: str
    name: str
    industry: str


INDUSTRY_DEMOS = (
    IndustryDemo("insurance", "insurance-demo", "Harbor Mutual Claims (synthetic demo)", "insurance"),
    IndustryDemo("hospital", "hospital-demo", "Riverside Clinic Scheduling (synthetic demo)", "healthcare"),
    IndustryDemo("supply-chain", "logistics-demo", "Lakeside Freight Exceptions (synthetic demo)", "logistics"),
    IndustryDemo("professional-services", "services-demo", "Calder Advisory Matters (synthetic demo)",
                 "professional_services"),
)


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def to_envelope(e: Mapping[str, Any], copy: int, shift: timedelta) -> dict[str, Any]:
    """One compact fixture event as an ingestion envelope, renamed for copy ``copy`` and moved by ``shift``."""
    tag = f"c{copy:02d}"
    # Fixtures are standalone, so two fixtures may reuse an object or charge id. Scope ids to the fixture's journey
    # and the copy so no two seeded journeys share a business object or an economic key.
    scope = f"{e['journey'].removeprefix('j_')}-{tag}"
    when = datetime.fromisoformat(e["time"].replace("Z", "+00:00")) + shift
    env: dict[str, Any] = {"id": f"{e['journey']}-{tag}-{e['id']}", "source": e["source"], "type": e["type"],
                           "time": _iso(when)}
    if e.get("objects"):
        env["objects"] = [{"type": t, "id": f"{i}-{scope}", "relation": r} for t, i, r in e["objects"]]
    corr = {"journey": f"{e['journey']}-{tag}"}
    if e.get("tx"):
        corr["transaction"] = f"{e['tx']}-{tag}"
    env["correlation"] = corr
    if e.get("actor"):
        actor = {"type": e["actor"]}
        if e.get("actor_ref"):
            actor["ref"] = e["actor_ref"]
        if e.get("role"):
            actor["role"] = e["role"]
        env["actor"] = actor
    for key in ("channel", "team"):
        if e.get(key):
            env[key] = e[key]
    env["evidence"] = {"trust": e.get("trust", "reported"), **({"final": True} if e.get("final") else {})}
    data = dict(e.get("data", {}))
    for key in ID_FIELDS:  # identifiers inside data (e.g. a charge id) are economic keys: copies must not share them
        if isinstance(data.get(key), str):
            data[key] = f"{data[key]}-{scope}"
    env["data"] = data
    return env


def _needs_lagging_source(fixture: Mapping[str, Any]) -> bool:
    return any("source coverage" in str(exp.get("pending_reason_contains", ""))
               for exp in fixture.get("expect", {}).values())


def build(pack: str, copies: int, today: date) -> tuple[list[dict[str, Any]], list[dict[str, str]],
                                                         dict[str, str]]:
    """Return (events, sources, intended) for ``copies`` replays of the pack's fixtures.

    ``intended`` maps each seeded transaction to its fixture's expected label. It is returned for checking only and
    is never sent to the engine."""
    fixtures = [f for f in pack_fixtures(pack) if not f.get("adjudications") and not _needs_lagging_source(f)]
    latest = today - timedelta(days=3)
    events: list[dict[str, Any]] = []
    sources: dict[str, str] = {}
    intended: dict[str, str] = {}
    for copy in range(copies):
        day = latest - timedelta(days=2 * copy)
        shift = datetime.combine(day, datetime.min.time()) - datetime.combine(FIXTURE_DAY, datetime.min.time())
        for f in fixtures:
            for e in f["events"]:
                events.append(to_envelope(e, copy, shift))
                trust = "authoritative" if e.get("trust") == "authoritative" else "reported"
                if sources.get(e["source"]) != "authoritative":
                    sources[e["source"]] = trust
            for tx, exp in f.get("expect", {}).items():
                if "label" in exp:
                    intended[f"{tx}-c{copy:02d}"] = exp["label"]
    events.sort(key=lambda ev: ev["time"])
    return events, [{"name": n, "max_trust": t} for n, t in sorted(sources.items())], intended
