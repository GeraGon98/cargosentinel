"""Add expiration to external events.

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("external_events", sa.Column("expires_at", sa.DateTime(timezone=True)))
    op.create_index("idx_external_events_expires_at", "external_events", ["expires_at"])


def downgrade() -> None:
    op.drop_index("idx_external_events_expires_at", table_name="external_events")
    op.drop_column("external_events", "expires_at")
