"""Qualification gate for grid-search candidates."""
from __future__ import annotations

from typing import Any


def qualify(candidate: dict[str, Any]) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    trades = int(candidate.get("total_trades", 0))
    win_rate = float(candidate.get("win_rate_pct", 0.0))
    profit_factor = float(candidate.get("profit_factor", 0.0))
    drawdown = float(candidate.get("max_drawdown_pct", 100.0))

    if trades < 20:
        reasons.append("fewer than 20 trades")
    if win_rate <= 55.0:
        reasons.append("win rate not above 55%")
    if profit_factor <= 1.5:
        reasons.append("profit factor not above 1.5")
    if drawdown >= 10.0:
        reasons.append("maximum drawdown not below 10%")
    return not reasons, reasons
