"""Strategy A-F detection for Crypto Scalping AI Agent V3.

Strategy A: Micro-Momentum
Strategy B: Liquidity-Sweep
Strategy C: Order Block + FVG (Fair Value Gap)
Strategy D: VWAP Reclaim
Strategy E: RSI + MACD Divergence
Strategy F: Volume Expansion
"""
from __future__ import annotations

from typing import Any

from analysis import indicators as ind
from analysis.order_book import liquidity_consumed, order_book_metrics
from analysis.signal_generator import generate_confluence_signal
from config import constants as C
from data.types import SymbolData
from utils.helpers import safe_div


def _apply_htf_context(symbol_data: SymbolData, direction: str, confidence: float) -> float:
    """Apply bounded HTF conflict penalty without replacing 1m setup logic."""
    direction_15m = str(symbol_data.get("htf_15m_direction", "mixed")).lower()
    direction_1h = str(symbol_data.get("htf_1h_direction", "mixed")).lower()
    trade_direction = "bullish" if direction == "LONG" else "bearish"

    conflict_count = sum(
        1 for htf_direction in (direction_15m, direction_1h)
        if htf_direction != "mixed" and htf_direction != trade_direction
    )
    aligned_count = sum(
        1 for htf_direction in (direction_15m, direction_1h)
        if htf_direction == trade_direction
    )

    symbol_data["htf_conflict_count"] = conflict_count
    symbol_data["htf_aligned_count"] = aligned_count
    if conflict_count == 2:
        symbol_data["htf_conflict"] = "strong"
        return max(0.0, confidence - 0.30)
    if conflict_count == 1:
        symbol_data["htf_conflict"] = "moderate"
        return max(0.0, confidence - 0.15)
    symbol_data["htf_conflict"] = "none" if aligned_count == 2 else "mixed"
    return confidence


def _candle_wick_ratios(candle: dict[str, Any]) -> tuple[float, float, float]:
    open_, high, low, close = (float(candle[k]) for k in ("open", "high", "low", "close"))
    candle_range = high - low

    if candle_range <= 0:
        return 0.0, 0.0, 0.0
    body = abs(close - open_)
    upper_wick = high - max(open_, close)
    lower_wick = min(open_, close) - low
    return float(safe_div(candle_range - body, candle_range)), float(safe_div(upper_wick, candle_range)), float(safe_div(lower_wick, candle_range))


def detect_micro_momentum(symbol_data: SymbolData) -> tuple[str | None, str | None, float]:
    """Strategy A - Micro-Momentum Breakout."""
    price = float(symbol_data.get("current_price", 0.0))
    vwap = float(symbol_data.get("vwap", price))
    rvol = float(symbol_data.get("rvol", 0.0))
    taker_ratio = float(symbol_data.get("taker_ratio", 1.0))
    cvd_slope = float(symbol_data.get("cvd_slope", 0.0))
    order_book = symbol_data.get("order_book") or {
        "bids": symbol_data.get("bids", []), "asks": symbol_data.get("asks", [])
    }
    previous_book = symbol_data.get("previous_order_book")
    consumed_long = liquidity_consumed(previous_book, order_book, "LONG")
    consumed_short = liquidity_consumed(previous_book, order_book, "SHORT")

    long_conditions = [
        price > vwap,
        rvol >= C.MIN_RVOL,
        taker_ratio > C.Taker_RATIO_LONG,
        cvd_slope > 0,
        consumed_long and float(symbol_data.get("bid_ask_imbalance", 0.0)) > C.ORDER_BOOK_IMBALANCE_MIN,
        float(symbol_data.get("nearest_resistance_distance_pct", 0.0)) > C.MIN_SR_DISTANCE_PCT,
    ]
    if all(long_conditions):
        return "LONG", "Micro-Momentum", 0.85

    short_conditions = [
        price < vwap,
        rvol >= C.MIN_RVOL,
        taker_ratio < C.Taker_RATIO_SHORT,
        cvd_slope < 0,
        consumed_short and float(symbol_data.get("bid_ask_imbalance", 0.0)) < -C.ORDER_BOOK_IMBALANCE_MIN,
        float(symbol_data.get("nearest_support_distance_pct", 0.0)) > C.MIN_SR_DISTANCE_PCT,
    ]
    if all(short_conditions):
        return "SHORT", "Micro-Momentum", 0.85

    return None, None, 0.0


def detect_liquidity_sweep(symbol_data: SymbolData) -> tuple[str | None, str | None, float]:
    """Strategy B - Liquidity Sweep / Rejection."""
    candles = symbol_data.get("candles_1m") or []
    if len(candles) < 6:
        return None, None, 0.0
    last = candles[-1]
    prior = candles[-(C.RECENT_HIGH_LOW_BARS + 1):-1]
    prior_high = max(float(c["high"]) for c in prior)
    prior_low = min(float(c["low"]) for c in prior)
    wick_ratio, upper_wick, lower_wick = _candle_wick_ratios(last)
    rsi_value = float(symbol_data.get("rsi", ind.rsi(candles)))
    divergence = symbol_data.get("cvd_divergence")
    volume_spike = bool(symbol_data.get("volume_spike"))
    taker_ratio = float(symbol_data.get("taker_ratio", 1.0))

    long_conditions = [
        float(last["low"]) < prior_low,
        wick_ratio >= C.REJECTION_WICK_RATIO,
        lower_wick >= upper_wick and float(last["close"]) > float(last["open"]),
        rsi_value < C.RSI_OVERSOLD,
        divergence == "bullish",
        volume_spike and taker_ratio > 1.0,
    ]
    if all(long_conditions):
        return "LONG", "Liquidity-Sweep", 0.80

    short_conditions = [
        float(last["high"]) > prior_high,
        wick_ratio >= C.REJECTION_WICK_RATIO,
        upper_wick >= lower_wick and float(last["close"]) < float(last["open"]),
        rsi_value > C.RSI_OVERBOUGHT,
        divergence == "bearish",
        volume_spike and taker_ratio < 1.0,
    ]
    if all(short_conditions):
        return "SHORT", "Liquidity-Sweep", 0.80

    return None, None, 0.0


# --------------------------------------------------------------------------- #
# V3 Phase 2 - Advanced Strategies
# --------------------------------------------------------------------------- #

def _is_bullish_candle(candle: dict[str, Any]) -> bool:
    return float(candle["close"]) >= float(candle["open"])


def _is_bearish_candle(candle: dict[str, Any]) -> bool:
    return float(candle["close"]) < float(candle["open"])


def _body_ratio(candle: dict[str, Any]) -> float:
    """Body size / candle range ratio."""
    open_, high, low, close = (float(candle[k]) for k in ("open", "high", "low", "close"))
    candle_range = high - low
    if candle_range <= 0:
        return 0.0
    return abs(close - open_) / candle_range


def detect_order_block_fvg(symbol_data: SymbolData) -> tuple[str | None, str | None, float]:
    """Strategy C - Order Block + Fair Value Gap (FVG).

    Order Block: Last opposing candle before a strong impulsive move.
    FVG: 3-candle pattern where candle 1's wick doesn't overlap candle 3's wick
    (inefficiency/gap in price discovery).

    Bullish: Bearish order block + bullish FVG, price retests FVG zone from above.
    Bearish: Bullish order block + bearish FVG, price retests FVG zone from below.
    """
    candles = symbol_data.get("candles_1m") or []
    if len(candles) < 10:
        return None, None, 0.0

    price = float(symbol_data.get("current_price", 0.0))
    last = candles[-1]
    prev1 = candles[-2]
    prev2 = candles[-3]

    # ---- FVG Detection ----
    # Bullish FVG: candle 1 low > candle 3 high (gap up between wicks)
    # Bearish FVG: candle 1 high < candle 3 low (gap down between wicks)
    bullish_fvg = float(prev2["low"]) > float(last["high"])
    bearish_fvg = float(prev2["high"]) < float(last["low"])

    # FVG gap size
    if bullish_fvg:
        fvg_gap_pct = safe_div(float(prev2["low"]) - float(last["high"]), price) * 100.0
    elif bearish_fvg:
        fvg_gap_pct = safe_div(float(last["low"]) - float(prev2["high"]), price) * 100.0
    else:
        fvg_gap_pct = 0.0

    if fvg_gap_pct < C.OB_FVG_MIN_GAP_PCT:
        return None, None, 0.0

    # ---- Order Block Detection ----
    # Order block is the last opposing candle before the impulsive move (last candle)
    # Bullish OB: last bearish candle before strong bullish move
    # Bearish OB: last bullish candle before strong bearish move
    last_body_ratio = _body_ratio(last)
    is_strong_move = last_body_ratio >= C.OB_FVG_MIN_BODY_RATIO

    bullish_ob = _is_bearish_candle(prev1) and _is_bullish_candle(last) and is_strong_move
    bearish_ob = _is_bullish_candle(prev1) and _is_bearish_candle(last) and is_strong_move

    # ---- Retest detection ----
    # Price is near the FVG zone (retesting)
    if bullish_fvg and bullish_ob:
        # FVG zone is between prev2 low and last high
        fvg_zone_low = float(last["high"])
        fvg_zone_high = float(prev2["low"])
        distance_to_zone = safe_div(price - fvg_zone_high, price) * 100.0 if price > fvg_zone_high else safe_div(fvg_zone_low - price, price) * 100.0
        # Price should be at or slightly above the FVG zone (retest from above)
        if price >= fvg_zone_low * 0.998 and distance_to_zone <= C.OB_FVG_MAX_RETEST_DISTANCE_PCT:
            rvol = float(symbol_data.get("rvol", 0.0))
            if rvol >= 1.0:
                return "LONG", "Order-Block + FVG", 0.82

    if bearish_fvg and bearish_ob:
        fvg_zone_low = float(prev2["high"])
        fvg_zone_high = float(last["low"])
        distance_to_zone = safe_div(price - fvg_zone_low, price) * 100.0 if price > fvg_zone_low else safe_div(fvg_zone_high - price, price) * 100.0
        if price <= fvg_zone_high * 1.002 and distance_to_zone <= C.OB_FVG_MAX_RETEST_DISTANCE_PCT:
            rvol = float(symbol_data.get("rvol", 0.0))
            if rvol >= 1.0:
                return "SHORT", "Order-Block + FVG", 0.82

    return None, None, 0.0


def detect_vwap_reclaim(symbol_data: SymbolData) -> tuple[str | None, str | None, float]:
    """Strategy D - VWAP Reclaim.

    Price was below VWAP, now crosses back above VWAP with volume confirmation.
    Bullish: price crosses above VWAP after being below.
    Bearish: price crosses below VWAP after being above.
    """
    candles = symbol_data.get("candles_1m") or []
    if len(candles) < 6:
        return None, None, 0.0

    price = float(symbol_data.get("current_price", 0.0))
    vwap = float(symbol_data.get("vwap", price))
    price_1m_ago = float(symbol_data.get("price_1m_ago", price))
    rvol = float(symbol_data.get("rvol", 0.0))

    # Distance from VWAP
    vwap_distance_pct = safe_div(abs(price - vwap), vwap) * 100.0
    if vwap_distance_pct > C.VWAP_RECLAIM_MAX_DISTANCE_PCT:
        return None, None, 0.0

    # Volume confirmation
    if rvol < C.VWAP_RECLAIM_MIN_RVOL:
        return None, None, 0.0

    # Bullish reclaim: price was below VWAP, now above
    if price_1m_ago <= vwap and price > vwap:
        # Price just crossed above VWAP
        return "LONG", "VWAP-Reclaim", 0.78

    # Bearish reclaim: price was above VWAP, now below
    if price_1m_ago >= vwap and price < vwap:
        return "SHORT", "VWAP-Reclaim", 0.78

    return None, None, 0.0


def detect_rsi_macd_divergence(symbol_data: SymbolData) -> tuple[str | None, str | None, float]:
    """Strategy E - RSI + MACD Divergence.

    Bullish divergence: price makes lower low, RSI makes higher low.
    Bearish divergence: price makes higher high, RSI makes lower high.
    """
    candles = symbol_data.get("candles_1m") or []
    if len(candles) < C.DIVERGENCE_LOOKBACK + 2:
        return None, None, 0.0

    lookback = C.DIVERGENCE_LOOKBACK
    recent_candles = candles[-(lookback + 1):-1]  # exclude the forming candle
    closes = [float(c["close"]) for c in recent_candles]
    lows = [float(c["low"]) for c in recent_candles]
    highs = [float(c["high"]) for c in recent_candles]

    # RSI values for the lookback period
    rsi_values = []
    for i in range(len(recent_candles)):
        subset = recent_candles[:i + 1]
        if len(subset) >= C.RSI_PERIOD:
            rsi_values.append(ind.rsi(subset))
        else:
            rsi_values.append(50.0)

    if len(rsi_values) < lookback:
        return None, None, 0.0

    # Find swing lows and highs in price
    price_lows = []
    price_highs = []
    for i in range(1, len(lows) - 1):
        if lows[i] <= lows[i - 1] and lows[i] <= lows[i + 1]:
            price_lows.append((i, lows[i], rsi_values[i]))
        if highs[i] >= highs[i - 1] and highs[i] >= highs[i + 1]:
            price_highs.append((i, highs[i], rsi_values[i]))

    # Need at least 2 swing points for divergence
    if len(price_lows) >= 2:
        # Bullish divergence: price lower low, RSI higher low
        last_low_idx, last_low_price, last_low_rsi = price_lows[-1]
        prev_low_idx, prev_low_price, prev_low_rsi = price_lows[-2]
        if last_low_price < prev_low_price and last_low_rsi > prev_low_rsi:
            if (last_low_rsi - prev_low_rsi) >= C.DIVERGENCE_MIN_RSI_DIFF:
                return "LONG", "RSI-MACD-Divergence", 0.75

    if len(price_highs) >= 2:
        # Bearish divergence: price higher high, RSI lower high
        last_high_idx, last_high_price, last_high_rsi = price_highs[-1]
        prev_high_idx, prev_high_price, prev_high_rsi = price_highs[-2]
        if last_high_price > prev_high_price and last_high_rsi < prev_high_rsi:
            if (prev_high_rsi - last_high_rsi) >= C.DIVERGENCE_MIN_RSI_DIFF:
                return "SHORT", "RSI-MACD-Divergence", 0.75

    return None, None, 0.0


def detect_volume_expansion(symbol_data: SymbolData) -> tuple[str | None, str | None, float]:
    """Strategy F - Volume Expansion.

    Sudden volume spike with strong directional candle body.
    """
    candles = symbol_data.get("candles_1m") or []
    if len(candles) < C.RVOL_LOOKBACK:
        return None, None, 0.0

    last = candles[-1]
    lookback = candles[-C.RVOL_LOOKBACK:-1]
    avg_volume = sum(float(c.get("volume", 0.0)) for c in lookback) / max(len(lookback), 1)
    current_volume = float(last.get("volume", 0.0))

    if avg_volume <= 0:
        return None, None, 0.0

    volume_ratio = current_volume / avg_volume
    if volume_ratio < C.VOLUME_EXPANSION_MIN_RVOL:
        return None, None, 0.0

    # Strong directional body
    body_ratio = _body_ratio(last)
    if body_ratio < C.VOLUME_EXPANSION_MIN_BODY_RATIO:
        return None, None, 0.0

    price = float(symbol_data.get("current_price", 0.0))
    vwap = float(symbol_data.get("vwap", price))

    # Direction based on candle close vs open and VWAP alignment
    is_bullish = float(last["close"]) > float(last["open"]) and price > vwap
    is_bearish = float(last["close"]) < float(last["open"]) and price < vwap

    if is_bullish:
        return "LONG", "Volume-Expansion", 0.70
    if is_bearish:
        return "SHORT", "Volume-Expansion", 0.70

    return None, None, 0.0


# --------------------------------------------------------------------------- #
# Strategy Selection (with adaptive regime support)
# --------------------------------------------------------------------------- #

_STRATEGY_REGIME_MAP = {
    "bull": ["Micro-Momentum", "Volume-Expansion", "Order-Block + FVG", "VWAP-Reclaim", "Trend-Pullback"],
    "bear": ["Micro-Momentum", "Volume-Expansion", "Order-Block + FVG", "VWAP-Reclaim", "Trend-Pullback"],
    "sideways": ["Liquidity-Sweep", "RSI-MACD-Divergence", "Order-Block + FVG", "Trend-Pullback"],
    "high_vol": ["Liquidity-Sweep", "Order-Block + FVG", "Trend-Pullback"],
    "low_vol": ["VWAP-Reclaim", "RSI-MACD-Divergence", "Trend-Pullback"],
}

def detect_trend_pullback(symbol_data: SymbolData) -> tuple[str | None, str | None, float]:
    """Fallback Strategy G - Simple Trend Pullback.
    Jab koi bhi advanced strategy match na ho, tab ye basic trend-following
    setup kaam aata hai. Sirf 3 conditions check karta hai.
    """
    price = float(symbol_data.get("current_price", 0.0))
    vwap = float(symbol_data.get("vwap", price))
    ema_21 = float(symbol_data.get("ema_21", price))
    rsi = float(symbol_data.get("rsi", 50.0))
    rvol = float(symbol_data.get("rvol", 0.0))

    # LONG: Price > VWAP > EMA_21, RSI 50-70 (not overbought), decent volume
    if (price > vwap > ema_21
        and 50.0 < rsi < 70.0
        and rvol >= 0.8):
        return "LONG", "Trend-Pullback", 0.55

    # SHORT: Price < VWAP < EMA_21, RSI 30-50 (not oversold), decent volume
    if (price < vwap < ema_21
        and 30.0 < rsi < 50.0
        and rvol >= 0.8):
        return "SHORT", "Trend-Pullback", 0.55

    return None, None, 0.0

def detect_strategy(
    symbol_data: SymbolData,
    market_regime: str = "neutral",
) -> tuple[str | None, str | None, float]:
    """Evaluate all strategies and return the best setup.

    In adaptive mode, strategies are filtered by market regime preference.
    The first matching strategy (by priority order within regime) wins.
    """
    symbol_data["direction"] = None
    symbol_data["strategy_type"] = None
    symbol_data["strategy_confidence"] = 0.0

    confluence = generate_confluence_signal(
        symbol_data,
        pattern=symbol_data.get("confirmed_candle_pattern"),
    )
    symbol_data["confluence_signal"] = confluence
    if confluence["confirmed"]:
        direction = str(confluence["direction"])
        confidence = _apply_htf_context(symbol_data, direction, float(confluence["confidence"]))
        symbol_data["direction"] = direction
        symbol_data["strategy_type"] = "Confluence"
        symbol_data["strategy_confidence"] = confidence
        metrics = order_book_metrics(symbol_data.get("order_book") or {
            "bids": symbol_data.get("bids", []), "asks": symbol_data.get("asks", [])
        })
        symbol_data.setdefault("bid_ask_imbalance", metrics["imbalance"])
        return direction, "Confluence", confidence

    # Determine strategy priority order based on regime
    regime = (market_regime or "neutral").lower()
    priority = _STRATEGY_REGIME_MAP.get(regime, [
        "Micro-Momentum", "Liquidity-Sweep", "Order-Block + FVG",
        "VWAP-Reclaim", "RSI-MACD-Divergence", "Volume-Expansion",
    ])

    strategy_detectors = {
        "Micro-Momentum": detect_micro_momentum,
        "Liquidity-Sweep": detect_liquidity_sweep,
        "Order-Block + FVG": detect_order_block_fvg,
        "VWAP-Reclaim": detect_vwap_reclaim,
        "RSI-MACD-Divergence": detect_rsi_macd_divergence,
        "Volume-Expansion": detect_volume_expansion,
        "Trend-Pullback": detect_trend_pullback,
    }

    for strategy_name in priority:
        detector = strategy_detectors.get(strategy_name)
        if detector is None:
            continue
        direction, strategy, confidence = detector(symbol_data)
        if direction:
            confidence = _apply_htf_context(symbol_data, direction, confidence)
            symbol_data["direction"] = direction
            symbol_data["strategy_type"] = strategy
            symbol_data["strategy_confidence"] = confidence
            metrics = order_book_metrics(symbol_data.get("order_book") or {
                "bids": symbol_data.get("bids", []), "asks": symbol_data.get("asks", [])
            })
            symbol_data.setdefault("bid_ask_imbalance", metrics["imbalance"])
            return direction, strategy, confidence

    return None, None, 0.0


__all__ = [
    "detect_micro_momentum", "detect_liquidity_sweep",
    "detect_order_block_fvg", "detect_vwap_reclaim",
    "detect_rsi_macd_divergence", "detect_volume_expansion",
    "detect_strategy",
]
