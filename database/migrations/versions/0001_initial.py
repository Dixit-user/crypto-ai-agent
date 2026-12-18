"""Initial schema + TimescaleDB hypertables.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-02
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "symbols_metadata",
        sa.Column("symbol", sa.String(20), primary_key=True),
        sa.Column("base_asset", sa.String(10), nullable=False),
        sa.Column("quote_asset", sa.String(10), nullable=False),
        sa.Column("min_qty", sa.Numeric(20, 8), nullable=False),
        sa.Column("tick_size", sa.Numeric(20, 8), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
    )

    op.create_table(
        "candles_1m",
        sa.Column("time", sa.DateTime(), nullable=False),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("open", sa.Numeric(20, 8), nullable=False),
        sa.Column("high", sa.Numeric(20, 8), nullable=False),
        sa.Column("low", sa.Numeric(20, 8), nullable=False),
        sa.Column("close", sa.Numeric(20, 8), nullable=False),
        sa.Column("volume", sa.Numeric(20, 8), nullable=False),
        sa.Column("quote_volume", sa.Numeric(20, 8), nullable=False),
        sa.Column("trades_count", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("time", "symbol"),
    )

    op.create_table(
        "derivatives_metrics",
        sa.Column("time", sa.DateTime(), nullable=False),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("open_interest", sa.Numeric(20, 8), nullable=False),
        sa.Column("funding_rate", sa.Numeric(20, 10), nullable=False),
        sa.Column("taker_buy_volume", sa.Numeric(20, 8), nullable=False),
        sa.Column("taker_sell_volume", sa.Numeric(20, 8), nullable=False),
        sa.Column("cvd", sa.Numeric(20, 8), nullable=False),
        sa.PrimaryKeyConstraint("time", "symbol"),
    )

    op.create_table(
        "signals_and_predictions",
        sa.Column("signal_id", postgresql.UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("timestamp", sa.DateTime(), nullable=False),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("direction", sa.String(10), nullable=False),
        sa.Column("strategy_type", sa.String(30), nullable=False),
        sa.Column("entry_zone_min", sa.Numeric(20, 8), nullable=False),
        sa.Column("entry_zone_max", sa.Numeric(20, 8), nullable=False),
        sa.Column("stop_loss", sa.Numeric(20, 8), nullable=False),
        sa.Column("target_1", sa.Numeric(20, 8), nullable=False),
        sa.Column("target_2", sa.Numeric(20, 8), nullable=False),
        sa.Column("risk_reward", sa.Numeric(5, 2), nullable=False),
        sa.Column("tqs_score", sa.Integer(), nullable=False),
        sa.Column("probability_pct", sa.Integer(), nullable=False),
        sa.Column("position_size_usdt", sa.Numeric(20, 2), nullable=True),
        sa.Column("leverage", sa.Numeric(5, 2), nullable=True),
        sa.Column("reasoning", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), server_default="ACTIVE"),
        sa.Column("outcome", sa.String(20), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
    )
    op.create_index("idx_signals_timestamp", "signals_and_predictions", [sa.text("timestamp DESC")])
    op.create_index("idx_signals_symbol", "signals_and_predictions", ["symbol"])
    op.create_index("idx_signals_status", "signals_and_predictions", ["status"])

    op.create_table(
        "trade_journal",
        sa.Column("trade_id", postgresql.UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("signal_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("user_entry_price", sa.Numeric(20, 8), nullable=True),
        sa.Column("user_exit_price", sa.Numeric(20, 8), nullable=True),
        sa.Column("actual_pnl_pct", sa.Numeric(10, 4), nullable=True),
        sa.Column("slippage_pct", sa.Numeric(10, 4), nullable=True),
        sa.Column("execution_time", sa.DateTime(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["signal_id"], ["signals_and_predictions.signal_id"],
                                ondelete="SET NULL"),
    )

    op.create_table(
        "system_logs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("timestamp", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("module", sa.String(50), nullable=False),
        sa.Column("level", sa.String(10), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
    )
    op.create_index("idx_logs_timestamp", "system_logs", [sa.text("timestamp DESC")])
    op.create_index("idx_logs_module", "system_logs", ["module"])

    # Optional TimescaleDB conversion; plain PostgreSQL continues to work.
    op.execute(
        """
        DO $$
        BEGIN
            PERFORM create_hypertable('candles_1m', 'time', if_not_exists => TRUE);
            PERFORM create_hypertable('derivatives_metrics', 'time', if_not_exists => TRUE);
        EXCEPTION WHEN undefined_function THEN
            RAISE NOTICE 'TimescaleDB extension not installed - using plain PostgreSQL tables';
        END $$;
        """
    )


def downgrade() -> None:
    op.drop_table("system_logs")
    op.drop_table("trade_journal")
    op.drop_table("signals_and_predictions")
    op.drop_table("derivatives_metrics")
    op.drop_table("candles_1m")
    op.drop_table("symbols_metadata")
