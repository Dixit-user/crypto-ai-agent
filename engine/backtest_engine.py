"""Historical futures backtesting engine (USDT-M perpetual only).

Wraps the realistic grid simulator in ``backtester.grid`` so the public
``BacktestResult`` contract used by the API stays stable. Costs include
round-trip fees, entry/exit slippage and 8-hour funding.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from backtester.grid import simulate_detailed
from config import constants as C
from utils.helpers import safe_div


@dataclass
class BacktestTrade:
    """Result of a single backtested trade."""

    symbol: str
    market_type: str
    direction: str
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
    outcome: str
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
    period_start: datetime | None
    period_end: datetime | None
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


def _candle_time(value: Any) -> datetime:
    try:
        ts_ms = int(value)
        if ts_ms < 10**11:
            ts_ms *= 1000
        return datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return datetime.now(timezone.utc)


def _empty_result(symbol: str, candles_1m: list[dict[str, Any]] | None = None,
                  strategy_type: str = "momentum") -> BacktestResult:
    candles = candles_1m or []
    period_start = _candle_time(candles[0].get("time")) if candles else None
    period_end = _candle_time(candles[-1].get("time")) if candles else None
    return BacktestResult(
        symbol=symbol,
        market_type="futures",
        strategy_type=strategy_type,
        period_start=period_start,
        period_end=period_end,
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


def run_backtest(
    symbol: str,
    candles_1m: list[dict[str, Any]],
    strategy_func: Callable[..., Any] | None = None,
    account_balance_usdt: float = 10_000.0,
    risk_per_trade_pct: float = 1.0,
    max_leverage: float = 10.0,
    taker_fee_pct: float = C.BACKTEST_FEE_PER_SIDE_PCT / 100.0,
    slippage_pct: float = C.BACKTEST_SLIPPAGE_PCT / 100.0,
    funding_rate: float = C.BACKTEST_FUNDING_RATE_8H_PCT / 100.0,
    min_rr: float = 2.0,
    min_tqs: float = 70.0,
) -> BacktestResult:
    """Run a realistic backtest on 1-minute futures candles.

    ``strategy_func``/``min_tqs`` are accepted for backwards compatibility; the
    simulator uses the deterministic futures momentum strategy so results are
    reproducible and free of look-ahead bias. The grid's min reward/risk is 2.0
    and ``min_rr`` cannot lower that floor.
    """
    if len(candles_1m) < 300:
        return _empty_result(symbol, candles_1m)
    _ = strategy_func, min_rr, min_tqs
    detailed = simulate_detailed(
        candles_1m,
        min_rvol=1.0,
        atr_1m_max_pct=1.5,
        atr_stop_multiplier=1.5,
        fee_per_side_pct=float(taker_fee_pct) * 100.0,
        slippage_pct=float(slippage_pct) * 100.0,
        funding_rate_8h_pct=float(funding_rate) * 100.0,
        risk_per_trade_pct=float(risk_per_trade_pct),
        starting_balance=float(account_balance_usdt),
        max_leverage=float(max_leverage),
    )
    raw_trades = detailed.pop("trades", [])
    trades: list[BacktestTrade] = []
    for item in raw_trades:
        exit_reason = str(item.get("exit_reason", "EXPIRED"))
        outcome = exit_reason if exit_reason in {"SL_HIT", "T1_HIT", "T2_HIT", "EXPIRED"} else "EXPIRED"
        trades.append(BacktestTrade(
            symbol=symbol,
            market_type="futures",
            direction=str(item.get("direction", "LONG")),
            strategy_type="momentum",
            entry_time=_candle_time(item.get("entry_time")),
            exit_time=_candle_time(item.get("exit_time")),
            entry_price=float(item.get("entry_price", 0.0)),
            exit_price=float(item.get("exit_price", 0.0)),
            stop_loss=float(item.get("stop_loss", 0.0)),
            target_1=float(item.get("target_1", 0.0)),
            target_2=float(item.get("target_2", 0.0)),
            position_size_usdt=float(item.get("position_size_usdt", 0.0)),
            position_size_qty=float(item.get("position_size_qty", 0.0)),
            leverage=float(item.get("leverage", 1.0)),
            risk_reward=float(item.get("risk_reward", 0.0)),
            entry_fee_usdt=float(item.get("entry_fee_usdt", 0.0)),
            exit_fee_usdt=float(item.get("exit_fee_usdt", 0.0)),
            slippage_usdt=float(item.get("slippage_usdt", 0.0)),
            funding_cost_usdt=float(item.get("funding_cost_usdt", 0.0)),
            gross_pnl_usdt=float(item.get("gross_pnl_usdt", 0.0)),
            net_pnl_usdt=float(item.get("net_pnl_usdt", 0.0)),
            pnl_pct=float(item.get("pnl_pct", 0.0)),
            outcome=outcome,
            max_favorable_excursion_pct=float(item.get("max_favorable_excursion_pct", 0.0)),
            max_adverse_excursion_pct=float(item.get("max_adverse_excursion_pct", 0.0)),
            duration_minutes=float(item.get("duration_minutes", 0.0)),
            pattern_confirms=False,
            pattern_conflict=False,
            late_entry=False,
        ))
    if not trades:
        return _empty_result(symbol, candles_1m)
    wins = int(detailed.get("wins", 0))
    losses = int(detailed.get("losses", 0))
    gross_profit = sum(t.net_pnl_usdt for t in trades if t.net_pnl_usdt > 0)
    gross_loss = abs(sum(t.net_pnl_usdt for t in trades if t.net_pnl_usdt < 0))
    expired = sum(1 for t in trades if t.outcome == "EXPIRED")
    avg_hold = sum(t.duration_minutes for t in trades) / len(trades) if trades else 0.0
    durations = [t.duration_minutes for t in trades if t.duration_minutes]
    net_pnl = float(detailed.get("net_pnl_usdt", 0.0))
    return BacktestResult(
        symbol=symbol,
        market_type="futures",
        strategy_type="momentum",
        period_start=_candle_time(candles_1m[0].get("time")),
        period_end=_candle_time(candles_1m[-1].get("time")),
        total_signals=len(trades),
        filled_trades=len(trades),
        expired_signals=expired,
        rejected_signals=0,
        wins=wins,
        losses=losses,
        win_rate_pct=float(detailed.get("win_rate_pct", 0.0)),
        gross_profit_usdt=round(gross_profit, 4),
        gross_loss_usdt=round(gross_loss, 4),
        net_pnl_usdt=round(net_pnl, 4),
        total_pnl_pct=round(safe_div(net_pnl, float(account_balance_usdt)) * 100.0, 4),
        profit_factor=float(detailed.get("profit_factor", 0.0)),
        expectancy_usdt=float(detailed.get("expectancy_usdt", 0.0)),
        max_drawdown_pct=float(detailed.get("max_drawdown_pct", 0.0)),
        average_r_multiple=float(detailed.get("average_r_multiple", 0.0)),
        average_hold_minutes=round(avg_hold, 2),
        fill_rate_pct=100.0,
        total_fees_usdt=float(detailed.get("total_fees_usdt", 0.0)),
        total_slippage_usdt=float(detailed.get("total_slippage_usdt", 0.0)),
        total_funding_usdt=float(detailed.get("total_funding_usdt", 0.0)),
        trades=trades,
    )


__all__ = ["BacktestResult", "BacktestTrade", "run_backtest"]
