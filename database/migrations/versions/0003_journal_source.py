"""Add journal source (AUTO paper records vs MANUAL fills).

Revision ID: 0003_journal_source
Revises: 0002_widen_symbol_assets
Create Date: 2026-12-08
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003_journal_source"
down_revision: Union[str, None] = "0002_widen_symbol_assets"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "trade_journal",
        sa.Column("source", sa.String(10), nullable=False, server_default="MANUAL"),
    )


def downgrade() -> None:
    op.drop_column("trade_journal", "source")
