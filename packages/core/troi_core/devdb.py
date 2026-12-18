"""Local disposable PostgreSQL cluster for development and tests (no Docker required).

Uses the ``pgserver`` wheel, which bundles PostgreSQL 16 binaries and starts a cluster bound to 127.0.0.1 with
trust authentication. This is a *development* convenience only: production settings refuse it.
Runtime roles ``troi_app`` and ``troi_worker`` are created without ownership or BYPASSRLS.
"""

from __future__ import annotations

from pathlib import Path

from .config import ROOT

DEFAULT_PGDATA = ROOT / "var" / "pgdata"
RUNTIME_ROLES = ("troi_app", "troi_worker")


def start(pgdata: Path = DEFAULT_PGDATA, keep_running: bool = True):
    import pgserver  # dev dependency

    pgdata.mkdir(parents=True, exist_ok=True)
    return pgserver.get_server(pgdata, cleanup_mode=None if keep_running else "stop")


def superuser_uri(server, database: str = "postgres") -> str:
    return server.get_uri(database)


def role_uri(server, role: str, database: str) -> str:
    uri = server.get_uri(database)  # postgresql://postgres:@127.0.0.1:PORT/db
    return uri.replace("postgres:@", f"{role}:@", 1)


def ensure_database(server, database: str) -> None:
    exists = server.psql(f"select 1 from pg_database where datname = '{database}';")
    if "(1 row)" not in exists:
        server.psql(f'create database "{database}";')
    for role in RUNTIME_ROLES:
        server.psql(
            f"do $$ begin if not exists (select from pg_roles where rolname = '{role}') then "
            f"create role {role} login nosuperuser nocreatedb nocreaterole noinherit nobypassrls; end if; end $$;"
        )


def drop_database(server, database: str) -> None:
    if not (database.endswith("_demo") or database.startswith("troi_test")):
        raise RuntimeError(f"refusing to drop {database!r}: only *_demo or troi_test* databases may be reset")
    server.psql(f'drop database if exists "{database}" with (force);')


def urls(server, database: str) -> dict[str, str]:
    return {
        "TROI_ADMIN_DATABASE_URL": superuser_uri(server, database),
        "TROI_DATABASE_URL": role_uri(server, "troi_app", database),
        "TROI_WORKER_DATABASE_URL": role_uri(server, "troi_worker", database),
    }
