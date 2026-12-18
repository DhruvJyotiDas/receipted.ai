"""Reusable queries."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Select, func, select

from . import models as m


def latest_decisions(cutoff: datetime | None = None, tx_ids: list[str] | None = None) -> Select:
    """Latest decision per transaction recorded at or before ``cutoff``."""
    sub = select(m.Decision.transaction_id, func.max(m.Decision.revision).label("rev")).group_by(m.Decision.transaction_id)
    if cutoff is not None:
        sub = sub.where(m.Decision.recorded_at <= cutoff)
    if tx_ids is not None:
        sub = sub.where(m.Decision.transaction_id.in_(tx_ids))
    sq = sub.subquery()
    return select(m.Decision).join(sq, (m.Decision.transaction_id == sq.c.transaction_id) & (m.Decision.revision == sq.c.rev))
