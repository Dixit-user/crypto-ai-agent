"""V3 Phase 2 — Historical futures backtesting engine.

Provides walk-forward backtesting for Binance USDT-M perpetual futures.
Simulates realistic execution with slippage, spread, fees, and funding.
No look-ahead bias. No candle repainting.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from config import constants as C
from data.types import SymbolData
from utils.helpers import pct_change, safe_div

from analysis.indicators import atr, ema, rsi, vwap
from analysis.strategies import detect_strategy
from engine.scoring import calculate_tqs


@dataclass
class BacktestTrade:
    """Result of a single backtested trade."""
    symbol: str
    market_type: str
    direction: str  # "LONG" or "SHORT"
    strategy_type: str
    entry_time: datetime
    exit_time: datetime | None
    entry_price: float
    exit_price: float | None
    stop_loss: float
    target_1: float
    target_2: float
    position_size_usdt: float
    position_size_qty: float
    leverage: float
    risk_reward: float
    entry_fee_usdt: float
    exit_fee_usdt: float
    slippage_usdt: float
    funding_cost_usdt: float
    gross_pnl_usdt: float
    net_pnl_usdt: float
    pnl_pct: float
    outcome: str  # "T1_HIT", "T2_HIT", "SL_HIT", "EXPIRED", "OPEN"
    max_favorable_excursion_pct: float
    max_adverse_excursion_pct: float
    duration_minutes: float
    pattern_confirms: bool
    pattern_conflict: bool
    late_entry: bool


@dataclass
class BacktestResult:
    """Complete backtest result for one symbol/strategy."""
    symbol: str
    market_type: str
    strategy_type: str
    period_start: datetime
    period_end: datetime
    total_signals: int
    filled_trades: int
    expired_signals: int
    rejected_signals: int
    wins: int
    losses: int
    win_rate_pct: float
    gross_profit_usdt: float
    gross_loss_usdt: float
    net_pnl_usdt: float
    total_pnl_pct: float
    profit_factor: float
    expectancy_usdt: float
    max_drawdown_pct: float
    average_r_multiple: float
    average_hold_minutes: float
    fill_rate_pct: float
    total_fees_usdt: float
    total_slippage_usdt: float
    total_funding_usdt: float
    trades: list[BacktestTrade]


def _calculate_fee(notional_usdt: float, fee_pct: float) -> float:
    """Calculate trading fee in USDT."""
    return notional_usdt * fee_pct


def _calculate_slippage(notional_usdt: float, slippage_pct: float) -> float:
    """Calculate slippage cost in USDT."""
    return notional_usdt * slippage_pct


def _calculate_funding(notional_usdt: float, funding_rate: float, hours_held: float) -> float:
    """Calculate funding cost for futures positions."""
    # Funding is typically charged every 8 hours
    funding_periods = hours_held / 8.0
    return notional_usdt * funding_rate * funding_periods


def run_backtest(
    symbol: str,
    candles_1m: list[dict[str, Any]],
    strategy_func: callable,
    account_balance_usdt: float = 10000.0,
    risk_per_trade_pct: float = 0.5,
    max_leverage: float = 10.0,
    taker_fee_pct: float = 0.001,  # 0.1%
    slippage_pct: float = 0.0005,  # 0.05%
    funding_rate: float = 0.0001,  # 0.01% per 8h (futures only)
    min_rr: float = 2.0,
    min_tqs: float = 70.0,
) -> BacktestResult:
    """
    Run a backtest on historical candle data.

    Args:
        symbol: Trading symbol
        candles_1m: List of 1-minute candle dicts sorted by time
        strategy_func: Function that takes (data, direction) -> (direction, strategy, confidence, params)
        account_balance_usdt: Starting account balance
        risk_per_trade_pct: Risk per trade as percentage of account
        max_leverage: Maximum leverage allowed (futures only)
        taker_fee_pct: Taker fee as decimal (e.g. 0.001 for 0.1%)
        slippage_pct: Slippage as decimal (e.g. 0.0005 for 0.05%)
        funding_rate: Funding rate per 8 hours (futures only)
        min_rr: Minimum risk/reward ratio
        min_tqs: Minimum TQS score

    Returns:
        BacktestResult with full trade history and metrics
    """
    if len(candles_1m) < 50:
        return _empty_result(symbol, "strategy")

    trades: list[BacktestTrade] = []
    current_balance = account_balance_usdt
    peak_balance = account_balance_usdt
    max_drawdown_pct = 0.0

    for i in range(C.SWING_LOOKBACK, len(candles_1m) - 1):
        # Build data snapshot up to current candle (no look-ahead bias)
        symbol_data = _build_symbol_data(symbol, candles_1m[:i + 1])
        if not symbol_data:
            continue

        # Run strategy detection
        direction, strategy, confidence = detect_strategy(symbol_data, market_regime="neutral")
        if not direction:
            continue

        # Calculate trade parameters
        plan = calculate_trade_parameters(symbol_data, direction)
        if "error" in plan:
            continue

        rr = float(plan.get("risk_reward", 0.0) or 0.0)
        if rr < min_rr:
            continue

        # Calculate TQS
        tqs = calculate_tqs(symbol_data, plan, direction)
        if tqs < min_tqs:
            continue

        # Calculate position size
        entry = float(plan["entry"])
        stop_loss = float(plan["stop_loss"])
        distance_to_sl = abs(entry - stop_loss)
        if distance_to_sl <= 0:
            continue

        risk_amount = account_balance_usdt * (risk_per_trade_pct / 100.0)
        position_size_usdt = risk_amount / (distance_to_sl / entry)
        position_size_qty = position_size_usdt / entry

        # Apply the futures leverage cap.
        leverage = 1.0
        required_leverage = position_size_usdt / account_balance_usdt
        if required_leverage > max_leverage:
            position_size_usdt = account_balance_usdt * max_leverage
            position_size_qty = position_size_usdt / entry
            required_leverage = max_leverage

        # Simulate entry fill (conservative: fill at next candle open)
        next_candle = candles_1m[i + 1]
        entry_fill_price = float(next_candle["open"])
        entry_fill_time = _candle_time(next_candle)

        # Check if entry was reached during this candle
        if direction == "LONG":
            if candle_high < entry:
                continue  # Price never reached entry
            fill_price = max(entry, candle_high)  # Fill at entry or higher
        else:
            if candle_low > entry:
                continue  # Price never reached entry
            fill_price = min(entry, candle_low)  # Fill at entry or lower

        # Calculate entry fees and slippage
        entry_fee = _calculate_fee(position_size_usdt, taker_fee_pct)
        entry_slippage = _calculate_slippage(position_size_usdt, slippage_pct)

        # Walk forward to find exit
        exit_price = None
        exit_time = None
        exit_reason = "EXPIRED"
        max_favorable = 0.0
        max_adverse = 0.0

        for j in range(i + 1, len(candles_1m)):
            candle = candles_1m[j]
            candle_high = float(candle["high"])
            candle_low = float(candle["low"])
            candle_close = float(candle["close"])
            candle_time = _candle_time(candle)

            # Update MFE/MAE
            if direction == "LONG":
                favorable = (candle_high - entry) / entry * 100.0
                adverse = (entry - candle_low) / entry * 100.0
            else:
                favorable = (entry - candle_low) / entry * 100.0
                adverse = (candle_high - entry) / entry * 100.0

            max_favorable = max(max_favorable, favorable)
            max_adverse = max(max_adverse, adverse)

            # Check stop loss first (conservative)
            if direction == "LONG" and candle_low <= stop_loss:
                exit_price = stop_loss
                exit_time = candle_time
                exit_reason = "SL_HIT"
                break
            if direction == "SHORT" and candle_high >= stop_loss:
                exit_price = stop_loss
                exit_time = candle_time
                exit_reason = "SL_HIT"
                break

            # Check targets
            if direction == "LONG":
                if candle_high >= target_2:
                    exit_price = target_2
                    exit_time = candle_time
                    exit_reason = "T2_HIT"
                    break
                if candle_high >= target_1:
                    exit_price = target_1
                    exit_time = candle_time
                    exit_reason = "T1_HIT"
                    break
            else:
                if candle_low <= target_2:
                    exit_price = target_2
                    exit_time = candle_time
                    exit_reason = "T2_HIT"
                    break
                if candle_low <= target_1:
                    exit_price = target_1
                    exit_time = candle_time
                    exit_reason = "T1_HIT"
                    break

        # If no exit found, expire at last candle close
        if exit_price is None:
            exit_price = float(candles_1m[-1]["close"])
            exit_time = _candle_time(candles_1m[-1])
            exit_reason = "EXPIRED"

        # Calculate PnL
        if direction == "LONG":
            gross_pnl_pct = (exit_price - entry_fill_price) / entry_fill_price * 100.0
        else:
            gross_pnl_pct = (entry_fill_price - exit_price) / entry_fill_price * 100.0

        gross_pnl_usdt = gross_pnl_pct / 100.0 * position_size_usdt

        # Calculate exit fees and slippage
        exit_notional = position_size_usdt * (exit_price / entry_fill_price)
        exit_fee = _calculate_fee(exit_notional, taker_fee_pct)
        exit_slippage = _calculate_slippage(exit_notional, slippage_pct)

        # Calculate funding cost (futures only)
        funding_cost = 0.0
        if exit_time:
            hours_held = (exit_time - entry_fill_time).total_seconds() / 3600.0
            funding_cost = _calculate_funding(position_size_usdt, funding_rate, hours_held)

        net_pnl_usdt = gross_pnl_usdt - entry_fee - exit_fee - entry_slippage - exit_slippage - funding_cost
        net_pnl_pct = net_pnl_usdt / position_size_usdt * 100.0

        trade = BacktestTrade(
            symbol=symbol,
            market_type="futures",
            direction=direction,
            entry_time=entry_fill_time,
            exit_time=exit_time,
            entry_price=entry_fill_price,
            exit_price=exit_price,
            stop_loss=stop_loss,
            target_1=target_1,
            target_2=target_2,
            position_size_usdt=position_size_usdt,
            position_size_qty=position_size_qty,
            leverage=leverage,
            risk_reward=rr,
            entry_fee_usdt=entry_fee,
            exit_fee_usdt=exit_fee,
            slippage_usdt=entry_slippage + exit_slippage,
            funding_cost_usdt=funding_cost,
            gross_pnl_usdt=gross_pnl_usdt,
            net_pnl_usdt=net_pnl_usdt,
            pnl_pct=round(net_pnl_pct, 4),
            outcome=exit_reason,
            max_favorable_excursion_pct=round(max_favorable, 4),
            max_adverse_excursion_pct=round(max_adverse, 4),
            duration_minutes=round((exit_time - entry_fill_time).total_seconds() / 60.0, 2) if exit_time else 0.0,
            pattern_confirms=False,  # Will be populated if pattern data available
            pattern_conflict=False,
            late_entry=False,
        )
        trades.append(trade)

        # Update balance
        current_balance += net_pnl_usdt
        peak_balance = max(peak_balance, current_balance)
        if peak_balance > 0:
            max_drawdown_pct = max(max_drawdown_pct, (peak_balance - current_balance) / peak_balance * 100.0)

    return _build_result(symbol, "mixed", candles_1m, trades)


def _build_result(symbol: str, strategy_type: str, candles_1m: list[dict[str, Any]],
                  trades: list[BacktestTrade]) -> BacktestResult:
    """Build backtest result from trade list."""
    if not trades:
        return _empty_result(symbol, strategy_type)

    filled = [t for t in trades if t.status == "CLOSED"]
    wins = [t for t in filled if t.exit_reason in ("T1_HIT", "T2_HIT")]
    losses = [t for t in filled if t.exit_reason == "SL_HIT"]
    expired = [t for t in filled if t.exit_reason == "EXPIRED"]

    gross_profit = sum(t.net_pnl_usdt for t in wins)
    gross_loss = abs(sum(t.net_pnl_usdt for t in losses))
    net_pnl = sum(t.net_pnl_usdt for t in filled)

    win_rate = _rate(len(wins), len(filled))
    profit_factor = round(gross_profit / gross_loss, 2) if gross_loss else gross_profit
    expectancy = round(sum(t.net_pnl_usdt for t in filled) / len(filled), 4) if filled else 0.0

    # Max drawdown
    cumulative = 0.0
    peak = 0.0
    max_dd = 0.0
    for t in trades:
        cumulative += t.net_pnl_usdt
        peak = max(peak, cumulative)
        if peak > 0:
            dd = (peak - cumulative) / peak * 100.0
            max_dd = max(max_dd, dd)

    # Average R multiple
    r_multiples = [
        t.net_pnl_usdt / (abs(t.stop_loss - t.entry_price) / t.entry_price * t.position_size_usdt)
        for t in filled
        if t.stop_loss and t.entry_price and t.position_size_usdt
    ]
    avg_r = round(sum(r_multiples) / len(r_multiples), 4) if r_multiples else 0.0

    # Average hold time
    durations = [t.duration_minutes for t in filled if t.duration_minutes]
    avg_hold = round(sum(durations) / len(durations), 2) if durations else 0.0

    # Fill rate
    total_submitted = len(trades)
    fill_rate = _rate(len(filled), total_submitted)

    # Totals
    total_fees = sum(t.entry_fee_usdt + t.exit_fee_usdt for t in filled)
    total_slippage = sum(t.slippage_usdt for t in filled)
    total_funding = sum(t.funding_cost_usdt for t in filled)

    return BacktestResult(
        symbol=symbol,
        market_type="futures",
        strategy_type=strategy_type,
        period_start=candles_1m[0]["time"] if candles_1m else None,
        period_end=candles_1m[-1]["time"] if candles_1m else None,
        total_signals=len(trades),
        filled_trades=len(filled),
        expired_signals=len(expired),
        rejected_signals=0,  # Not tracked in backtest
        wins=len(wins),
        losses=len(losses),
        win_rate_pct=win_rate,
        gross_profit_usdt=round(gross_profit, 4),
        gross_loss_usdt=round(gross_loss, 4),
        net_pnl_usdt=round(net_pnl, 4),
        total_pnl_pct=round(sum(t.pnl_pct for t in filled), 4),
        profit_factor=profit_factor,
        expectancy_usdt=expectancy,
        max_drawdown_pct=round(max_dd, 4),
        average_r_multiple=avg_r,
        average_hold_minutes=avg_hold,
        fill_rate_pct=fill_rate,
        total_fees_usdt=round(total_fees, 4),
        total_slippage_usdt=round(total_slippage, 4),
        total_funding_usdt=round(total_funding, 4),
        trades=trades,
    )


def _build_result_empty(symbol: str) -> BacktestResult:
    """Return empty result when insufficient data."""
    return BacktestResult(
        symbol=symbol,
        market_type="futures",
        strategy_type="N/A",
        period_start=None,
        period_end=None,
        total_signals=0,
        filled_trades=0,
        expired_signals=0,
        rejected_signals=0,
        wins=0,
        losses=0,
        win_rate_pct=0.0,
        gross_profit_usdt=0.0,
        gross_loss_usdt=0.0,
        net_pnl_usdt=0.0,
        total_pnl_pct=0.0,
        profit_factor=0.0,
        expectancy_usdt=0.0,
        max_drawdown_pct=0.0,
        average_r_multiple=0.0,
        average_hold_minutes=0.0,
        fill_rate_pct=0.0,
        total_fees_usdt=0.0,
        total_slippage_usdt=0.0,
        total_funding_usdt=0.0,
        trades=[],
    )


def _empty_result(symbol: str, reason: str) -> BacktestResult:
    return _build_result_empty(symbol)


def _build_symbol_data(symbol: str, candles: list[dict[str, Any]]) -> dict[str, Any]:
    """Build symbol data dict from candle list for strategy evaluation."""
    if not candles:
        return {}

    current = candles[-1]
    closes = [float(c["close"]) for c in candles]
    highs = [float(c["high"]) for c in candles]
    lows = [float(c["low"]) for c in candles]
    volumes = [float(c.get("volume", 0.0)) for c in candles]

    current_price = closes[-1]
    current_vol = volumes[-1] if volumes else 0.0

    # Calculate indicators using imported functions
    vwap_value = vwap(candles) if candles else current_price
    ema_9_value = ema(closes, 9) if len(closes) >= 9 else current_price
    ema_21_value = ema(closes, 21) if len(closes) >= 21 else current_price
    atr_1m_value = atr(candles, 14) if len(candles) >= 15 else 0.0
    rsi_value = rsi(candles, 14) if len(candles) >= 15 else 50.0

    # RVOL calculation
    if len(volumes) >= 21:
        avg_vol = sum(volumes[-20:]) / 20.0
        rvol = current_vol / avg_vol if avg_vol > 0 else 0.0
    else:
        rvol = 1.0

    # Price changes
    returns_1m = pct_change(current_price, closes[-2]) if len(closes) >= 2 else 0.0
    returns_5m = pct_change(current_price, closes[-6]) if len(closes) >= 6 else 0.0
    returns_15m = pct_change(current_price, closes[-16]) if len(closes) >= 16 else 0.0

    # Support/Resistance distance (simplified)
    nearest_resistance = max(highs[-20:]) if len(highs) >= 20 else current_price
    nearest_support = min(lows[-20:]) if len(lows) >= 20 else current_price
    nearest_res_dist = abs(current_price - nearest_resistance) / current_price * 100.0 if nearest_resistance else 999.0
    nearest_sup_dist = abs(current_price - nearest_support) / current_price * 100.0 if nearest_support else 999.0
    nearest_sr_dist = min(nearest_res_dist, nearest_sup_dist)

    return {
        "symbol": symbol,
        "current_price": current_price,
        "vwap": vwap_value,
        "ema_9": ema_9_value,
        "ema_21": ema_21_value,
        "atr_1m": atr_1m_value,
        "rvol": rvol,
        "return_1m_pct": returns_1m,
        "return_5m_pct": returns_5m,
        "return_15m_pct": returns_15m,
        "spread_pct": 0.05,  # Default spread
        "volume": current_vol,
        "candles_1m": candles,
        "nearest_support_resistance_distance_pct": nearest_sr_dist,
        "rsi": rsi_value,
    }


def _candle_time(candle: dict[str, Any]) -> datetime:
    """Convert candle time to datetime."""
    ts = candle.get("time", 0)
    try:
        ts_ms = int(ts)
        if ts_ms > 1e11:  # milliseconds
            return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
        return datetime.fromtimestamp(ts_ms, tz=timezone.utc)
    except (TypeError, ValueError):
        return datetime.now(timezone.utc)


def _rate(count: int, total: int) -> float:
    return round(count / total * 100.0, 2) if total else 0.0