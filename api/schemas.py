"""Pydantic response/request models for the dashboard API."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class EntryZone(BaseModel):
    min: float
    max: float


class SignalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    signal_id: str
    timestamp: datetime | str
    symbol: str
    direction: str
    strategy_type: str
    entry_zone: EntryZone | dict[str, float]
    stop_loss: float
    target_1: float
    target_2: float
    risk_reward: float | str
    tqs_score: int
    probability_pct: int
    position_size_usdt: float | None = None
    leverage: float | None = None
    reasoning: str | None = None
    status: str = "ACTIVE"
    mos: float | None = None
    outcome: str | None = None


class SignalList(BaseModel):
    count: int
    signals: list[SignalResponse]


class StatusUpdate(BaseModel):
    status: str
    outcome: str | None = None


class JournalCreate(BaseModel):
    signal_id: str | None = None
    user_entry_price: float | None = None
    user_exit_price: float | None = None
    actual_pnl_pct: float | None = None
    slippage_pct: float | None = None
    execution_time: datetime | str | None = None
    notes: str | None = None
    source: str | None = None


class JournalUpdate(BaseModel):
    user_entry_price: float | None = None
    user_exit_price: float | None = None
    actual_pnl_pct: float | None = None
    slippage_pct: float | None = None
    execution_time: datetime | str | None = None
    notes: str | None = None
    source: str | None = None


class JournalResponse(BaseModel):
    trade_id: str
    signal_id: str | None = None
    user_entry_price: float | None = None
    user_exit_price: float | None = None
    actual_pnl_pct: float | None = None
    slippage_pct: float | None = None
    execution_time: datetime | str | None = None
    notes: str | None = None
    source: str = "MANUAL"
    created_at: datetime | str | None = None


class MarketOverview(BaseModel):
    status: str
    total_symbols: int
    opportunities: int
    btc_change_1m_pct: float
    circuit_breaker_paused: bool
    circuit_breaker_reason: str
    last_scan_at: str | None = None
    output_top_n: int = 5
    top_symbols: list[dict[str, Any]] = Field(default_factory=list)


class SymbolSnapshot(BaseModel):
    symbol: str
    current_price: float
    direction: str | None = None
    strategy_type: str | None = None
    mos: float | None = None
    tqs_score: int | None = None
    rvol: float | None = None
    rsi: float | None = None
    atr_1m: float | None = None
    atr_3m: float | None = None
    vwap: float | None = None
    spread_pct: float | None = None
    bid_ask_imbalance: float | None = None
    funding_rate: float | None = None
    oi_change_pct: float | None = None
    negative_news_detected: bool = False
    macro_event_soon: bool = False


class CandleResponse(BaseModel):
    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float


class HealthResponse(BaseModel):
    status: str
    version: str = "2.0.0"
    mode: str = "manual-execution"
    redis: bool = False
    database: bool = False
    websocket_connected: bool = False
    uptime_seconds: float | None = None
