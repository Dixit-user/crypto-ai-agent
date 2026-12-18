"""Confluence-based LONG/SHORT signal generation."""
from __future__ import annotations

from typing import Any

from analysis import indicators as ind
from data.types import SymbolData


def _rsi_cross(candles: list[dict[str, Any]], direction: str) -> bool:
    if len(candles) < 16:
        return False
    previous = ind.rsi(candles[:-1], 14)
    current = ind.rsi(candles, 14)
    if direction == "LONG":
        return 40.0 <= previous <= 50.0 and current > 50.0
    return 50.0 <= previous <= 60.0 and current < 50.0


def _trend_confirmation(data: SymbolData, direction: str) -> bool:
    price = float(data.get("current_price", 0.0))
    vwap = float(data.get("vwap", 0.0))
    ema_21 = float(data.get("ema_21", 0.0))
    if direction == "LONG":
        return price > 0 and vwap > 0 and ema_21 > 0 and price > vwap > ema_21
    return price > 0 and vwap > 0 and ema_21 > 0 and price < vwap < ema_21


def _momentum_confirmation(data: SymbolData, direction: str) -> bool:
    candles = data.get("candles_1m") or []
    rsi_cross = _rsi_cross(candles, direction)
    macd_hist = float(data.get("macd_hist", 0.0))
    if direction == "LONG":
        return rsi_cross or macd_hist > 0
    return rsi_cross or macd_hist < 0


def _derivatives_confirmation(data: SymbolData, direction: str) -> bool:
    cvd_slope = float(data.get("cvd_slope", 0.0))
    oi_change = float(data.get("oi_change_pct", 0.0))
    if direction == "LONG":
        return cvd_slope > 0 and oi_change > 0
    return cvd_slope < 0 and oi_change > 0


def _price_action_confirmation(data: SymbolData, direction: str,
                               pattern: dict[str, Any] | None) -> bool:
    if pattern and pattern.get("confirmed") is True:
        if direction == "LONG":
            return str(pattern.get("direction")) == "LONG"
        return str(pattern.get("direction")) == "SHORT"

    price = float(data.get("current_price", 0.0))
    nearest_support = float(data.get("nearest_support_distance_pct", 999.0))
    nearest_resistance = float(data.get("nearest_resistance_distance_pct", 999.0))
    if direction == "LONG":
        return 0.0 < nearest_support <= 0.5
    return 0.0 < nearest_resistance <= 0.5


def generate_confluence_signal(
    data: SymbolData,
    pattern: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return an exact LONG/SHORT signal only when all four gates align."""
    confirmations: dict[str, Any] = {}
    for direction in ("LONG", "SHORT"):
        confirmations[direction] = {
            "trend": _trend_confirmation(data, direction),
            "momentum": _momentum_confirmation(data, direction),
            "derivatives": _derivatives_confirmation(data, direction),
            "price_action": _price_action_confirmation(data, direction, pattern),
        }

    for direction in ("LONG", "SHORT"):
        checks = confirmations[direction]
        if all(bool(value) for value in checks.values()):
            confidence = 100.0 * sum(bool(value) for value in checks.values()) / 4.0
            return {
                "direction": direction,
                "strategy_type": "Confluence",
                "confidence": confidence,
                "confirmed": True,
                "confirmations": checks,
            }
    return {
        "direction": None,
        "strategy_type": None,
        "confidence": 0.0,
        "confirmed": False,
        "confirmations": confirmations,
    }


__all__ = ["generate_confluence_signal"]
