"""Phase 5 - expected price range, trade parameters and probability."""
from __future__ import annotations

from typing import Any

from analysis.order_book import check_liquidity_void
from config import constants as C
from data.types import SymbolData
from utils.helpers import clamp, safe_div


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
    """Entry zone, volatility-based stop, 1:2 / 1:3 targets and R:R."""
    candles = symbol_data.get("candles_1m") or []
    price = float(symbol_data.get("current_price", 0.0))
    atr_1m = float(symbol_data.get("atr_1m", 0.0))
    if not price or not candles:
        return {"error": "No price or candle data"}
    atr_1m = atr_1m or price * 0.003
    buffer = atr_1m * C.ENTRY_ATR_BUFFER

    if direction == "LONG":
        entry_zone_min = price
        entry_zone_max = price + buffer
        entry = entry_zone_min
        recent_swing = min(float(c["low"]) for c in candles[-C.SWING_LOOKBACK:])
        stop_loss = recent_swing - (atr_1m * C.SL_ATR_BUFFER)
        distance_to_sl = max(entry - stop_loss, atr_1m * 0.1)
        target_1 = entry + distance_to_sl * C.TARGET_1_RR
        target_2 = entry + distance_to_sl * C.TARGET_2_RR
    else:
        entry_zone_min = price - buffer
        entry_zone_max = price
        entry = entry_zone_max
        recent_swing = max(float(c["high"]) for c in candles[-C.SWING_LOOKBACK:])
        stop_loss = recent_swing + (atr_1m * C.SL_ATR_BUFFER)
        distance_to_sl = max(stop_loss - entry, atr_1m * 0.1)
        target_1 = entry - distance_to_sl * C.TARGET_1_RR
        target_2 = entry - distance_to_sl * C.TARGET_2_RR

    # A void edge can only be used when it sits inside the T1-T2 band and keeps 1:2.
    epr = calculate_epr(symbol_data, direction)
    void_edge = epr.get("void_edge")
    if void_edge:
        edge = float(void_edge)
        if direction == "LONG" and target_1 < edge <= target_2:
            candidate = edge
        elif direction == "SHORT" and target_2 <= edge < target_1:
            candidate = edge
        else:
            candidate = target_1
        if safe_div(abs(candidate - entry), abs(entry - stop_loss)) >= C.MIN_RR:
            target_1 = candidate

    risk_reward = round(safe_div(abs(target_1 - entry), abs(entry - stop_loss)), 4)
    return {
        "entry_zone": {"min": entry_zone_min, "max": entry_zone_max},
        "entry": entry,
        "stop_loss": stop_loss,
        "target_1": target_1,
        "target_2": target_2,
        "risk_reward": risk_reward,
        "distance_to_sl": distance_to_sl,
        "epr": epr,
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
