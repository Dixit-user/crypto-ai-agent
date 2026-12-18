"""V3 Phase 4 - Early Momentum & Volume Anomaly Detection (Engine A).

Implements early momentum detection per Master Engineering Prompt Engine A.

Indicators:
- RVOL (Relative Volume) - already computed in filters/volatility.py
- Volume Z-score - detects anomalous volume spikes
- 1m/3m/5m price change - momentum acceleration
- Trade-count acceleration - unusual trade frequency
- Candle body/range ratio - strong directional candles
- ATR expansion - volatility expansion
- Momentum acceleration - rate of change acceleration

A volume spike alone must never create a READY signal - it must be confirmed
by price action, order flow, and technical structure.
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
class MomentumResult:
    """Result of momentum detection for a single symbol."""
    symbol: str
    momentum_score: float  # 0-100
    direction: str | None  # "LONG" / "SHORT" / None
    rvol: float
    volume_zscore: float
    price_change_1m_pct: float
    price_change_3m_pct: float
    price_change_5m_pct: float
    trade_count_acceleration: float
    body_range_ratio: float
    atr_expansion: float
    momentum_acceleration: float
    signals: list[str]  # Human-readable signal descriptions
    passes_filters: bool  # Passes all hard gates (liquidity, spread, fresh data)


def _zscore(values: list[float], current: float) -> float:
    """Calculate z-score of current value relative to historical values."""
    if len(values) < 2:
        return 0.0
    mean_val = sum(values) / len(values)
    variance = sum((v - mean_val) ** 2 for v in values) / len(values)
    if variance <= 0:
        return 0.0
    std_dev = variance ** 0.5
    if std_dev == 0:
        return 0.0
    return (current - mean_val) / std_dev


def detect_momentum(symbol_data: SymbolData) -> MomentumResult:
    """Detect early momentum and volume anomalies for a symbol.

    Returns a MomentumResult with scores and directional bias.
    A volume spike alone does NOT create a signal - it requires price
    confirmation and order flow alignment.
    """
    from analysis import indicators as ind

    symbol = symbol_data.get("symbol", "UNKNOWN")
    candles = symbol_data.get("candles_1m", [])
    price = float(symbol_data.get("current_price", 0.0))

    if not candles or price <= 0:
        return MomentumResult(
            symbol=symbol,
            momentum_score=0.0,
            direction=None,
            rvol=0.0,
            volume_zscore=0.0,
            price_change_1m_pct=0.0,
            price_change_3m_pct=0.0,
            price_change_5m_pct=0.0,
            trade_count_acceleration=0.0,
            body_range_ratio=0.0,
            atr_expansion=0.0,
            momentum_acceleration=0.0,
            signals=[],
            passes_filters=False,
        )

    signals: list[str] = []

    # ---- RVOL ----
    rvol = float(symbol_data.get("rvol", 0.0))

    # ---- Volume Z-score ----
    volumes = [float(c.get("volume", 0.0)) for c in candles[-C.MOMENTUM_VOLUME_LOOKBACK:]]
    current_volume = volumes[-1] if volumes else 0.0
    volume_zscore = _zscore(volumes[:-1], current_volume) if len(volumes) > 1 else 0.0

    # ---- Price Changes ----
    price_change_1m = float(symbol_data.get("return_1m_pct", 0.0))
    price_change_3m = float(symbol_data.get("return_5m_pct", 0.0))  # 5m stored as return_5m_pct
    price_change_5m = float(symbol_data.get("return_15m_pct", 0.0))  # 15m stored as return_15m_pct

    # Compute from candles if not available
    if len(candles) >= 2:
        prev_close_1m = float(candles[-2]["close"])
        price_change_1m = safe_div(price - prev_close_1m, prev_close_1m) * 100.0
    if len(candles) >= 6:
        prev_close_5m = float(candles[-6]["close"])
        price_change_3m = safe_div(price - prev_close_5m, prev_close_5m) * 100.0
    if len(candles) >= 16:
        prev_close_15m = float(candles[-16]["close"])
        price_change_5m = safe_div(price - prev_close_15m, prev_close_15m) * 100.0

    # ---- Trade Count Acceleration ----
    trade_counts = [float(c.get("trades_count", 0.0)) for c in candles[-C.MOMENTUM_VOLUME_LOOKBACK:]]
    current_trade_count = trade_counts[-1] if trade_counts else 0.0
    avg_trade_count = sum(trade_counts[:-1]) / len(trade_counts[:-1]) if len(trade_counts) > 1 else 0.0
    trade_count_acceleration = safe_div(current_trade_count, avg_trade_count, default=1.0)

    # ---- Body/Range Ratio (strong directional candle) ----
    last_candle = candles[-1]
    body_ratio = float(symbol_data.get("body_ratio", 0.0))
    if body_ratio == 0.0:
        open_ = float(last_candle["open"])
        close = float(last_candle["close"])
        high = float(last_candle["high"])
        low = float(last_candle["low"])
        candle_range = high - low
        if candle_range > 0:
            body_ratio = abs(close - open_) / candle_range

    # ---- ATR Expansion ----
    atr_1m = float(symbol_data.get("atr_1m", 0.0))
    atr_values = []
    if len(candles) >= C.ATR_PERIOD + 1:
        for i in range(len(candles) - C.ATR_PERIOD, len(candles)):
            window = candles[i - C.ATR_PERIOD + 1 : i + 1]
            if len(window) == C.ATR_PERIOD:
                atr_val = ind.atr(window, C.ATR_PERIOD)
                atr_values.append(atr_val)
    current_atr = atr_values[-1] if atr_values else atr_1m
    avg_atr = sum(atr_values[:-1]) / len(atr_values[:-1]) if len(atr_values) > 1 else atr_1m
    atr_expansion = safe_div(current_atr, avg_atr, default=1.0)

    # ---- Momentum Acceleration (rate of change of price change) ----
    if len(candles) >= 4:
        close_t = float(candles[-1]["close"])
        close_t_1 = float(candles[-2]["close"])
        close_t_2 = float(candles[-3]["close"])
        roc_t = safe_div(close_t - close_t_1, close_t_1, default=0.0)
        roc_t_1 = safe_div(close_t_1 - close_t_2, close_t_2, default=0.0)
        momentum_acceleration = safe_div(roc_t, roc_t_1, default=1.0) if roc_t_1 != 0 else 1.0
    else:
        momentum_acceleration = 1.0

    # ---- Direction Detection ----
    direction: str | None = None
    vwap = float(symbol_data.get("vwap", price))
    trend = symbol_data.get("trend", "neutral")

    if price_change_1m > settings.MOMENTUM_PRICE_CHANGE_1M_THRESHOLD:
        if price > vwap or trend == "bullish":
            direction = "LONG"
            signals.append(f"Bullish momentum: +{price_change_1m:.2f}% 1m")
    elif price_change_1m < -settings.MOMENTUM_PRICE_CHANGE_1M_THRESHOLD:
        if price < vwap or trend == "bearish":
            direction = "SHORT"
            signals.append(f"Bearish momentum: {price_change_1m:.2f}% 1m")

    # ---- Volume Confirmation Signals ----
    if volume_zscore >= settings.MOMENTUM_VOLUME_ZSCORE_THRESHOLD:
        signals.append(f"Volume spike: z-score {volume_zscore:.2f}")
    if rvol >= C.MIN_RVOL:
        signals.append(f"RVOL: {rvol:.2f}x")
    if trade_count_acceleration >= settings.MOMENTUM_TRADE_COUNT_ACCELERATION:
        signals.append(f"Trade count acceleration: {trade_count_acceleration:.2f}x")
    if body_ratio >= settings.MOMENTUM_BODY_RANGE_MIN_RATIO:
        signals.append(f"Strong body candle: {body_ratio:.2f}")
    if atr_expansion >= settings.MOMENTUM_ATR_EXPANSION_THRESHOLD:
        signals.append(f"ATR expansion: {atr_expansion:.2f}x")
    if momentum_acceleration >= settings.MOMENTUM_MOMENTUM_ACCELERATION_THRESHOLD:
        signals.append(f"Momentum acceleration: {momentum_acceleration:.2f}x")

    # ---- Momentum Score (0-100) ----
    # Weighted combination of factors. Volume alone cannot create high score.
    score = 0.0
    if rvol >= C.MIN_RVOL:
        score += 20  # Volume confirmation
    if volume_zscore >= settings.MOMENTUM_VOLUME_ZSCORE_THRESHOLD:
        score += 15  # Volume anomaly
    if abs(price_change_1m) >= settings.MOMENTUM_PRICE_CHANGE_1M_THRESHOLD:
        score += 25  # Price movement
    if abs(price_change_3m) >= settings.MOMENTUM_PRICE_CHANGE_3M_THRESHOLD:
        score += 15  # Sustained movement
    if body_ratio >= settings.MOMENTUM_BODY_RANGE_MIN_RATIO:
        score += 10  # Strong candle body
    if atr_expansion >= settings.MOMENTUM_ATR_EXPANSION_THRESHOLD:
        score += 10  # Volatility expansion
    if momentum_acceleration >= settings.MOMENTUM_MOMENTUM_ACCELERATION_THRESHOLD:
        score += 5  # Acceleration

    momentum_score = min(score, 100.0)

    # ---- Filter Checks ----
    passes_filters = (
        rvol >= C.MIN_RVOL
        and volume_zscore >= settings.MOMENTUM_VOLUME_ZSCORE_THRESHOLD
        and float(symbol_data.get("spread_pct", 999.0)) <= C.MAX_SPREAD_PCT
        and symbol_data.get("liquidity_score", 0.0) > 0
    )

    return MomentumResult(
        symbol=symbol,
        momentum_score=momentum_score,
        direction=direction,
        rvol=rvol,
        volume_zscore=volume_zscore,
        price_change_1m_pct=price_change_1m,
        price_change_3m_pct=price_change_3m,
        price_change_5m_pct=price_change_5m,
        trade_count_acceleration=trade_count_acceleration,
        body_range_ratio=body_ratio,
        atr_expansion=atr_expansion,
        momentum_acceleration=momentum_acceleration,
        signals=signals,
        passes_filters=passes_filters,
    )


__all__ = [
    "MomentumResult",
    "detect_momentum",
    "_zscore",
]
