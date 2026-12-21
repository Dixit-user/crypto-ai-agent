"""Walk-forward parameter grid for futures 1-minute strategies."""
from __future__ import annotations

from typing import Any, Iterable

from analysis.indicators import atr, ema, macd, rsi
from utils.helpers import aggregate_candles


def _nearest_levels(candles: list[dict[str, Any]], price: float) -> tuple[float, float]:
    window = candles[-240:]
    support = max(
        (float(candle["low"]) for candle in window if float(candle["low"]) < price),
        default=0.0,
    )
    resistance = min(
        (float(candle["high"]) for candle in window if float(candle["high"]) > price),
        default=0.0,
    )
    return support, resistance


def simulate(
    candles: list[dict[str, Any]],
    *,
    min_rvol: float,
    atr_1m_max_pct: float,
    atr_stop_multiplier: float = 1.5,
) -> dict[str, float | int]:
    balance = 10_000.0
    peak = balance
    max_drawdown = 0.0
    trades: list[dict[str, float | str]] = []

    for index in range(260, len(candles) - 1):
        history = candles[max(0, index - 260):index + 1]
        price = float(history[-1]["close"])
        rsi_value = rsi(history, 14)
        macd_line, macd_signal, macd_hist = macd([float(c["close"]) for c in history])
        fast = ema([float(c["close"]) for c in history], 9)
        slow = ema([float(c["close"]) for c in history], 21)

        atr_15m = atr(aggregate_candles(history, 15), 14)
        atr_1m = atr(history[-15:], 14)
        atr_1m_pct = (atr_1m / price * 100.0) if price > 0 else 999.0
        if atr_15m <= 0 or atr_1m_pct > atr_1m_max_pct:
            continue

        recent_volumes = [float(c["volume"]) for c in history[-21:-1]]
        avg_volume = sum(recent_volumes) / len(recent_volumes) if recent_volumes else 0.0
        rvol = float(history[-1]["volume"]) / avg_volume if avg_volume > 0 else 0.0
        if rvol < min_rvol:
            continue

        if fast > slow and rsi_value <= 70 and macd_hist > 0:
            direction = "LONG"
        elif fast < slow and rsi_value >= 30 and macd_hist < 0:
            direction = "SHORT"
        else:
            continue

        stop = (
            price - atr_stop_multiplier * atr_15m
            if direction == "LONG"
            else price + atr_stop_multiplier * atr_15m
        )
        support, resistance = _nearest_levels(history, price)
        target = resistance if direction == "LONG" else support
        risk = abs(price - stop)
        reward = abs(target - price) if target > 0 else 0.0
        if risk <= 0 or reward / risk < 2.0:
            continue

        entry = float(candles[index + 1]["open"])
        position_size = balance * 0.01 / max(abs(entry - stop), 0.000001)
        exit_price = 0.0
        outcome = "LOSS"
        holding = 0

        for future in candles[index + 1:index + 721]:
            holding += 1
            high = float(future["high"])
            low = float(future["low"])
            if direction == "LONG":
                if low <= stop:
                    exit_price = stop
                    break
                if high >= target:
                    exit_price = target
                    outcome = "WIN"
                    break
            else:
                if high >= stop:
                    exit_price = stop
                    break
                if low <= target:
                    exit_price = target
                    outcome = "WIN"
                    break

        if exit_price <= 0:
            continue

        pnl = (
            (exit_price - entry) * position_size
            if direction == "LONG"
            else (entry - exit_price) * position_size
        )
        pnl -= abs(position_size * entry) * 0.001
        balance += pnl
        peak = max(peak, balance)
        max_drawdown = max(max_drawdown, (peak - balance) / peak * 100.0)
        trades.append({"outcome": outcome, "pnl": pnl})

    wins = sum(trade["outcome"] == "WIN" for trade in trades)
    losses = len(trades) - wins
    gross_profit = sum(float(trade["pnl"]) for trade in trades if float(trade["pnl"]) > 0)
    gross_loss = -sum(float(trade["pnl"]) for trade in trades if float(trade["pnl"]) < 0)
    profit_factor = (
        gross_profit / gross_loss
        if gross_loss > 0
        else (999.0 if gross_profit > 0 else 0.0)
    )
    win_rate = wins / len(trades) * 100.0 if trades else 0.0

    return {
        "total_trades": len(trades),
        "wins": wins,
        "losses": losses,
        "win_rate_pct": round(win_rate, 2),
        "profit_factor": round(profit_factor, 3),
        "max_drawdown_pct": round(max_drawdown, 2),
        "ending_balance": round(balance, 2),
    }


def run_grid(candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for min_rvol in (0.5, 1.0, 1.5, 2.0):
        for atr_1m_max_pct in (1.0, 1.5, 2.0, 3.0):
            for atr_stop_multiplier in (1.25, 1.5, 1.75):
                metrics = simulate(
                    candles,
                    min_rvol=min_rvol,
                    atr_1m_max_pct=atr_1m_max_pct,
                    atr_stop_multiplier=atr_stop_multiplier,
                )
                results.append({
                    "min_rvol": min_rvol,
                    "atr_1m_max_pct": atr_1m_max_pct,
                    "atr_stop_multiplier": atr_stop_multiplier,
                    **metrics,
                })

    results.sort(
        key=lambda row: (
            int(row["total_trades"]) >= 20,
            float(row["win_rate_pct"]) >= 55.0,
            float(row["profit_factor"]),
            float(row["win_rate_pct"]),
            -float(row["max_drawdown_pct"]),
        ),
        reverse=True,
    )
    return results
