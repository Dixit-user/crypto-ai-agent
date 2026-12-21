"""Pure technical-indicator calculations (no external TA dependency required)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

from config import constants as C
from data.types import Candle, SymbolData
from utils.helpers import aggregate_candles, mean, safe_div, stddev, to_datetime


# --------------------------------------------------------------------------- #
# Primitive indicators
# --------------------------------------------------------------------------- #
def sma(values: Sequence[float], period: int) -> float:
    if len(values) < period or period <= 0:
        return float(values[-1]) if values else 0.0
    return mean(values[-period:])


def ema(values: Sequence[float], period: int) -> float:
    """Return the latest EMA value (seeded with the first SMA)."""
    if not values or period <= 0:
        return 0.0
    if len(values) < period:
        return float(values[-1])
    multiplier = 2.0 / (period + 1)
    value = mean(values[:period])
    for point in values[period:]:
        value = (float(point) - value) * multiplier + value
    return float(value)


def ema_series(values: Sequence[float], period: int) -> list[float]:
    if not values or period <= 0:
        return []
    multiplier = 2.0 / (period + 1)
    output: list[float] = []
    value = mean(values[:period])
    for index, point in enumerate(values):
        if index < period - 1:
            output.append(float(point))
        elif index == period - 1:
            output.append(value)
        else:
            value = (float(point) - value) * multiplier + value
            output.append(value)
    return output


def true_range(candle: Candle, previous_close: float) -> float:
    high, low = float(candle["high"]), float(candle["low"])
    return max(high - low, abs(high - previous_close), abs(low - previous_close))


def atr(candles: Sequence[Candle], period: int = C.ATR_PERIOD) -> float:
    """Wilder's Average True Range."""
    if not candles:
        return 0.0
    trs = [float(candles[0]["high"]) - float(candles[0]["low"])]
    for previous, current in zip(candles, candles[1:]):
        trs.append(true_range(current, float(previous["close"])))
    if len(trs) < period:
        return mean(trs)
    value = mean(trs[:period])
    for tr in trs[period:]:
        value = (value * (period - 1) + tr) / period
    return float(value)


def rsi(candles: Sequence[Candle], period: int = C.RSI_PERIOD) -> float:
    """Wilder's RSI."""
    closes = [float(c["close"]) for c in candles]
    if len(closes) < period + 1:
        return 50.0
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains = [max(delta, 0.0) for delta in deltas]
    losses = [max(-delta, 0.0) for delta in deltas]
    avg_gain = mean(gains[:period])
    avg_loss = mean(losses[:period])
    for index in range(period, len(deltas)):
        avg_gain = (avg_gain * (period - 1) + gains[index]) / period
        avg_loss = (avg_loss * (period - 1) + losses[index]) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return float(100.0 - 100.0 / (1.0 + rs))


def macd(values: Sequence[float], fast: int = C.MACD_FAST, slow: int = C.MACD_SLOW,
         signal: int = C.MACD_SIGNAL) -> tuple[float, float, float]:
    """Return (macd_line, signal_line, histogram)."""
    if len(values) < slow:
        return 0.0, 0.0, 0.0
    fast_series = ema_series(values, fast)
    slow_series = ema_series(values, slow)
    line = [f - s for f, s in zip(fast_series, slow_series)]
    signal_line = ema_series(line, signal)
    histogram = line[-1] - signal_line[-1] if signal_line else 0.0
    return float(line[-1]), float(signal_line[-1] if signal_line else 0.0), float(histogram)


def bollinger_bands(values: Sequence[float], period: int = 20,
                    deviation: float = 2.0) -> tuple[float, float, float, float]:
    """Return (middle, upper, lower, bandwidth percent)."""
    if len(values) < period:
        return (float(values[-1]) if values else 0.0,) * 3 + (0.0,)
    window = [float(value) for value in values[-period:]]
    middle = mean(window)
    variance = sum((value - middle) ** 2 for value in window) / len(window)
    standard_deviation = variance ** 0.5
    upper = middle + deviation * standard_deviation
    lower = middle - deviation * standard_deviation
    bandwidth = safe_div((upper - lower), middle) * 100.0
    return float(middle), float(upper), float(lower), float(bandwidth)


def stochastic(candles: Sequence[Candle], period: int = 14) -> tuple[float, float]:
    """Return (%K, %D) from the supplied candle series."""
    if len(candles) < period:
        return 50.0, 50.0
    values: list[float] = []
    for index in range(period - 1, len(candles)):
        window = candles[index - period + 1:index + 1]
        highest = max(float(c["high"]) for c in window)
        lowest = min(float(c["low"]) for c in window)
        close = float(candles[index]["close"])
        values.append(safe_div(close - lowest, highest - lowest) * 100.0)
    if not values:
        return 50.0, 50.0
    k = values[-1]
    d = mean(values[-3:])
    return float(k), float(d)


def adx(candles: Sequence[Candle], period: int = 14) -> tuple[float, float, float]:
    """Return (ADX, +DI, -DI)."""
    if len(candles) < period + 1:
        return 0.0, 0.0, 0.0
    plus_dm: list[float] = []
    minus_dm: list[float] = []
    trs: list[float] = []
    for previous, current in zip(candles, candles[1:]):
        up_move = float(current["high"]) - float(previous["high"])
        down_move = float(previous["low"]) - float(current["low"])
        plus_dm.append(up_move if up_move > down_move and up_move > 0 else 0.0)
        minus_dm.append(down_move if down_move > up_move and down_move > 0 else 0.0)
        trs.append(true_range(current, float(previous["close"])))
    if len(trs) < period:
        return 0.0, 0.0, 0.0

    tr = sum(trs[:period])
    plus = sum(plus_dm[:period])
    minus = sum(minus_dm[:period])
    dx_values: list[float] = []
    for index in range(period, len(trs)):
        tr = tr - tr / period + trs[index]
        plus = plus - plus / period + plus_dm[index]
        minus = minus - minus / period + minus_dm[index]
        plus_di = 100.0 * safe_div(plus, tr)
        minus_di = 100.0 * safe_div(minus, tr)
        denominator = plus_di + minus_di
        dx_values.append(100.0 * abs(plus_di - minus_di) / denominator if denominator else 0.0)
    if not dx_values:
        return 0.0, 0.0, 0.0
    adx_value = mean(dx_values)
    plus_di = 100.0 * safe_div(plus, tr)
    minus_di = 100.0 * safe_div(minus, tr)
    return float(adx_value), float(plus_di), float(minus_di)


def multi_timeframe_alignment(symbol_data: SymbolData) -> dict[str, Any]:
    """Summarize 5m/15m/1h trend alignment using EMA and price position."""
    results: dict[str, Any] = {}
    aligned = 0
    bearish = 0
    for name, interval in (("5m", "candles_5m"), ("15m", "candles_15m"),
                           ("1h", "candles_1h")):
        candles = symbol_data.get(interval) or []
        if len(candles) < 21:
            results[name] = "neutral"
            continue
        closes = [float(c["close"]) for c in candles]
        ema_20 = ema(closes, 20)
        ema_50 = ema(closes, 50) if len(closes) >= 50 else ema_20
        price = closes[-1]
        direction = "bullish" if price > ema_20 > ema_50 else "bearish" if price < ema_20 < ema_50 else "neutral"
        results[name] = direction
        aligned += 1 if direction == "bullish" else 0
        bearish += 1 if direction == "bearish" else 0
    overall = "bullish" if aligned >= 2 and bearish == 0 else "bearish" if bearish >= 2 and aligned == 0 else "mixed"
    results["alignment"] = overall
    results["bullish_timeframes"] = aligned
    results["bearish_timeframes"] = bearish
    return results


def vwap(candles: Sequence[Candle]) -> float:
    """Session VWAP over the supplied candles (feed a daily-reset series)."""
    cumulative_pv = 0.0
    cumulative_v = 0.0
    for candle in candles:
        typical_price = (float(candle["high"]) + float(candle["low"]) + float(candle["close"])) / 3.0
        volume = float(candle.get("volume", 0.0))
        cumulative_pv += typical_price * volume
        cumulative_v += volume
    return safe_div(cumulative_pv, cumulative_v)


def session_candles(candles: Sequence[Candle], moment: datetime | None = None) -> Sequence[Candle]:
    """Daily-reset window: candles since 00:00 UTC (fallback to all if too few)."""
    now = moment or datetime.now(timezone.utc)
    midnight = now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        filtered = [c for c in candles if to_datetime(c.get("time")) >= midnight]
    except (TypeError, ValueError):
        return candles
    return filtered if len(filtered) >= 20 else candles


def vwap_zscore(current_price: float, vwap_value: float, candles: Sequence[Candle],
                period: int = C.VWAP_ZSCORE_PERIOD) -> float:
    prices = [float(c["close"]) for c in candles[-period:]]
    deviation = stddev(prices)
    return float(safe_div(current_price - vwap_value, deviation))


def calculate_cvd(agg_trades: Iterable[dict[str, Any]]) -> float:
    """Aggressor-volume delta. ``is_buyer_maker=True`` means taker SELL."""
    delta = 0.0
    for trade in agg_trades:
        qty = float(trade.get("qty", trade.get("quantity", 0.0)))
        delta += -qty if trade.get("is_buyer_maker") else qty
    return float(delta)


# --------------------------------------------------------------------------- #
# Market structure helpers
# --------------------------------------------------------------------------- #
def swing_levels(candles: Sequence[Candle], window: int = 3, max_levels: int = 8) -> dict[str, list[float]]:
    """Pivot highs/lows using a simple centred window."""
    highs: list[float] = []
    lows: list[float] = []
    for i in range(window, len(candles) - window):
        high = float(candles[i]["high"])
        low = float(candles[i]["low"])
        neighbours = candles[i - window:i + window + 1]
        if high >= max(float(c["high"]) for c in neighbours):
            highs.append(high)
        if low <= min(float(c["low"]) for c in neighbours):
            lows.append(low)
    return {"resistance": highs[-max_levels:], "support": lows[-max_levels:]}


def nearest_sr_distance(candles: Sequence[Candle], current_price: float) -> dict[str, float]:
    levels = swing_levels(candles)
    supports = [p for p in levels["support"] if p < current_price]
    resistances = [p for p in levels["resistance"] if p > current_price]
    nearest_support = max(supports) if supports else 0.0
    nearest_resistance = min(resistances) if resistances else 0.0
    support_pct = safe_div(current_price - nearest_support, current_price) * 100.0 if nearest_support else 999.0
    resistance_pct = safe_div(nearest_resistance - current_price, current_price) * 100.0 if nearest_resistance else 999.0
    return {
        "nearest_support_price": nearest_support,
        "nearest_resistance_price": nearest_resistance,
        "nearest_support_distance_pct": support_pct,
        "nearest_resistance_distance_pct": resistance_pct,
        "nearest_support_resistance_distance_pct": min(support_pct, resistance_pct),
        "support_levels": levels["support"],
        "resistance_levels": levels["resistance"],
    }


def cvd_divergence(candles: Sequence[Candle], agg_trades: Sequence[dict[str, Any]] | None = None,
                   cvd_history: Sequence[float] | None = None) -> str | None:
    """Detect price/CVD divergence on the most recent swing.

    ``bullish``: lower price low but higher CVD low.
    ``bearish``: higher price high but lower CVD high.
    """
    if len(candles) < 6:
        return None
    closes = [float(c["close"]) for c in candles]
    if cvd_history is not None and len(cvd_history) >= 6:
        # Live CVD history may cover only the recent 15 minutes; compare it with
        # the matching tail of the candle series instead of requiring 1000 points.
        cvd_values = list(cvd_history)[-len(closes):]
        closes = closes[-len(cvd_values):]
    elif agg_trades:
        # Bucket trade deltas by candle timestamp when history is not supplied.
        buckets = {c.get("time", c.get("open_time", i)): 0.0 for i, c in enumerate(candles)}
        for trade in agg_trades:
            stamp = trade.get("time", trade.get("open_time"))
            if stamp in buckets:
                buckets[stamp] += -float(trade.get("qty", 0.0)) if trade.get("is_buyer_maker") else float(trade.get("qty", 0.0))
        cvd_values = list(buckets.values())
    else:
        return None
    if len(cvd_values) < 6:
        return None

    window = min(10, len(closes) - 1)
    prior_prices, prior_cvd = closes[-window - 1:-1], cvd_values[-window - 1:-1]
    if closes[-1] < min(prior_prices) and cvd_values[-1] > min(prior_cvd):
        return "bullish"
    if closes[-1] > max(prior_prices) and cvd_values[-1] < max(prior_cvd):
        return "bearish"
    return None


def calculate_all_indicators(symbol_data: SymbolData) -> SymbolData:
    """Compute every indicator required by Phase 3 and mutate ``symbol_data``."""
    candles_1m = symbol_data.get("candles_1m") or []
    candles_3m = symbol_data.get("candles_3m") or candles_1m
    if not candles_1m:
        return symbol_data

    closes_1m = [float(c["close"]) for c in candles_1m]
    closes_3m = [float(c["close"]) for c in candles_3m]
    current_price = float(symbol_data.get("current_price") or closes_1m[-1])
    vwap_value = vwap(session_candles(candles_1m))
    ema_9, ema_21 = ema(closes_1m, C.EMA_FAST), ema(closes_1m, C.EMA_SLOW)
    macd_line, macd_signal, macd_hist = macd(closes_1m)
    bb_middle, bb_upper, bb_lower, bb_width = bollinger_bands(closes_1m)
    stoch_k, stoch_d = stochastic(candles_1m)
    adx_value, plus_di, minus_di = adx(candles_1m)
    mtf = multi_timeframe_alignment(symbol_data)
    candles_15m = symbol_data.get("candles_15m") or aggregate_candles(candles_1m, 15)
    candles_1h = symbol_data.get("candles_1h") or aggregate_candles(candles_1m, 60)
    ema_50_15m = ema([float(c["close"]) for c in candles_15m], 50)
    closes_1h = [float(c["close"]) for c in candles_1h]
    ema_50_1h = ema(closes_1h, 50)
    ema_21_1h = ema(closes_1h, 21)
    htf_1h_direction = (
        "bullish" if closes_1h and closes_1h[-1] > ema_50_1h and ema_21_1h >= ema_50_1h
        else "bearish" if closes_1h and closes_1h[-1] < ema_50_1h and ema_21_1h <= ema_50_1h
        else "mixed"
    )
    htf_15m_direction = (
        "bullish" if candles_15m and float(candles_15m[-1]["close"]) > ema_50_15m
        else "bearish" if candles_15m and float(candles_15m[-1]["close"]) < ema_50_15m
        else "mixed"
    )
    from analysis.market_intelligence import adaptive_volatility_limits, market_regime, volume_profile
    symbol_data["adx"] = adx_value
    symbol_data["atr_1m_pct"] = atr(candles_1m, C.ATR_PERIOD) / current_price * 100.0
    profile = volume_profile(candles_1m)
    regime = market_regime(symbol_data)
    adaptive = adaptive_volatility_limits(symbol_data)

    symbol_data.update({
        "current_price": current_price,
        "price_1m_ago": float(symbol_data.get("price_1m_ago") or (closes_1m[-2] if len(closes_1m) > 1 else current_price)),
        "ema_9": ema_9,
        "ema_21": ema_21,
        "ema_9_3m": ema(closes_3m, C.EMA_FAST),
        "ema_21_3m": ema(closes_3m, C.EMA_SLOW),
        "rsi": rsi(candles_1m),
        "macd": macd_line,
        "macd_signal": macd_signal,
        "macd_hist": macd_hist,
        "bb_middle": bb_middle,
        "bb_upper": bb_upper,
        "bb_lower": bb_lower,
        "bb_width_pct": bb_width,
        "stoch_k": stoch_k,
        "stoch_d": stoch_d,
        "adx": adx_value,
        "plus_di": plus_di,
        "minus_di": minus_di,
        "mtf_alignment": mtf,
        "htf_15m_ema_50": ema_50_15m,
        "htf_15m_direction": htf_15m_direction,
        "htf_1h_ema_50": ema_50_1h,
        "htf_1h_ema_21": ema_21_1h,
        "htf_1h_direction": htf_1h_direction,
        "volume_profile": profile,
        "market_regime": regime,
        "adaptive_volatility_limits": adaptive,
        "vwap": vwap_value,
        "vwap_zscore": vwap_zscore(current_price, vwap_value, candles_1m),
        "atr_1m": atr(candles_1m, C.ATR_PERIOD),
        "atr_3m": atr(candles_3m, C.ATR_PERIOD),
        "recent_5m_high": max(float(c["high"]) for c in candles_1m[-C.RECENT_HIGH_LOW_BARS:]),
        "recent_5m_low": min(float(c["low"]) for c in candles_1m[-C.RECENT_HIGH_LOW_BARS:]),
    })

    sr_1m = nearest_sr_distance(candles_1m, current_price)
    existing_support = symbol_data.get("nearest_support_price")
    existing_resistance = symbol_data.get("nearest_resistance_price")
    symbol_data.update(sr_1m)
    if existing_support:
        symbol_data["nearest_support_price"] = float(existing_support)
    if existing_resistance:
        symbol_data["nearest_resistance_price"] = float(existing_resistance)
    lookback = candles_1m[-C.RVOL_LOOKBACK:] if len(candles_1m) >= C.RVOL_LOOKBACK else candles_1m
    avg_volume = mean([float(c.get("volume", 0.0)) for c in lookback])
    symbol_data["volume_spike"] = bool(avg_volume and float(candles_1m[-1].get("volume", 0.0)) >= avg_volume * 2.0)

    bullish = current_price > ema_9 > ema_21
    bearish = current_price < ema_9 < ema_21
    symbol_data["trend"] = "bullish" if bullish else "bearish" if bearish else "neutral"
    return symbol_data


__all__ = [
    "sma", "ema", "ema_series", "atr", "rsi", "macd", "vwap", "vwap_zscore",
    "bollinger_bands", "stochastic", "adx", "multi_timeframe_alignment",
    "calculate_cvd", "swing_levels", "nearest_sr_distance", "cvd_divergence",
    "calculate_all_indicators",
]
