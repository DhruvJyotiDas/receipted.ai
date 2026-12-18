"""Alembic environment. Migrations always run with the owner/admin URL, never the runtime role."""

from __future__ import annotations

import os

from alembic import context
from sqlalchemy import create_engine

from troi_core.db.models import Base
from troi_core.db.session import _normalize

target_metadata = Base.metadata


def run() -> None:
    url = context.config.attributes.get("url") or os.environ.get("TROI_ADMIN_DATABASE_URL")
    if not url:
        raise RuntimeError("TROI_ADMIN_DATABASE_URL is required for migrations")
    engine = create_engine(_normalize(url))
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    raise RuntimeError("offline migrations are not supported")
run()
