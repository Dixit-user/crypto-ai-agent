"""Phase 6 - fixed-fractional sizing, leverage cap and circuit breakers."""
from __future__ import annotations

from typing import Any, Sequence

from config import constants as C
from config.settings import settings
from utils.helpers import safe_div
from utils.logger import logger


def calculate_position_size(account_balance: float, entry_price: float, stop_loss: float,
                            risk_per_trade_pct: float = C.DEFAULT_RISK_PER_TRADE_PCT) -> tuple[dict[str, float] | None, str]:
    """Risk a fixed fraction of the account; return (sizing, reason)."""
    if account_balance <= 0 or entry_price <= 0:
        return None, "Invalid account balance or entry price"
    risk_percent = float(risk_per_trade_pct)
    if not 0.0 < risk_percent <= 100.0:
        return None, "Risk per trade percentage must be greater than 0 and at most 100"
    risk_amount_usdt = account_balance * (risk_percent / 100.0)
    distance_to_sl_usdt = abs(entry_price - stop_loss)
    if distance_to_sl_usdt <= 0:
        return None, "Invalid stop loss distance"
    position_size_coins = safe_div(risk_amount_usdt, distance_to_sl_usdt)
    position_size_usdt = position_size_coins * entry_price
    return {
        "risk_amount_usdt": risk_amount_usdt,
        "position_size_coins": position_size_coins,
        "position_size_usdt": position_size_usdt,
    }, "OK"


def calculate_required_leverage(position_size_usdt: float, available_margin: float,
                                max_leverage: float = C.MAX_LEVERAGE) -> tuple[float | None, str]:
    """Required leverage, capped at 10x by the hard rule."""
    if available_margin <= 0:
        return None, "No margin available"
    leverage = safe_div(position_size_usdt, available_margin)
    if leverage > max_leverage:
        return None, f"Required leverage too high: {leverage:.1f}x > {max_leverage:.1f}x"
    return float(leverage), "Leverage acceptable"


def check_circuit_breakers(account_data: dict[str, Any], active_signals: Sequence[Any],
                           market_data: dict[str, Any]) -> tuple[bool, str]:
    """Return (paused, reason)."""
    starting_balance = float(account_data.get("starting_balance", settings.ACCOUNT_BALANCE_USDT) or 1.0)
    daily_pnl_pct = safe_div(float(account_data.get("daily_pnl", 0.0)), starting_balance) * 100.0
    if daily_pnl_pct <= C.DAILY_LOSS_LIMIT_PCT:
        return True, f"Daily loss limit hit ({daily_pnl_pct:.2f}%)"

    if len(active_signals) >= C.MAX_CONCURRENT_TRADES:
        return True, f"Max concurrent trades reached ({C.MAX_CONCURRENT_TRADES})"

    if market_data.get("high_impact_news_soon") or market_data.get("macro_event_soon"):
        return True, "High-impact news blackout active"

    spread = float(market_data.get("current_spread_pct", 0.0))
    if spread > C.SPREAD_SPIKE_PCT:
        return True, f"Spread spike detected ({spread:.3f}% > {C.SPREAD_SPIKE_PCT:.3f}%)"

    return False, "All circuit breakers clear"


def evaluate_risk(symbol_data: dict[str, Any], trade_params: dict[str, Any],
                  account_data: dict[str, Any], active_signals: Sequence[Any]) -> tuple[dict[str, Any] | None, str]:
    """Full Phase 6 gate for one setup: R:R, sizing, leverage, breakers."""
    paused, reason = check_circuit_breakers(account_data, active_signals, symbol_data)
    if paused:
        return None, reason

    if float(trade_params.get("risk_reward", 0.0)) + 1e-9 < C.MIN_RR:
        return None, f"R:R below {C.MIN_RR}:1"

    sizing, size_reason = calculate_position_size(
        float(account_data.get("total_balance", settings.ACCOUNT_BALANCE_USDT)),
        float(trade_params["entry"]),
        float(trade_params["stop_loss"]),
        float(account_data.get("risk_per_trade_pct", settings.RISK_PER_TRADE_PCT)),
    )
    if sizing is None:
        return None, size_reason

    leverage, leverage_reason = calculate_required_leverage(
        sizing["position_size_usdt"],
        float(account_data.get("available_margin", settings.AVAILABLE_MARGIN_USDT)),
        float(account_data.get("max_leverage", settings.MAX_LEVERAGE)),
    )
    if leverage is None:
        return None, leverage_reason

    logger.debug(
        f"Risk OK {symbol_data.get('symbol')}: size={sizing['position_size_usdt']:.2f} USDT "
        f"leverage={leverage:.2f}x risk={sizing['risk_amount_usdt']:.2f} USDT"
    )
    return {**sizing, "leverage": round(float(leverage), 2), "risk_reason": "OK"}, "OK"


__all__ = ["calculate_position_size", "calculate_required_leverage", "check_circuit_breakers", "evaluate_risk"]
