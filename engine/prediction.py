"""Phase 5 - expected price range, trade parameters and probability."""
from __future__ import annotations

from typing import Any

from analysis.order_book import check_liquidity_void
from analysis.indicators import atr
from config import constants as C
from data.types import SymbolData
from utils.helpers import aggregate_candles, clamp, safe_div


def calculate_epr(symbol_data: SymbolData, direction: str) -> dict[str, float | None]:
    """Expected Price Range using 3m ATR x 1.5, extended to a liquidity void."""
    price = float(symbol_data.get("current_price", 0.0))
    base_range = float(symbol_data.get("atr_3m", 0.0)) * C.EPR_ATR_MULTIPLIER
    if direction == "LONG":
        upper = price + base_range
        void_edge = check_liquidity_void(symbol_data.get("order_book") or symbol_data, price, upper)
        return {"lower": price, "upper": upper, "void_edge": void_edge}
    lower = price - base_range
    # Entry=price, target=lower so the helper infers a SHORT and inspects bids.
    void_edge = check_liquidity_void(symbol_data.get("order_book") or symbol_data, price, lower)
    return {"lower": lower, "upper": price, "void_edge": void_edge}


def calculate_trade_parameters(symbol_data: SymbolData, direction: str) -> dict[str, Any]:
    """Structure-validated entry, ATR15m stop, and nearest S/R target."""
    candles = symbol_data.get("candles_1m") or []
    price = float(symbol_data.get("current_price", 0.0))
    atr_1m = float(symbol_data.get("atr_1m", 0.0))
    if not price or not candles:
        return {"error": "No price or candle data"}
    atr_1m = atr_1m or price * 0.003
    buffer = atr_1m * C.ENTRY_ATR_BUFFER

    candles_15m = symbol_data.get("candles_15m") or aggregate_candles(candles, 15)
    atr_15m = float(symbol_data.get("atr_15m", 0.0))
    if atr_15m <= 0:
        atr_15m = atr(candles_15m, C.ATR_PERIOD) if candles_15m else atr_1m

    if candles_15m:
        fallback_resistance = min(
            (float(c["high"]) for c in candles_15m[-240:] if float(c["high"]) > price),
            default=0.0,
        )
        fallback_support = max(
            (float(c["low"]) for c in candles_15m[-240:] if float(c["low"]) < price),
            default=0.0,
        )
    else:
        fallback_resistance = fallback_support = 0.0

    if direction == "LONG":
        entry = price
        entry_zone_min = price - buffer
        entry_zone_max = price + buffer
        stop_loss = entry - (1.5 * atr_15m)
        structure_target = float(symbol_data.get("nearest_resistance_price", 0.0) or fallback_resistance)
    else:
        entry = price
        entry_zone_min = price - buffer
        entry_zone_max = price + buffer
        stop_loss = entry + (1.5 * atr_15m)
        structure_target = float(symbol_data.get("nearest_support_price", 0.0) or fallback_support)

    distance_to_sl = abs(entry - stop_loss)
    if distance_to_sl <= 0:
        return {"error": "Invalid ATR15m stop loss"}

    if direction == "LONG":
        if structure_target <= entry:
            structure_target = 0.0
        target_1 = structure_target
        target_2 = max(entry + 3.0 * distance_to_sl, target_1 + 0.25 * distance_to_sl)
    else:
        if structure_target >= entry or structure_target <= 0:
            structure_target = 0.0
        target_1 = structure_target
        target_2 = min(entry - 3.0 * distance_to_sl, target_1 - 0.25 * distance_to_sl)

    if target_1 <= 0:
        return {
            "error": "No valid nearest structure target",
            "entry": entry,
            "stop_loss": stop_loss,
            "target_1": None,
            "target_2": None,
            "risk_reward": 0.0,
            "atr_15m": atr_15m,
        }

    risk_reward = round(safe_div(abs(target_1 - entry), distance_to_sl), 4)
    if risk_reward < C.MIN_RR:
        return {
            "error": f"Nearest structure RR {risk_reward:.2f} below 2:1",
            "entry": entry,
            "stop_loss": stop_loss,
            "target_1": target_1,
            "target_2": target_2,
            "risk_reward": risk_reward,
            "distance_to_sl": distance_to_sl,
            "atr_15m": atr_15m,
            "structure_target": structure_target,
        }

    epr = calculate_epr(symbol_data, direction)
    return {
        "entry_zone": {"min": entry_zone_min, "max": entry_zone_max},
        "entry": entry,
        "stop_loss": stop_loss,
        "target_1": target_1,
        "target_2": target_2,
        "risk_reward": risk_reward,
        "distance_to_sl": distance_to_sl,
        "epr": epr,
        "atr_15m": atr_15m,
        "structure_target": structure_target,
    }


def calculate_probability(symbol_data: SymbolData, direction: str, strategy_type: str | None = None) -> int:
    """Weighted confidence score, capped between 55 % and 85 %."""
    probability = C.PROB_BASE
    price = float(symbol_data.get("current_price", 0.0))
    vwap = float(symbol_data.get("vwap", price))
    cvd_slope = float(symbol_data.get("cvd_slope", 0.0))

    if (direction == "LONG" and price > vwap and cvd_slope > 0) or \
       (direction == "SHORT" and price < vwap and cvd_slope < 0):
        probability += C.PROB_PRICE_CVD_CONFIRM

    vwap_distance_pct = safe_div(abs(price - vwap), vwap) * 100.0
    if vwap_distance_pct < 0.3:
        probability += C.PROB_VWAP_CONFIRM

    if float(symbol_data.get("rvol", 0.0)) >= C.MIN_RVOL:
        probability += C.PROB_RVOL_CONFIRM

    trend = symbol_data.get("trend")
    if (direction == "LONG" and trend == "bullish") or (direction == "SHORT" and trend == "bearish"):
        probability += C.PROB_STRUCTURE_CONFIRM

    if abs(float(symbol_data.get("btc_1m_change_pct", 0.0))) > C.BTC_MAX_1M_CHANGE_PCT:
        probability -= C.PROB_BTC_CHAOS_PENALTY
    if abs(float(symbol_data.get("funding_rate", 0.0))) > C.PROB_FUNDING_EXTREME:
        probability -= C.PROB_FUNDING_PENALTY
    if symbol_data.get("negative_news_detected"):
        probability -= C.PROB_NEWS_PENALTY

    return int(clamp(probability, C.PROB_MIN, C.PROB_MAX))


def build_reasoning(symbol_data: SymbolData, direction: str, strategy_type: str | None) -> str:
    parts: list[str] = []
    if strategy_type == "Micro-Momentum":
        parts.append(f"{direction.lower()} micro-momentum breakout")
    elif strategy_type == "Liquidity-Sweep":
        parts.append(f"{direction.lower()} liquidity sweep / rejection")
    else:
        parts.append(f"{direction.lower()} setup")
    price, vwap = float(symbol_data.get("current_price", 0.0)), float(symbol_data.get("vwap", 0.0))
    if (direction == "LONG" and price > vwap) or (direction == "SHORT" and price < vwap):
        parts.append("VWAP alignment")
    if float(symbol_data.get("cvd_slope", 0.0)) * (1 if direction == "LONG" else -1) > 0:
        parts.append("CVD confirmation")
    if float(symbol_data.get("rvol", 0.0)) >= C.MIN_RVOL:
        parts.append(f"RVOL {float(symbol_data['rvol']):.1f}x")
    taker_ratio = float(symbol_data.get("taker_ratio", 1.0))
    if (direction == "LONG" and taker_ratio > 1.0) or (direction == "SHORT" and taker_ratio < 1.0):
        parts.append(f"taker {'buy' if direction == 'LONG' else 'sell'} aggression")
    if float(symbol_data.get("oi_change_pct", 0.0)) != 0:
        parts.append(f"OI {float(symbol_data['oi_change_pct']):+.1f}%")
    return " + ".join(parts)


__all__ = ["calculate_epr", "calculate_trade_parameters", "calculate_probability", "build_reasoning"]
