"""Add scan_audits (Task 1: per-symbol selection diagnostics).

Revision ID: 0004_scan_audits
Revises: 0003_journal_source
Create Date: 2026-12-09
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004_scan_audits"
down_revision: Union[str, None] = "0003_journal_source"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "scan_audits",
        sa.Column("scan_id", sa.String(40), primary_key=True),
        sa.Column("timestamp", sa.DateTime(), nullable=False),
        sa.Column("summary_json", sa.Text(), nullable=False),
        sa.Column("rows_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
    )
    op.create_index("idx_scan_audits_timestamp", "scan_audits", ["timestamp"])


def downgrade() -> None:
    op.drop_index("idx_scan_audits_timestamp", table_name="scan_audits")
    op.drop_table("scan_audits")
