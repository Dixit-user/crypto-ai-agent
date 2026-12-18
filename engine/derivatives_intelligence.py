"""V3 Phase 5 - Derivatives Intelligence Engine (Engine B).

Analyzes derivatives data to detect:
- Open Interest (OI) surge - new positions entering
- Funding rate anomaly - extreme funding rates
- Long/Short ratio - crowding detection
- Price/OI divergence - trend strength validation

Per Master Engineering Prompt Engine B:
- Price UP + OI UP: New positions entering (direction ambiguous)
- Price UP + OI DOWN: Short covering or position closure
- Price DOWN + OI UP: New positions entering (direction ambiguous)
- Price DOWN + OI DOWN: Long unwinding or position closure

Do NOT interpret OI changes as direct proof of bullish/bearish positioning.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from config import constants as C
from config.settings import settings
from data.types import SymbolData
from utils.helpers import safe_div
from utils.logger import logger


@dataclass
class DerivativesResult:
    """Derivatives intelligence verdict for a symbol."""
    symbol: str
    derivatives_score: float  # 0-100
    oi_surge: bool
    oi_change_pct: float
    funding_anomaly: bool
    funding_rate: float
    funding_extreme: bool
    long_short_ratio: float
    long_short_crowded: str | None  # "LONG" / "SHORT" / None
    price_oi_divergence: str | None  # "BULLISH" / "BEARISH" / None
    signals: list[str]
    passes_filters: bool


def detect_derivatives_intelligence(symbol_data: SymbolData) -> DerivativesResult:
    """Analyze derivatives data for intelligence signals.

    Returns a DerivativesResult with scores and signals.
    OI data alone does NOT determine direction - it confirms participation.
    """
    symbol = symbol_data.get("symbol", "UNKNOWN")
    signals: list[str] = []

    # ---- Open Interest Data ----
    oi = float(symbol_data.get("oi", 0.0))
    oi_15m_ago = float(symbol_data.get("oi_15m_ago", 0.0))
    oi_change_pct = float(symbol_data.get("oi_change_pct", 0.0))
    oi_available = oi > 0 and oi_15m_ago > 0

    # ---- Funding Rate ----
    funding_rate = float(symbol_data.get("funding_rate", 0.0))
    funding_anomaly = abs(funding_rate) >= settings.DERIV_FUNDING_ANOMALY_THRESHOLD
    funding_extreme = abs(funding_rate) >= settings.DERIV_FUNDING_EXTREME_THRESHOLD

    # ---- Long/Short Ratio ----
    taker_ratio = float(symbol_data.get("taker_ratio", 1.0))
    long_short_crowded: str | None = None
    if taker_ratio >= settings.DERIV_LONG_SHORT_RATIO_LONG_THRESHOLD:
        long_short_crowded = "LONG"
        signals.append(f"Long crowded: L/S ratio {taker_ratio:.2f}")
    elif taker_ratio <= settings.DERIV_LONG_SHORT_RATIO_SHORT_THRESHOLD:
        long_short_crowded = "SHORT"
        signals.append(f"Short crowded: L/S ratio {taker_ratio:.2f}")

    # ---- OI Surge Detection ----
    oi_surge = False
    if oi_available and abs(oi_change_pct) >= settings.DERIV_OI_SURGE_THRESHOLD:
        oi_surge = True
        direction_word = "increasing" if oi_change_pct > 0 else "decreasing"
        signals.append(f"OI surge: {oi_change_pct:+.2f}% ({direction_word})")

    # ---- Funding Anomaly ----
    if funding_anomaly:
        direction_word = "positive" if funding_rate > 0 else "negative"
        signals.append(f"Funding anomaly: {funding_rate:.6f} ({direction_word})")

    funding_1m_ago = float(symbol_data.get("funding_rate_1m_ago", funding_rate))
    funding_change = funding_rate - funding_1m_ago
    if abs(funding_change) >= settings.DERIV_FUNDING_ANOMALY_THRESHOLD:
        signals.append(
            f"Funding dynamics: {funding_change:+.6f} from prior sample"
        )

    whale_count = int(symbol_data.get("whale_cluster_count", 0))
    whale_side = str(symbol_data.get("whale_imbalance_side", "none"))
    whale_signal = bool(symbol_data.get("whale_signal", False))
    if whale_signal:
        signals.append(
            f"Whale cluster: {whale_count} trades biased {whale_side}"
        )

    liquidation_total = float(symbol_data.get("liquidation_15m_notional", 0.0))
    liquidation_5m = float(symbol_data.get("liquidation_5m_notional", 0.0))
    liquidation_events = int(symbol_data.get("liquidation_events_5m", 0))
    liquidation_cascade = float(symbol_data.get("liquidation_cascade_score", 0.0))
    liquidation_dominant = str(symbol_data.get("liquidation_dominant_side", "NONE"))
    if liquidation_events > 0:
        signals.append(
            f"Liquidations: {liquidation_events} events/5m, "
            f"${liquidation_5m:,.0f}, 15m dominant={liquidation_dominant}, "
            f"cascade={liquidation_cascade:.0f}"
        )

    # ---- Price/OI Divergence ----
    price_oi_divergence: str | None = None
    price_change_1m = float(symbol_data.get("return_1m_pct", 0.0))
    if oi_available and abs(price_change_1m) > 0.1:
        # Price UP + OI UP = new long positions (bullish participation)
        # Price DOWN + OI UP = new short positions (bearish participation)
        # Price UP + OI DOWN = short covering (weak bullish)
        # Price DOWN + OI DOWN = long unwinding (weak bearish)
        if price_change_1m > 0 and oi_change_pct > 0:
            price_oi_divergence = "BULLISH"
            signals.append("Price/OI divergence: Bullish (price up + OI up)")
        elif price_change_1m < 0 and oi_change_pct > 0:
            price_oi_divergence = "BEARISH"
            signals.append("Price/OI divergence: Bearish (price down + OI up)")
        elif price_change_1m > 0 and oi_change_pct < 0:
            price_oi_divergence = "WEAK_BULLISH"
            signals.append("Price/OI divergence: Weak bullish (price up + OI down - short covering)")
        elif price_change_1m < 0 and oi_change_pct < 0:
            price_oi_divergence = "WEAK_BEARISH"
            signals.append("Price/OI divergence: Weak bearish (price down + OI down - long unwinding)")

    # ---- Derivatives Score (0-100) ----
    score = 0.0

    # OI surge participation: max 25
    if oi_surge:
        score += min(25, abs(oi_change_pct) / settings.DERIV_OI_SURGE_THRESHOLD * 25)

    # Funding anomaly: max 20 (extreme funding is contrarian signal)
    if funding_extreme:
        score += 20
    elif funding_anomaly:
        score += 10

    # Long/Short crowding: max 20 (contrarian - extreme crowding = reversal risk)
    if long_short_crowded == "LONG" and taker_ratio >= 2.0:
        score += 15  # Extremely long crowded = potential reversal to downside
    elif long_short_crowded == "SHORT" and taker_ratio <= 0.33:
        score += 15  # Extremely short crowded = potential reversal to upside
    elif long_short_crowded is not None:
        score += 10

    # Price/OI divergence: max 25
    if price_oi_divergence == "BULLISH":
        score += 25
    elif price_oi_divergence == "BEARISH":
        score += 25
    elif price_oi_divergence == "WEAK_BULLISH":
        score += 10
    elif price_oi_divergence == "WEAK_BEARISH":
        score += 10

    if whale_signal:
        score += 15
    if abs(funding_change) >= settings.DERIV_FUNDING_ANOMALY_THRESHOLD:
        score += 10
    if liquidation_events > 0:
        score += min(20.0, liquidation_cascade * 0.20)

    derivatives_score = min(score, 100.0)

    # ---- Filter Checks ----
    # Derivatives gate: OI must be available OR we proceed with limited data
    passes_filters = True  # Derivatives is advisory, not a hard gate
    if not oi_available:
        signals.append("OI data unavailable - limited derivatives analysis")

    return DerivativesResult(
        symbol=symbol,
        derivatives_score=derivatives_score,
        oi_surge=oi_surge,
        oi_change_pct=oi_change_pct,
        funding_anomaly=funding_anomaly,
        funding_rate=funding_rate,
        funding_extreme=funding_extreme,
        long_short_ratio=taker_ratio,
        long_short_crowded=long_short_crowded,
        price_oi_divergence=price_oi_divergence,
        signals=signals,
        passes_filters=passes_filters,
    )


__all__ = [
    "DerivativesResult",
    "detect_derivatives_intelligence",
]
