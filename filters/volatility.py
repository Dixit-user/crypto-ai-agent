"""Filter 2 - Micro-Volatility (Phase 2)."""
from __future__ import annotations

from typing import Tuple, Union

from analysis.indicators import atr
from config import constants as C
from data.types import SymbolData
from utils.helpers import age_ms, clamp, pct_change, safe_div


def check_volatility(symbol_data: SymbolData) -> Tuple[bool, Union[float, str]]:
    """Return (True, volatility_score) or (False, reason)."""
    candles_1m = symbol_data.get("candles_1m", [])
    candles_3m = symbol_data.get("candles_3m", [])
    current_price = float(symbol_data.get("current_price", 0.0))
    if current_price <= 0 or len(candles_1m) < C.ATR_PERIOD + 1:
        return False, "Insufficient 1m candle history"

    # Reject stale data: if the latest candle is older than MAX_DATA_AGE_MS,
    # the WebSocket/REST reconciliation is not keeping up.
    data_age_ms = age_ms(symbol_data)
    if data_age_ms is not None and data_age_ms > C.MAX_DATA_AGE_MS:
        return False, f"Stale data: last candle {data_age_ms / 1000:.0f}s old"

    atr_1m = float(symbol_data.get("atr_1m") or atr(candles_1m, C.ATR_PERIOD))
    atr_1m_pct = safe_div(atr_1m, current_price) * 100.0
    atr_window = candles_1m[-43_200:]
    atr_history: list[float] = []
    for end in range(C.ATR_PERIOD, len(atr_window)):
        window = atr_window[max(0, end - C.ATR_PERIOD):end]
        if len(window) >= C.ATR_PERIOD:
            atr_history.append(atr(window, C.ATR_PERIOD))
    atr_30d_avg = (
        sum(atr_history) / len(atr_history)
        if atr_history
        else atr_1m
    )
    normalized_atr = safe_div(atr_1m, atr_30d_avg, default=1.0)
    atr_expanding = normalized_atr > 1.20

    lookback = candles_1m[-C.RVOL_LOOKBACK:] if len(candles_1m) >= C.RVOL_LOOKBACK else candles_1m
    avg_volume_1m = sum(float(c.get("volume", 0.0)) for c in lookback) / max(len(lookback), 1)
    current_volume = float(candles_1m[-1].get("volume", 0.0))
    rvol = safe_div(current_volume, avg_volume_1m, default=0.0)
    if rvol < C.MIN_RVOL:
        return False, f"RVOL too low: {rvol:.2f}"

    momentum_mode = rvol >= 2.0
    effective_atr_1m_max = C.ATR_1M_MAX_PCT * (2.0 if momentum_mode else 1.0)
    effective_atr_3m_max = C.ATR_3M_MAX_PCT * (2.0 if momentum_mode else 1.0)
    effective_price_change_max = C.PRICE_CHANGE_MAX_PCT * (2.0 if momentum_mode else 1.0)

    adaptive = symbol_data.get("adaptive_volatility_limits") or {}
    adaptive_min = float(adaptive.get("min_atr_pct", C.ATR_1M_MIN_PCT))
    adaptive_max = float(adaptive.get("max_atr_pct", C.ATR_1M_MAX_PCT))
    # Percentile bounds are guards, not a replacement for safe absolute limits.
    # The margins preserve adaptation while preventing 10-period overfit.
    min_atr = max(C.ATR_1M_MIN_PCT, adaptive_min * 0.5)
    max_atr = (
        effective_atr_1m_max
        if momentum_mode
        else min(C.ATR_1M_MAX_PCT, adaptive_max * 2.0)
    )
    if not (min_atr <= atr_1m_pct <= max_atr):
        return False, f"1m ATR out of adaptive range [{min_atr:.3f}%, {max_atr:.3f}%]: {atr_1m_pct:.3f}%"

    atr_3m = float(symbol_data.get("atr_3m") or atr(candles_3m, C.ATR_PERIOD) or atr_1m)
    atr_3m_pct = safe_div(atr_3m, current_price) * 100.0
    if not (C.ATR_3M_MIN_PCT <= atr_3m_pct <= effective_atr_3m_max):
        return False, f"3m ATR out of range: {atr_3m_pct:.3f}%"

    price_1m_ago = float(symbol_data.get("price_1m_ago") or candles_1m[-2]["close"])
    price_change_1m = abs(pct_change(current_price, price_1m_ago))
    if not (C.PRICE_CHANGE_MIN_PCT <= price_change_1m <= effective_price_change_max):
        return False, f"1m price change out of range: {price_change_1m:.3f}%"

    atr_score = clamp(
        normalized_atr * 55.0 if atr_expanding
        else normalized_atr * 50.0,
        0.0,
        100.0,
    )
    rvol_score = clamp((rvol / 3.0) * 100.0, 0.0, 100.0)
    volatility_score = atr_score * 0.6 + rvol_score * 0.4

    symbol_data.update({
        "atr_1m": atr_1m,
        "atr_3m": atr_3m,
        "atr_1m_pct": atr_1m_pct,
        "atr_3m_pct": atr_3m_pct,
        "rvol": rvol,
        "price_change_1m_pct": price_change_1m,
        "volatility_score": volatility_score,
        "atr_30d_avg": atr_30d_avg,
        "normalized_atr": normalized_atr,
        "atr_expanding": atr_expanding,
        "momentum_mode": momentum_mode,
        "effective_atr_1m_max_pct": effective_atr_1m_max,
        "effective_atr_3m_max_pct": effective_atr_3m_max,
        "effective_price_change_max_pct": effective_price_change_max,
    })
    return True, float(volatility_score)
