"""V3 Phase 1 - Performance Analyzer.

Computes verifiable performance metrics from paper trading results.
Never mixes backtest, paper, and live results without explicit labels.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

from utils.helpers import safe_div


def _rate(count: int, total: int) -> float:
    return round(count / total * 100.0, 2) if total else 0.0


def analyze_trades(trades: list[dict[str, Any]], period_days: int | None = None) -> dict[str, Any]:
    """Analyze a list of paper trade results.

    Returns a dictionary with win rate, profit factor, expectancy,
    drawdown, and other verifiable metrics.
    """
    if not trades:
        return {
            "period_days": period_days,
            "total_signals": 0,
            "filled_trades": 0,
            "expired_signals": 0,
            "rejected_signals": 0,
            "wins": 0,
            "losses": 0,
            "win_rate_pct": 0.0,
            "gross_pnl_usdt": 0.0,
            "net_pnl_usdt": 0.0,
            "total_pnl_pct": 0.0,
            "profit_factor": 0.0,
            "expectancy_usdt": 0.0,
            "max_drawdown_pct": 0.0,
            "average_r_multiple": 0.0,
            "average_hold_minutes": 0.0,
            "fill_rate_pct": 0.0,
            "outcomes": {},
            "by_strategy": {},
            "by_direction": {},
        }

    closed = [t for t in trades if t.get("status") == "CLOSED"]
    decided = [t for t in closed if t.get("exit_reason") in ("T1_HIT", "T2_HIT", "SL_HIT")]
    wins = [t for t in decided if t.get("exit_reason") in ("T1_HIT", "T2_HIT")]
    losses = [t for t in decided if t.get("exit_reason") == "SL_HIT"]
    expired = [t for t in closed if t.get("exit_reason") == "EXPIRED"]
    rejected = [t for t in trades if t.get("status") == "REJECTED"]

    pnls = [float(t.get("net_pnl_usdt", 0.0)) for t in closed if t.get("net_pnl_usdt") is not None]
    gross_profit = sum(p for p in pnls if p > 0)
    gross_loss = abs(sum(p for p in pnls if p < 0))

    win_rate = _rate(len(wins), len(decided))
    profit_factor = round(gross_profit / gross_loss, 2) if gross_loss else (round(gross_profit, 2) if gross_profit else 0.0)

    total_pnl_usdt = sum(pnls)
    total_pnl_pct = round(sum(float(t.get("pnl_pct", 0.0)) for t in closed), 4)

    expectancy_usdt = round(total_pnl_usdt / len(decided), 4) if decided else 0.0

    # Max drawdown (running peak-to-trough)
    running_max = 0.0
    max_drawdown_pct = 0.0
    cumulative = 0.0
    for t in closed:
        cumulative += float(t.get("net_pnl_usdt", 0.0))
        running_max = max(running_max, cumulative)
        drawdown = running_max - cumulative
        if running_max > 0:
            max_drawdown_pct = max(max_drawdown_pct, drawdown / running_max * 100.0)

    # Average R-multiple
    r_multiples = [
        float(t.get("net_pnl_usdt", 0.0)) / float(t.get("risk_amount_usdt", 1.0))
        for t in decided
        if t.get("risk_amount_usdt", 0) != 0
    ]
    avg_r = round(sum(r_multiples) / len(r_multiples), 4) if r_multiples else 0.0

    # Average hold minutes
    durations = [float(t.get("duration_minutes", 0.0)) for t in closed if t.get("duration_minutes") is not None]
    avg_hold = round(sum(durations) / len(durations), 2) if durations else 0.0

    # Fill rate
    total_submitted = len(trades)
    filled = len([t for t in trades if t.get("status") == "CLOSED"])
    fill_rate = _rate(filled, total_submitted)

    # By strategy
    by_strategy: dict[str, dict[str, Any]] = {}
    for strategy in sorted({str(t.get("strategy_type", "Unknown")) for t in decided}):
        subset = [t for t in decided if t.get("strategy_type") == strategy]
        subset_wins = [t for t in subset if t.get("exit_reason") in ("T1_HIT", "T2_HIT")]
        by_strategy[strategy] = {
            "trades": len(subset),
            "wins": len(subset_wins),
            "win_rate_pct": _rate(len(subset_wins), len(subset)),
            "net_pnl_usdt": round(sum(float(t.get("net_pnl_usdt", 0.0)) for t in subset), 4),
        }

    # By direction
    by_direction: dict[str, dict[str, Any]] = {}
    for direction in sorted({str(t.get("direction", "Unknown")) for t in decided}):
        subset = [t for t in decided if t.get("direction") == direction]
        subset_wins = [t for t in subset if t.get("exit_reason") in ("T1_HIT", "T2_HIT")]
        by_direction[direction] = {
            "trades": len(subset),
            "wins": len(subset_wins),
            "win_rate_pct": _rate(len(subset_wins), len(subset)),
            "net_pnl_usdt": round(sum(float(t.get("net_pnl_usdt", 0.0)) for t in subset), 4),
        }

    return {
        "period_days": period_days,
        "total_signals": total_submitted,
        "filled_trades": len(closed),
        "expired_signals": len(expired),
        "rejected_signals": len(rejected),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": win_rate,
        "gross_pnl_usdt": round(gross_profit, 4),
        "net_pnl_usdt": round(total_pnl_usdt, 4),
        "total_pnl_pct": total_pnl_pct,
        "profit_factor": profit_factor,
        "expectancy_usdt": expectancy_usdt,
        "max_drawdown_pct": round(max_drawdown_pct, 4),
        "average_r_multiple": avg_r,
        "average_hold_minutes": avg_hold,
        "fill_rate_pct": fill_rate,
        "outcomes": {
            "T1_HIT": len([t for t in decided if t.get("exit_reason") == "T1_HIT"]),
            "T2_HIT": len([t for t in decided if t.get("exit_reason") == "T2_HIT"]),
            "SL_HIT": len(losses),
            "EXPIRED": len(expired),
        },
        "by_strategy": by_strategy,
        "by_direction": by_direction,
    }


def compare_periods(
    period_a: dict[str, Any],
    period_b: dict[str, Any],
) -> dict[str, Any]:
    """Compare two performance periods side by side."""
    return {
        "period_a": period_a,
        "period_b": period_b,
        "win_rate_delta": round(period_b.get("win_rate_pct", 0) - period_a.get("win_rate_pct", 0), 2),
        "pnl_delta_usdt": round(period_b.get("net_pnl_usdt", 0) - period_a.get("net_pnl_usdt", 0), 4),
        "profit_factor_delta": round(
            period_b.get("profit_factor", 0) - period_a.get("profit_factor", 0), 2
        ),
        "max_drawdown_delta_pct": round(
            period_b.get("max_drawdown_pct", 0) - period_a.get("max_drawdown_pct", 0), 2
        ),
    }


__all__ = ["analyze_trades", "compare_periods"]
