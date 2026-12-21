"""Filter 3 - Derivatives / tape (Phase 2)."""
from __future__ import annotations

from typing import Tuple, Union

from config import constants as C
from config.settings import settings
from data.types import SymbolData
from utils.helpers import clamp, pct_change, safe_div


def check_derivatives(symbol_data: SymbolData) -> Tuple[bool, Union[float, str]]:
    """Return (True, derivatives_score) or (False, reason)."""
    taker_buy = float(symbol_data.get("taker_buy_volume_5m", 0.0))
    taker_sell = float(symbol_data.get("taker_sell_volume_5m", 0.0))
    taker_ratio = safe_div(taker_buy, taker_sell, default=1.0)
    # Record ratio for later strategy checks, even if filter fails.
    symbol_data["taker_ratio"] = taker_ratio

    cvd = float(symbol_data.get("cvd", 0.0))
    cvd_5m_ago = float(symbol_data.get("cvd_5m_ago", cvd))
    cvd_slope = cvd - cvd_5m_ago
    symbol_data["cvd_slope"] = cvd_slope

    oi = float(symbol_data.get("oi", 0.0))
    oi_15m_ago = float(symbol_data.get("oi_15m_ago", oi))
    oi_available = oi > 0 and oi_15m_ago > 0
    oi_change_pct = pct_change(oi, oi_15m_ago) if oi_available else 0.0
    symbol_data["oi_data_gap_fallback"] = not oi_available

    symbol_data["oi_available"] = oi_available
    symbol_data["oi_change_pct"] = oi_change_pct

    if not oi_available:
        if settings.REQUIRE_OI_DATA:
            return False, "OI data unavailable (set BINANCE_API_KEY or disable REQUIRE_OI_DATA)"
    elif abs(oi_change_pct) < C.MIN_OI_CHANGE_PCT:
        return False, f"OI change too low: {oi_change_pct:.2f}%"

    funding_rate = float(symbol_data.get("funding_rate", 0.0))
    if abs(funding_rate) > C.MAX_FUNDING_RATE:
        return False, f"Funding rate extreme: {funding_rate:.6f}"

    imbalance = abs(taker_ratio - 1.0)
    taker_score = clamp(imbalance * 200.0, 0.0, 100.0)
    aligned = (cvd_slope > 0 and taker_ratio > 1.0) or (cvd_slope < 0 and taker_ratio < 1.0)
    cvd_score = 100.0 if aligned else 50.0
    derivatives_score = taker_score * 0.6 + cvd_score * 0.4

    funding_1m_ago = float(symbol_data.get("funding_rate_1m_ago", funding_rate))
    funding_change = funding_rate - funding_1m_ago
    funding_turning_extreme = (
        abs(funding_rate) >= C.DERIV_FUNDING_ANOMALY_THRESHOLD
        and (funding_change > 0 and funding_rate > 0 or funding_change < 0 and funding_rate < 0)
    )
    whale_count = int(symbol_data.get("whale_cluster_count", 0))
    whale_side = str(symbol_data.get("whale_imbalance_side", "none"))
    whale_signal = bool(symbol_data.get("whale_signal", False))
    if whale_signal:
        derivatives_score = clamp(derivatives_score + 15.0, 0.0, 100.0)
    liquidation_cascade = float(symbol_data.get("liquidation_cascade_score", 0.0))
    if liquidation_cascade > 0:
        derivatives_score = clamp(
            derivatives_score + liquidation_cascade * 0.15,
            0.0,
            100.0,
        )
    symbol_data.update({
        "funding_change": funding_change,
        "funding_turning_extreme": funding_turning_extreme,
        "whale_cluster_count": whale_count,
        "whale_imbalance_side": whale_side,
        "liquidation_bias": (
            "SHORT_SQUEEZE_RISK" if whale_side == "buy"
            else "LONG_LIQUIDATION_RISK" if whale_side == "sell"
            else "NEUTRAL"
        ),
    })

    symbol_data["derivatives_score"] = derivatives_score
    return True, float(derivatives_score)
