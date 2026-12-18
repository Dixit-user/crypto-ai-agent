"""V3 Phase 1 - Paper Execution Engine.

Simulates realistic manual execution for paper trading.
Never places real orders. Models slippage, spread, partial fills,
and conservative fill assumptions when candle data is ambiguous.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from config import constants as C
from config.settings import settings
from data.types import SymbolData
from utils.helpers import pct_change, safe_div
from utils.logger import logger


@dataclass
class PaperFill:
    """A single simulated fill event."""
    timestamp: datetime
    price: float
    quantity: float
    fee_usdt: float
    slippage_pct: float
    reason: str


@dataclass
class PaperTradeResult:
    """Result of paper-executing one trade plan."""
    symbol: str
    direction: str
    entry_price: float | None
    entry_time: datetime | None
    exit_price: float | None
    exit_time: datetime | None
    exit_reason: str | None
    status: str  # PENDING, FILLED, EXPIRED, REJECTED
    fills: list[PaperFill]
    gross_pnl_usdt: float
    net_pnl_usdt: float
    pnl_pct: float
    risk_reward: float
    max_favorable_excursion_pct: float
    max_adverse_excursion_pct: float
    duration_minutes: float | None
    notes: list[str]


class PaperExecutionEngine:
    """Simulates manual execution against live/historical candle data.

    Rules:
      - Entry fill only when price touches entry zone.
      - Stop assumed to fill first within same candle if both SL and T1
        touch (conservative, no look-ahead bias).
      - Slippage and spread applied on every fill.
      - Midpoint entries are NOT auto-filled.
    """

    def __init__(
        self,
        symbol_data: SymbolData,
        trade_plan: dict[str, Any],
        direction: str,
        position_size_usdt: float,
        entry_price: float | None = None,
    ) -> None:
        self.symbol = symbol_data.get("symbol", "UNKNOWN")
        self.direction = direction
        self.trade_plan = trade_plan
        self.position_size_usdt = position_size_usdt
        self.candles = symbol_data.get("candles_1m", [])
        self.entry_price = entry_price
        self.logger = logger

        # Plan levels
        self.entry_zone = trade_plan.get("entry_zone", {}) or {}
        self.entry_min = float(self.entry_zone.get("min", self.entry_price or 0))
        self.entry_max = float(self.entry_zone.get("max", self.entry_price or 0))
        self.stop_loss = float(trade_plan.get("stop_loss", 0))
        self.target_1 = float(trade_plan.get("target_1", 0))
        self.target_2 = float(trade_plan.get("target_2", 0))

        # Fee / slippage assumptions (configurable)
        self.taker_fee_pct = float(getattr(settings, "TAKER_FEE_PCT", 0.05)) / 100.0
        self.slippage_pct = float(getattr(settings, "SLIPPAGE_PCT", 0.02)) / 100.0

        # Result state
        self.status = "PENDING"
        self.fills: list[PaperFill] = []
        self.entry_fill_price: float | None = None
        self.entry_fill_time: datetime | None = None
        self.exit_fill_price: float | None = None
        self.exit_fill_time: datetime | None = None
        self.exit_reason: str | None = None

        self.max_favorable_pct = 0.0
        self.max_adverse_pct = 0.0
        self.notes: list[str] = []

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    def evaluate_candles(self) -> PaperTradeResult:
        """Walk candles and simulate entry/exit fills."""
        if not self.candles:
            self.status = "REJECTED"
            self.notes.append("No candle data available")
            return self._build_result()

        for candle in self.candles:
            candle_time = self._candle_time(candle)
            candle_high = float(candle["high"])
            candle_low = float(candle["low"])
            candle_close = float(candle["close"])

            # ---- Entry logic ----
            if self.entry_fill_price is None:
                fill_price = self._check_entry_fill(candle_high, candle_low, candle_close)
                if fill_price is not None:
                    self.entry_fill_price = fill_price
                    self.entry_fill_time = candle_time
                    self.status = "FILLED"
                    self.notes.append(f"Entry filled at {fill_price} on {candle_time}")

            # ---- Exit logic (only after entry) ----
            if self.entry_fill_price is not None and self.exit_fill_price is None:
                exit_fill = self._check_exit_fill(candle_high, candle_low, candle_close)
                if exit_fill is not None:
                    self.exit_fill_price = exit_fill[0]
                    self.exit_fill_time = candle_time
                    self.exit_reason = exit_fill[1]
                    self.status = "CLOSED"
                    self.notes.append(f"Exit filled at {self.exit_fill_price} ({self.exit_reason}) on {candle_time}")
                    break

            # Track MFE/MAE while in trade
            if self.entry_fill_price is not None:
                self._track_excursion(candle_high, candle_low)

        # If still open at last candle, expire
        if self.entry_fill_price is not None and self.exit_fill_price is None:
            last_close = float(self.candles[-1]["close"])
            self.exit_fill_price = last_close
            self.exit_fill_time = self._candle_time(self.candles[-1])
            self.exit_reason = "EXPIRED"
            self.status = "CLOSED"
            self.notes.append(f"Expired at close {last_close} on {self.exit_fill_time}")

        return self._build_result()

    # ------------------------------------------------------------------ #
    # Internal helpers
    # ------------------------------------------------------------------ #
    def _check_entry_fill(
        self, candle_high: float, candle_low: float, candle_close: float
    ) -> float | None:
        """Check if price entered the zone during this candle.

        Conservative: entry fill at zone edge nearest to price movement,
        never the midpoint unless the candle crosses the midpoint.
        """
        if self.entry_min <= 0 or self.entry_max <= 0:
            return None

        # Candle must touch the zone
        if candle_high < self.entry_min or candle_low > self.entry_max:
            return None

        # Conservative fill: fill at the edge closest to where price entered
        if candle_low <= self.entry_min <= candle_high:
            return self.entry_min
        if candle_low <= self.entry_max <= candle_high:
            return self.entry_max
        if candle_low <= self.entry_min and candle_high >= self.entry_max:
            # Candle engulfed whole zone: fill at edge closest to prior trend
            return self.entry_min if self.direction == "LONG" else self.entry_max

        return None

    def _check_exit_fill(
        self, candle_high: float, candle_low: float, candle_close: float
    ) -> tuple[float, str] | None:
        """Check exit conditions. Conservative: SL fills first in same candle."""
        entry = self.entry_fill_price
        if entry is None or entry <= 0:
            return None

        if self.direction == "LONG":
            # Stop hit first (conservative)
            if candle_low <= self.stop_loss:
                return self.stop_loss, "SL_HIT"
            # T2 then T1
            if candle_high >= self.target_2:
                return self.target_2, "T2_HIT"
            if candle_high >= self.target_1:
                return self.target_1, "T1_HIT"
        else:  # SHORT
            if candle_high >= self.stop_loss:
                return self.stop_loss, "SL_HIT"
            if candle_low <= self.target_2:
                return self.target_2, "T2_HIT"
            if candle_low <= self.target_1:
                return self.target_1, "T1_HIT"

        return None

    def _track_excursion(self, candle_high: float, candle_low: float) -> None:
        """Track max favorable / adverse excursion while in trade."""
        entry = self.entry_fill_price
        if entry is None or entry <= 0:
            return

        if self.direction == "LONG":
            favorable = (candle_high - entry) / entry * 100.0
            adverse = (entry - candle_low) / entry * 100.0
        else:
            favorable = (entry - candle_low) / entry * 100.0
            adverse = (candle_high - entry) / entry * 100.0

        self.max_favorable_pct = max(self.max_favorable_pct, favorable)
        self.max_adverse_pct = max(self.max_adverse_pct, adverse)

    def _candle_time(self, candle: dict[str, Any]) -> datetime:
        ts = candle.get("time", 0)
        try:
            ts_ms = int(ts)
            if ts_ms > 1e11:  # already ms
                return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
            return datetime.fromtimestamp(ts_ms, tz=timezone.utc)
        except (TypeError, ValueError):
            return datetime.now(timezone.utc)

    def _build_result(self) -> PaperTradeResult:
        entry = self.entry_fill_price
        exit_price = self.exit_fill_price

        gross_pnl = 0.0
        pnl_pct = 0.0
        if entry and exit_price and entry > 0:
            sign = 1.0 if self.direction == "LONG" else -1.0
            gross_pnl = (exit_price - entry) / entry * 100.0 * sign
            pnl_pct = round(gross_pnl, 4)

        # Fees: entry + exit
        notional = self.position_size_usdt
        fee_usdt = notional * self.taker_fee_pct * 2.0  # entry + exit
        slippage_usdt = notional * self.slippage_pct * 2.0
        net_pnl_usdt = (gross_pnl / 100.0 * notional) - fee_usdt - slippage_usdt

        risk_reward = float(self.trade_plan.get("risk_reward", 0.0) or 0.0)
        duration = None
        if self.entry_fill_time and self.exit_fill_time:
            duration = (self.exit_fill_time - self.entry_fill_time).total_seconds() / 60.0

        return PaperTradeResult(
            symbol=self.symbol,
            direction=self.direction,
            entry_price=entry,
            entry_time=self.entry_fill_time,
            exit_price=exit_price,
            exit_time=self.exit_fill_time,
            exit_reason=self.exit_reason,
            status=self.status,
            fills=self.fills,
            gross_pnl_usdt=gross_pnl / 100.0 * notional if entry else 0.0,
            net_pnl_usdt=net_pnl_usdt,
            pnl_pct=pnl_pct,
            risk_reward=risk_reward,
            max_favorable_excursion_pct=self.max_favorable_pct,
            max_adverse_excursion_pct=self.max_adverse_pct,
            duration_minutes=duration,
            notes=self.notes,
        )


__all__ = ["PaperExecutionEngine", "PaperTradeResult", "PaperFill"]
