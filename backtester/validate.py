"""Qualification gate for strategy promotion to live capital.

Live only when:
* at least 20 trades in-sample,
* Profit Factor > 1.3,
* Max Drawdown < 15%,
* if out-of-sample metrics are present: >= 10 OOS trades, PF > 1.3, DD < 15%,
* if regime metrics are present: each regime must have trades and pass PF/DD.
"""
from __future__ import annotations

from typing import Any

from config import constants as C


def _candidate_reasons(metrics: dict[str, Any], prefix: str = "") -> list[str]:
    reasons: list[str] = []
    trades = int(metrics.get("total_trades", 0) or 0)
    profit_factor = float(metrics.get("profit_factor", 0.0) or 0.0)
    drawdown = float(metrics.get("max_drawdown_pct", 100.0) or 100.0)
    if trades < C.BACKTEST_MIN_TRADES:
        reasons.append(f"{prefix}fewer than {C.BACKTEST_MIN_TRADES} trades")
    if profit_factor <= C.BACKTEST_MIN_PROFIT_FACTOR:
        reasons.append(f"{prefix}profit factor not above {C.BACKTEST_MIN_PROFIT_FACTOR}")
    if drawdown >= C.BACKTEST_MAX_DRAWDOWN_PCT:
        reasons.append(f"{prefix}maximum drawdown not below {C.BACKTEST_MAX_DRAWDOWN_PCT:g}%")
    return reasons


def qualify(candidate: dict[str, Any]) -> tuple[bool, list[str]]:
    reasons = _candidate_reasons(candidate)

    oos = candidate.get("out_of_sample")
    if isinstance(oos, dict) and oos:
        oos_reasons: list[str] = []
        oos_trades = int(oos.get("total_trades", 0) or 0)
        if oos_trades < C.BACKTEST_MIN_OOS_TRADES:
            oos_reasons.append(
                f"out-of-sample fewer than {C.BACKTEST_MIN_OOS_TRADES} trades"
            )
        if float(oos.get("profit_factor", 0.0) or 0.0) <= C.BACKTEST_MIN_PROFIT_FACTOR:
            oos_reasons.append(
                f"out-of-sample profit factor not above {C.BACKTEST_MIN_PROFIT_FACTOR}"
            )
        if float(oos.get("max_drawdown_pct", 100.0) or 100.0) >= C.BACKTEST_MAX_DRAWDOWN_PCT:
            oos_reasons.append(
                f"out-of-sample maximum drawdown not below {C.BACKTEST_MAX_DRAWDOWN_PCT:g}%"
            )
        reasons.extend(oos_reasons)

    regimes = candidate.get("regimes")
    if isinstance(regimes, dict) and regimes:
        regime_trades = 0
        for name, metrics in regimes.items():
            if not isinstance(metrics, dict):
                continue
            trades = int(metrics.get("total_trades", 0) or 0)
            regime_trades += trades
            if trades <= 0:
                reasons.append(f"no trades in {name} regime")
                continue
            if float(metrics.get("profit_factor", 0.0) or 0.0) <= C.BACKTEST_MIN_PROFIT_FACTOR:
                reasons.append(f"{name} regime profit factor not above {C.BACKTEST_MIN_PROFIT_FACTOR}")
            if float(metrics.get("max_drawdown_pct", 100.0) or 100.0) >= C.BACKTEST_MAX_DRAWDOWN_PCT:
                reasons.append(
                    f"{name} regime maximum drawdown not below {C.BACKTEST_MAX_DRAWDOWN_PCT:g}%"
                )
        if regime_trades <= 0:
            reasons.append("no trades in any tested regime")

    return not reasons, reasons


__all__ = ["qualify"]
