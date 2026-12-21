"""Filter 4 - Market structure (Phase 2)."""
from __future__ import annotations

from typing import Tuple, Union

from config import constants as C
from data.types import SymbolData


def check_market_structure(symbol_data: SymbolData, btc_data: SymbolData | None = None) -> Tuple[bool, Union[float, str]]:
    """Return (True, structure_score) or (False, reason)."""
    btc = btc_data or {}
    btc_change_1m = float(btc.get("price_change_1m_pct", btc.get("btc_1m_change_pct", 0.0)))
    symbol_data["btc_1m_change_pct"] = btc_change_1m
    if abs(btc_change_1m) > C.BTC_MAX_1M_CHANGE_PCT:
        return False, f"BTC too volatile: {btc_change_1m:.2f}%"

    current_price = float(symbol_data.get("current_price", 0.0))
    vwap = float(symbol_data.get("vwap", current_price))
    ema_9 = float(symbol_data.get("ema_9", current_price))
    ema_21 = float(symbol_data.get("ema_21", current_price))

    vwap_alignment = current_price > vwap
    bullish_trend = current_price > ema_9 > ema_21
    bearish_trend = current_price < ema_9 < ema_21
    trend_aligned = bullish_trend or bearish_trend

    nearest_sr_distance = float(symbol_data.get("nearest_support_resistance_distance_pct", 999.0))
    if nearest_sr_distance < C.MIN_SR_DISTANCE_PCT:
        return False, f"Too close to S/R: {nearest_sr_distance:.2f}%"

    structure_score = 100.0 if (vwap_alignment and bullish_trend) or ((not vwap_alignment) and bearish_trend) else 60.0
    vwap_distance_pct = abs((current_price - vwap) / vwap * 100.0) if vwap > 0 else 0.0
    if vwap_distance_pct >= 5.0:
        structure_score -= 40.0
        symbol_data["overextension"] = "extreme"
    elif vwap_distance_pct >= 3.0:
        structure_score -= 25.0
        symbol_data["overextension"] = "high"
    elif vwap_distance_pct >= 1.5:
        structure_score -= 15.0
        symbol_data["overextension"] = "moderate"
    else:
        symbol_data["overextension"] = "none"
    structure_score = max(0.0, structure_score)
    symbol_data["vwap_distance_pct"] = vwap_distance_pct
    if not trend_aligned:
        structure_score = min(structure_score, 60.0)

    mtf = symbol_data.get("mtf_alignment") or {}
    mtf_alignment = str(mtf.get("alignment") or "mixed")
    if mtf_alignment == ("bullish" if bullish_trend else "bearish" if bearish_trend else "mixed"):
        structure_score = min(100.0, structure_score + 10.0)

    adx_value = float(symbol_data.get("adx", 0.0))
    if adx_value >= 20.0:
        structure_score = min(100.0, structure_score + 5.0)

    rsi_value = float(symbol_data.get("rsi", 50.0))
    macd_hist = float(symbol_data.get("macd_hist", 0.0))
    if ((bullish_trend and rsi_value >= 52.0 and rsi_value <= 68.0 and macd_hist > 0)
            or (bearish_trend and rsi_value <= 48.0 and rsi_value >= 32.0 and macd_hist < 0)):
        structure_score = min(100.0, structure_score + 5.0)

    symbol_data["structure_score"] = structure_score
    symbol_data["vwap_alignment"] = vwap_alignment
    symbol_data["trend_aligned"] = trend_aligned
    return True, float(structure_score)
