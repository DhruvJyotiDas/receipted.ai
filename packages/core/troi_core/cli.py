"""``troi`` command line: local cluster, migrations, demo seeding, API, worker and checks.

    uv run troi dev            # start PostgreSQL, migrate, seed demo workspaces, run API + worker (http://127.0.0.1:8000)
    uv run troi seed --reset   # recreate the demo database and workspaces
    uv run troi api | worker   # run one process against TROI_* settings
    uv run troi fixtures       # run every shipped policy fixture through the engine
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .config import ROOT

DEMO_DB = "troi_demo"
ENV_FILE = ROOT / ".env"


def _say(msg: str) -> None:
    print(f"[troi] {msg}", flush=True)


def _write_env(urls: dict[str, str]) -> None:
    existing: dict[str, str] = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                existing[k.strip()] = v.strip()
    existing.update(urls)
    existing.setdefault("TROI_ENV", "development")
    existing.setdefault("TROI_DEMO_MODE", "true")
    lines = ["# Local development settings written by `troi dev`. Never commit; never use in production."]
    lines += [f"{k}={v}" for k, v in sorted(existing.items())]
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    for k, v in urls.items():
        os.environ[k] = v


def ensure_cluster() -> dict[str, str]:
    from . import devdb

    server = devdb.start(devdb.DEFAULT_PGDATA, keep_running=True)
    devdb.ensure_database(server, DEMO_DB)
    urls = devdb.urls(server, DEMO_DB)
    _write_env(urls)
    return urls


def migrate(admin_url: str) -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.attributes["url"] = admin_url
    command.upgrade(cfg, "head")


def _ingest_all(app_url: str, worker_url: str, tenant_id: str, events: list[dict[str, Any]], batch: int = 500) -> None:
    from troi_worker.main import drain

    from .db.session import scoped
    from .security import permissions_for
    from .services import ingest
    from .services.common import Actor

    actor = Actor(tenant_id, user_id="system:seed", roles=["integrator"], permissions=permissions_for(["integrator"]))
    for i in range(0, len(events), batch):
        with scoped(app_url, tenant_id) as s:
            receipts = ingest.ingest(s, actor, events[i:i + batch])
        bad = [r.as_dict() for r in receipts if r.status not in ("accepted", "duplicate")]
        if bad:
            raise SystemExit(f"seed events rejected: {json.dumps(bad[:3], default=str)}")
        _say(f"  ingested {min(i + batch, len(events))}/{len(events)} events")
    t0 = time.time()
    n = drain(worker_url, "seed-worker")
    _say(f"  worker processed {n} jobs in {time.time() - t0:.1f}s")


def seed(urls: dict[str, str], journeys: int = 600) -> None:
    from datetime import datetime, timedelta

    from sqlalchemy import select

    from . import synth
    from .db import models as m
    from .db.session import scoped
    from .ids import clock
    from .security import permissions_for
    from .services import experiments, reports, workspaces
    from .services.common import Actor

    app_url, worker_url = urls["TROI_DATABASE_URL"], urls["TROI_WORKER_DATABASE_URL"]
    password = workspaces.demo_password(os.environ.get("TROI_DEMO_PASSWORD", ""))
    refund = ROOT / "demo" / "refund_journey"
    config = json.loads((refund / "config.json").read_text(encoding="utf-8"))

    with scoped(app_url) as s:
        if s.scalar(select(m.Tenant.id).where(m.Tenant.slug == "refund-pilot")):
            _say("refund demo workspaces already exist (use `troi seed --reset` to recreate)")
            seed_industries(urls, password)
            return
    _say("creating workspace: Refund pilot (synthetic)")
    with scoped(app_url) as s:
        pilot = workspaces.create_workspace(s, name="Refund pilot (synthetic)", slug="refund-pilot",
                                            industry="ecommerce", kind="pilot")
        workspaces.add_sources(s, pilot.id, config["sources"])
        workspaces.add_pools(s, pilot.id, config["cost_pools"])
        pilot_id = pilot.id
    _ingest_all(app_url, worker_url, pilot_id, workspaces.read_jsonl(refund / "events.jsonl"))

    _say(f"creating workspace: Northwind Support (synthetic demo) with {journeys} journeys")
    now = clock.now()
    sources = [dict(src, watermark=now.isoformat(), expected_interval_seconds=None) for src in config["sources"]]
    with scoped(app_url) as s:
        demo = workspaces.create_workspace(s, name="Northwind Support (synthetic demo)", slug="northwind-demo",
                                           industry="ecommerce", kind="demo")
        workspaces.add_sources(s, demo.id, sources)
        workspaces.add_pools(s, demo.id, synth.weekly_pools())
        demo_id = demo.id
    events, stories = synth.generate(journeys)
    _ingest_all(app_url, worker_url, demo_id, events)
    (ROOT / "var").mkdir(exist_ok=True)
    (ROOT / "var" / "synthetic-stories.json").write_text(
        json.dumps([{"journey": st.journey, "kind": st.kind, "intended": st.intended} for st in stories], indent=1),
        encoding="utf-8")

    _say("creating demo users")
    for tenant in (pilot_id, demo_id):
        with scoped(app_url, tenant) as s:  # memberships are tenant rows: write them under that tenant's context
            for email, name, roles in workspaces.DEMO_USERS:
                user = workspaces.ensure_user(s, email, name, password)
                workspaces.add_member(s, tenant, user.id, roles)
    with scoped(app_url, demo_id) as s:
        finance = s.scalar(select(m.User).where(m.User.email == "finance@demo.local"))
        analyst = s.scalar(select(m.User).where(m.User.email == "analyst@demo.local"))
        fin_actor = Actor(demo_id, user_id=finance.id, roles=["finance_approver"],
                          permissions=permissions_for(["finance_approver"]))
        reports.publish(s, fin_actor, "November 2026 close (synthetic)",
                        {"date_from": "2026-11-01T00:00:00+00:00", "date_to": "2026-12-01T00:00:00+00:00"})
        exp = m.Experiment(id="exp_demo_bot_v4", tenant_id=demo_id, name="Refund bot v4 vs v3 (December)",
                           hypothesis="v4 reduces loops and wrong confirmations without raising cost per success",
                           status="running", design="observational", variants=["bot_refunds_v3", "bot_refunds_v4"],
                           eligibility={"channel": "chat", "from": "2026-12-01"}, maturity_days=1,
                           guardrails=[{"metric": "cost_per_success", "max_increase_pct": "10"}],
                           created_by=analyst.id, created_at=now)
        s.add(exp)
        s.flush()
        txs = s.execute(select(m.Transaction.release_label, m.Journey.external_ref).join(
            m.Journey, (m.Journey.tenant_id == m.Transaction.tenant_id) & (m.Journey.id == m.Transaction.journey_id)).where(
            m.Transaction.channel == "chat", m.Transaction.started_at >= datetime(2026, 12, 1, tzinfo=now.tzinfo),
            m.Transaction.started_at < now - timedelta(days=1))).all()
        chosen = {ref: rel for rel, ref in txs if rel in exp.variants}
        experiments.assign(s, demo_id, exp, list(chosen), chosen)
        exp.status = "analysing"
    seed_industries(urls, password)
    _say(f"demo users: {', '.join(e for e, _, _ in workspaces.DEMO_USERS)}")
    _say(f"demo password is in {ROOT / 'var' / 'demo-credentials.txt'} (or TROI_DEMO_PASSWORD)")


def seed_industries(urls: dict[str, str], password: str, copies: int = 8) -> None:
    """Create any missing industry demo workspace (insurance, healthcare, logistics, professional services).

    Existing workspaces are left alone, so this is safe to run against a database that already holds demo data."""
    from sqlalchemy import select

    from . import industry_demo
    from .db import models as m
    from .db.session import scoped
    from .ids import clock
    from .services import workspaces

    app_url, worker_url = urls["TROI_DATABASE_URL"], urls["TROI_WORKER_DATABASE_URL"]
    now = clock.now()
    for demo in industry_demo.INDUSTRY_DEMOS:
        with scoped(app_url) as s:
            if s.scalar(select(m.Tenant.id).where(m.Tenant.slug == demo.slug)):
                continue
        events, sources, _ = industry_demo.build(demo.pack, copies, now.date())
        _say(f"creating workspace: {demo.name} with {len({e['correlation']['journey'] for e in events})} journeys")
        with scoped(app_url) as s:
            ws = workspaces.create_workspace(s, name=demo.name, slug=demo.slug, industry=demo.industry, kind="demo")
            workspaces.add_sources(s, ws.id, [dict(src, watermark=now.isoformat(), expected_interval_seconds=None)
                                              for src in sources])
            tenant_id = ws.id
        _ingest_all(app_url, worker_url, tenant_id, events)
        with scoped(app_url, tenant_id) as s:
            for email, name, roles in workspaces.DEMO_USERS:
                user = workspaces.ensure_user(s, email, name, password)
                workspaces.add_member(s, tenant_id, user.id, roles)


def reset(urls: dict[str, str]) -> dict[str, str]:
    from . import devdb

    server = devdb.start(devdb.DEFAULT_PGDATA, keep_running=True)
    from .db.session import engine_for
    for url in urls.values():
        engine_for(url).dispose()
    devdb.drop_database(server, DEMO_DB)
    return ensure_cluster()


def _web_dist_ready() -> bool:
    return (ROOT / "apps" / "web" / "dist" / "index.html").exists()


def build_web() -> None:
    web = ROOT / "apps" / "web"
    npm = "npm.cmd" if os.name == "nt" else "npm"
    if not (web / "node_modules").exists():
        subprocess.run([npm, "ci" if (web / "package-lock.json").exists() else "install"], cwd=web, check=True)
    subprocess.run([npm, "run", "build"], cwd=web, check=True)


def cmd_dev(args: argparse.Namespace) -> None:
    urls = ensure_cluster()
    _say("migrating")
    migrate(urls["TROI_ADMIN_DATABASE_URL"])
    seed(urls, args.journeys)
    if not _web_dist_ready() or args.build_web:
        try:
            _say("building web app")
            build_web()
        except (OSError, subprocess.CalledProcessError) as exc:
            _say(f"web build skipped ({exc}); the API still runs. Build later with `npm run build` in apps/web.")
    env = {**os.environ, **urls}
    procs = [
        subprocess.Popen([sys.executable, "-m", "uvicorn", "troi_api.main:app_factory", "--factory", "--host", "127.0.0.1",
                          "--port", str(args.port)], env=env),
        subprocess.Popen([sys.executable, "-m", "troi_worker"], env=env),
    ]
    _say(f"Transaction ROI is running at http://127.0.0.1:{args.port}  (API docs: /v1/docs). Ctrl+C to stop.")
    try:
        while all(p.poll() is None for p in procs):
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()


def cmd_seed(args: argparse.Namespace) -> None:
    urls = ensure_cluster()
    if args.reset:
        _say(f"dropping and recreating {DEMO_DB} (demo data only)")
        urls = reset(urls)
    migrate(urls["TROI_ADMIN_DATABASE_URL"])
    seed(urls, args.journeys)


def cmd_migrate(_: argparse.Namespace) -> None:
    admin = os.environ.get("TROI_ADMIN_DATABASE_URL") or ensure_cluster()["TROI_ADMIN_DATABASE_URL"]
    migrate(admin)
    _say("migrations applied")


def cmd_api(args: argparse.Namespace) -> None:
    import uvicorn
    uvicorn.run("troi_api.main:app_factory", factory=True, host=args.host, port=args.port)


def cmd_worker(_: argparse.Namespace) -> None:
    from troi_worker.main import main
    main()


def cmd_fixtures(_: argparse.Namespace) -> None:
    from troi_policies.packs import run_all_fixtures

    outcomes = run_all_fixtures()
    failed = [o for o in outcomes if not o.passed]
    for o in outcomes:
        print(f"{'PASS' if o.passed else 'FAIL'}  {o.pack}/{o.name}")
        for f in o.failures:
            print(f"      {f}")
    print(f"{len(outcomes) - len(failed)}/{len(outcomes)} fixtures passed")
    raise SystemExit(1 if failed else 0)


def cmd_benchmark(args: argparse.Namespace) -> None:
    from . import benchmark

    result = benchmark.run(journeys=args.journeys, seed=args.seed)
    j, md = benchmark.write(result, Path(args.out))
    print(benchmark.markdown(result))
    print(f"wrote {j} and {md}")


APP_ROLES = ("troi_app", "troi_worker")


def role_password(secret: str, role: str) -> str:
    """Password for a runtime role, derived from the secret key so a host needs only one secret."""
    import hashlib
    import hmac

    return hmac.new(secret.encode(), f"db-role:{role}".encode(), hashlib.sha256).hexdigest()


def role_url(admin_url: str, role: str, password: str) -> str:
    """The admin URL with its credentials replaced by ``role``'s."""
    from urllib.parse import quote, urlsplit, urlunsplit

    parts = urlsplit(admin_url)
    host = parts.netloc.rsplit("@", 1)[-1]
    return urlunsplit(parts._replace(netloc=f"{quote(role)}:{quote(password)}@{host}"))


def prepare_hosted_database(admin_url: str, secret: str) -> dict[str, str]:
    """Migrate, give the runtime roles login passwords, and return the three role URLs.

    The API and worker never use the owner role: they connect as non-owner roles that row-level security applies to."""
    from sqlalchemy import text

    from .db.session import engine_for

    migrate(admin_url)
    urls = {"TROI_ADMIN_DATABASE_URL": admin_url}
    with engine_for(admin_url).begin() as conn:
        for role in APP_ROLES:
            pw = role_password(secret, role)
            conn.execute(text(f"alter role {role} with login password '{pw}'"))  # hex only: safe to inline
    urls["TROI_DATABASE_URL"] = role_url(admin_url, "troi_app", role_password(secret, "troi_app"))
    urls["TROI_WORKER_DATABASE_URL"] = role_url(admin_url, "troi_worker", role_password(secret, "troi_worker"))
    return urls


def cmd_serve(args: argparse.Namespace) -> None:
    """Hosted entry point (one container): prepare the database, start API and worker, seed demo data if enabled."""
    import threading

    admin_url = os.environ.get("TROI_ADMIN_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
    secret = os.environ.get("TROI_SECRET_KEY", "")
    if not admin_url or len(secret) < 32:
        raise SystemExit("troi serve needs TROI_ADMIN_DATABASE_URL (or DATABASE_URL) and a TROI_SECRET_KEY of 32+ chars")
    _say("preparing database")
    urls = prepare_hosted_database(admin_url, secret)
    os.environ.update(urls)
    from .config import get_settings

    settings = get_settings()  # validates the hosted posture before anything listens
    port = str(args.port or os.environ.get("PORT", "8000"))
    env = {**os.environ}
    procs = [
        subprocess.Popen([sys.executable, "-m", "uvicorn", "troi_api.main:app_factory", "--factory", "--host", "0.0.0.0",  # noqa: S104 - container
                          "--port", port, "--proxy-headers", "--forwarded-allow-ips", "*"], env=env),
        subprocess.Popen([sys.executable, "-m", "troi_worker"], env=env),
    ]
    if settings.demo_mode:
        def _seed() -> None:
            try:
                seed(urls, args.journeys)
            except Exception as exc:  # noqa: BLE001 - seeding failure must not take the site down
                _say(f"demo seeding failed: {type(exc).__name__}: {exc}")
        threading.Thread(target=_seed, daemon=True).start()
    _say(f"serving on port {port} ({settings.env})")
    try:
        while all(p.poll() is None for p in procs):
            time.sleep(2)
    finally:
        for p in procs:
            p.terminate()
    raise SystemExit(next((p.returncode for p in procs if p.returncode), 1))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="troi", description="Transaction ROI developer commands")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("dev", help="start database, migrate, seed and run API + worker")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--journeys", type=int, default=600)
    p.add_argument("--build-web", action="store_true")
    p.set_defaults(fn=cmd_dev)
    p = sub.add_parser("seed", help="create demo workspaces")
    p.add_argument("--reset", action="store_true", help="drop and recreate the local demo database first")
    p.add_argument("--journeys", type=int, default=600)
    p.set_defaults(fn=cmd_seed)
    sub.add_parser("migrate", help="apply database migrations").set_defaults(fn=cmd_migrate)
    p = sub.add_parser("api", help="run the API server")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.set_defaults(fn=cmd_api)
    sub.add_parser("worker", help="run the background worker").set_defaults(fn=cmd_worker)
    sub.add_parser("fixtures", help="run all policy pack fixtures").set_defaults(fn=cmd_fixtures)
    p = sub.add_parser("serve", help="hosted entry point: migrate, start API + worker, seed demo data if enabled")
    p.add_argument("--port", type=int, default=None)
    p.add_argument("--journeys", type=int, default=300)
    p.set_defaults(fn=cmd_serve)
    p = sub.add_parser("benchmark", help="offline outcome and allocation benchmark on held-out synthetic data")
    p.add_argument("--journeys", type=int, default=1200)
    p.add_argument("--seed", type=int, default=2027)
    p.add_argument("--out", default=str(ROOT / "docs" / "benchmarks"))
    p.set_defaults(fn=cmd_benchmark)
    args = parser.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
