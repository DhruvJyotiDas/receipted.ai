"""Engines and tenant-scoped sessions.

Every unit of work runs inside one database transaction. ``app.tenant_id`` and ``app.user_id`` are set with
``set_config(..., is_local => true)`` at the start of that transaction, so row-level security policies apply to every
statement and the setting cannot leak to another request through the connection pool.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker


def _normalize(url: str) -> str:
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


@lru_cache(maxsize=8)
def engine_for(url: str) -> Engine:
    return create_engine(_normalize(url), pool_pre_ping=True, pool_size=10, max_overflow=20, future=True)


def _set_context(session: Session, transaction, connection) -> None:  # noqa: ANN001 - SQLAlchemy signature
    tenant = session.info.get("tenant_id")
    user = session.info.get("user_id")
    connection.execute(text("select set_config('app.tenant_id', :t, true), set_config('app.user_id', :u, true)"),
                       {"t": tenant or "", "u": user or ""})


event.listen(Session, "after_begin", _set_context)


@lru_cache(maxsize=8)
def _factory(url: str) -> sessionmaker[Session]:
    return sessionmaker(bind=engine_for(url), expire_on_commit=False, future=True)


@contextmanager
def scoped(url: str, tenant_id: str | None = None, user_id: str | None = None) -> Iterator[Session]:
    """Transactional session bound to a tenant. Commits on success, rolls back on error."""
    session = _factory(url)()
    session.info["tenant_id"] = tenant_id
    session.info["user_id"] = user_id
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


def switch_tenant(session: Session, tenant_id: str | None) -> None:
    """Change the tenant context inside an open transaction (worker processing a job for a tenant)."""
    session.info["tenant_id"] = tenant_id
    session.execute(text("select set_config('app.tenant_id', :t, true)"), {"t": tenant_id or ""})
