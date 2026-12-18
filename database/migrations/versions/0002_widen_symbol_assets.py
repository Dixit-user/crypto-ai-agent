"""Widen symbol asset columns for long Binance base assets.

Revision ID: 0002_widen_symbol_assets
Revises: 0001_initial
Create Date: 2026-12-07
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002_widen_symbol_assets"
down_revision: Union[str, None] = "0001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column("symbols_metadata", "base_asset", existing_type=sa.String(10),
                    type_=sa.String(30), existing_nullable=False)
    op.alter_column("symbols_metadata", "quote_asset", existing_type=sa.String(10),
                    type_=sa.String(30), existing_nullable=False)


def downgrade() -> None:
    op.alter_column("symbols_metadata", "quote_asset", existing_type=sa.String(30),
                    type_=sa.String(10), existing_nullable=False)
    op.alter_column("symbols_metadata", "base_asset", existing_type=sa.String(30),
                    type_=sa.String(10), existing_nullable=False)
