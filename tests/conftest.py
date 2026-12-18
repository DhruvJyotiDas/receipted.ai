"""Test fixtures. Database tests run against a real PostgreSQL 16 cluster (pgserver) with the production migrations,
row-level security and the non-owner runtime roles."""

from __future__ import annotations

import os
import secrets
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PGDATA = ROOT / "var" / "pgtest"


@pytest.fixture(scope="session")
def pg() -> Iterator[dict[str, str]]:
    from alembic import command
    from alembic.config import Config
    from troi_core import devdb

    server = devdb.start(PGDATA, keep_running=True)
    name = f"troi_test_{secrets.token_hex(4)}"
    devdb.ensure_database(server, name)
    urls = devdb.urls(server, name)
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.attributes["url"] = urls["TROI_ADMIN_DATABASE_URL"]
    command.upgrade(cfg, "head")
    os.environ.update(urls)
    os.environ.setdefault("TROI_ENV", "test")
    os.environ["TROI_DEMO_PASSWORD"] = "test-password-1234"
    yield urls
    from troi_core.db.session import engine_for

    for url in urls.values():
        engine_for(url).dispose()
    try:
        devdb.drop_database(server, name)
    except Exception:  # noqa: BLE001 - leftover test databases are harmless
        pass


@pytest.fixture()
def app_url(pg: dict[str, str]) -> str:
    return pg["TROI_DATABASE_URL"]


@pytest.fixture()
def worker_url(pg: dict[str, str]) -> str:
    return pg["TROI_WORKER_DATABASE_URL"]
