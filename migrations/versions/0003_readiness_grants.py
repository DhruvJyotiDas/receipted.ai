"""Let the runtime roles read the migration version for readiness checks.

Revision ID: 0003
Revises: 0002
"""

from __future__ import annotations

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for role in ("troi_app", "troi_worker"):
        op.execute(f"grant select on alembic_version to {role}")


def downgrade() -> None:
    for role in ("troi_app", "troi_worker"):
        op.execute(f"revoke select on alembic_version from {role}")
