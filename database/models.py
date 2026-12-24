"""SQLAlchemy 2.0 models matching the blueprint schema."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, func
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class SymbolMetadata(Base):
    __tablename__ = "symbols_metadata"

    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    # Binance base assets can exceed 10 chars (e.g. BROCCOLI714).
    base_asset: Mapped[str] = mapped_column(String(30), nullable=False)
    quote_asset: Mapped[str] = mapped_column(String(30), nullable=False)
    min_qty: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    tick_size: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class Candle1m(Base):
    __tablename__ = "candles_1m"

    time: Mapped[datetime] = mapped_column(DateTime, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    open: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    high: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    low: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    close: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    volume: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    quote_volume: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    trades_count: Mapped[int] = mapped_column(Integer, nullable=False)


class DerivativesMetric(Base):
    __tablename__ = "derivatives_metrics"

    time: Mapped[datetime] = mapped_column(DateTime, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    open_interest: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    funding_rate: Mapped[float] = mapped_column(Numeric(20, 10), nullable=False)
    taker_buy_volume: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    taker_sell_volume: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    cvd: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)


class Signal(Base):
    __tablename__ = "signals_and_predictions"

    signal_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    timestamp: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    direction: Mapped[str] = mapped_column(String(10), nullable=False)
    strategy_type: Mapped[str] = mapped_column(String(30), nullable=False)
    entry_zone_min: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    entry_zone_max: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    stop_loss: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    target_1: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    target_2: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    risk_reward: Mapped[float] = mapped_column(Numeric(5, 2), nullable=False)
    tqs_score: Mapped[int] = mapped_column(Integer, nullable=False)
    probability_pct: Mapped[int] = mapped_column(Integer, nullable=False)
    position_size_usdt: Mapped[float | None] = mapped_column(Numeric(20, 2), nullable=True)
    leverage: Mapped[float | None] = mapped_column(Numeric(5, 2), nullable=True)
    reasoning: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE", index=True)
    outcome: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class TradeJournal(Base):
    __tablename__ = "trade_journal"

    trade_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    signal_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("signals_and_predictions.signal_id", ondelete="SET NULL"),
        nullable=True,
    )
    user_entry_price: Mapped[float | None] = mapped_column(Numeric(20, 8), nullable=True)
    user_exit_price: Mapped[float | None] = mapped_column(Numeric(20, 8), nullable=True)
    actual_pnl_pct: Mapped[float | None] = mapped_column(Numeric(10, 4), nullable=True)
    slippage_pct: Mapped[float | None] = mapped_column(Numeric(10, 4), nullable=True)
    execution_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # AUTO = written by the agent for every published signal (paper record),
    # MANUAL = the user's real fill. Kept separate so paper results never
    # masquerade as executed trades.
    source: Mapped[str] = mapped_column(String(10), default="MANUAL")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class SystemLog(Base):
    __tablename__ = "system_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime, default=func.now(), index=True)
    module: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    level: Mapped[str] = mapped_column(String(10), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)


class ScanAudit(Base):
    """Per-scan audit (Task 1): summary + per-symbol rows with reason codes.

    Rows are stored as JSON text to stay portable across plain Postgres/Timescale
    and to avoid schema churn while the audit fields evolve.
    """

    __tablename__ = "scan_audits"

    scan_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    summary_json: Mapped[str] = mapped_column(Text, nullable=False)
    rows_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class ExecutionEvent(Base):
    """Audit trail for live/dry-run execution lifecycle events."""

    __tablename__ = "execution_events"

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    timestamp: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    symbol: Mapped[str | None] = mapped_column(String(20), nullable=True)
    intent_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())


Index("idx_signals_timestamp", Signal.timestamp.desc())
Index("idx_signals_symbol", Signal.symbol)
Index("idx_signals_status", Signal.status)
Index("idx_logs_timestamp", SystemLog.timestamp.desc())
Index("idx_logs_module", SystemLog.module)


Index("idx_scan_audits_timestamp", ScanAudit.timestamp.desc())
Index("idx_execution_events_timestamp", ExecutionEvent.timestamp.desc())


__all__ = ["Base", "SymbolMetadata", "Candle1m", "DerivativesMetric", "Signal", "TradeJournal", "SystemLog", "ScanAudit", "ExecutionEvent"]
