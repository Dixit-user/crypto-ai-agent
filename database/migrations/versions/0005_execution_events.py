"""Add execution_events audit table.

Revision ID: 0005_execution_events
Revises: 0004_scan_audits
Create Date: 2026-12-24
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005_execution_events"
down_revision: Union[str, None] = "0004_scan_audits"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "execution_events",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("timestamp", sa.DateTime(), nullable=False),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column("symbol", sa.String(20), nullable=True),
        sa.Column("intent_id", sa.String(64), nullable=True),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
    )
    op.create_index("idx_execution_events_timestamp", "execution_events", ["timestamp"])
    op.create_index("idx_execution_events_event_type", "execution_events", ["event_type"])


def downgrade() -> None:
    op.drop_index("idx_execution_events_event_type", table_name="execution_events")
    op.drop_index("idx_execution_events_timestamp", table_name="execution_events")
    op.drop_table("execution_events")
