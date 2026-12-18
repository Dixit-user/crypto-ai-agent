"""Candlestick entry patterns for the opportunity radar.

A single big candle is *not* a signal.  The radar only accepts a pattern when
all three quality checks pass:

1. the pattern candle is completed (never the still-forming candle),
2. the **next closed candle** confirms it (close above the pattern body/high
   for bullish setups, below the body/low for bearish ones),
3. the pattern candle trades on above-average volume and sits close to a
   support/resistance level.

Only then does it return a direction, a strength (0-1) and an invalidation
price used for the stop loss.
"""
from __future__ import annotations

from statistics import fmean
from typing import Any

from config.settings import settings

Candle = dict[str, Any]

_BULLISH_LABEL = "above"
_BEARISH_LABEL = "below"


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _clean(candles: list[Candle] | None) -> list[Candle]:
    bars: list[Candle] = []
    for candle in candles or []:
        row = {
            "open": _num(candle.get("open")),
            "high": _num(candle.get("high")),
            "low": _num(candle.get("low")),
            "close": _num(candle.get("close")),
            "volume": _num(candle.get("volume")) or 0.0,
        }
        if all(value is not None for value in row.values()):
            bars.append(row)
    return bars


def _result(name: str, label: str, direction: str, strength: float,
            invalidation: float, timeframe: str) -> dict[str, Any]:
    return {
        "name": name,
        "label": label,
        "direction": direction,
        "strength": round(float(strength), 2),
        "invalidation": float(invalidation),
        "timeframe": timeframe,
    }


def _confirmation_rule(name: str, direction: str, pattern: Candle,
                       confirm: Candle) -> tuple[bool, str]:
    """Check the next closed candle and describe what confirmed the setup."""
    body_top = max(pattern["open"], pattern["close"])
    body_bottom = min(pattern["open"], pattern["close"])
    if direction == "LONG":
        if name.endswith("CONTINUATION"):
            if confirm["close"] > pattern["high"]:
                return True, "next candle closed above the breakout candle high"
            return False, "next candle failed to close above the breakout high"
        if confirm["close"] > body_top:
            return True, "next candle closed above the pattern body"
        return False, "next candle failed to close above the pattern body"
    if name.endswith("CONTINUATION"):
        if confirm["close"] < pattern["low"]:
            return True, "next candle closed below the breakdown candle low"
        return False, "next candle failed to close below the breakdown low"
    if confirm["close"] < body_bottom:
        return True, "next candle closed below the pattern body"
    return False, "next candle failed to close below the pattern body"


def detect_pattern(
    candles: list[Candle] | None,
    timeframe: str = "1m",
    *,
    sr_distance_pct: float | None = None,
    max_sr_distance_pct: float | None = None,
    min_volume_ratio: float | None = None,
    require_confirmation: bool = True,
) -> dict[str, Any] | None:
    """Return a candle pattern, or ``None``.

    With ``require_confirmation=True`` (the default) the pattern must be confirmed
    by the next closed candle.  With ``require_confirmation=False`` the pattern is
    read from the most recent *closed* candle and returned as ``confirmed=False``
    so the caller can show "hammer formed — waiting for confirmation" instead of
    silently ignoring a fresh reversal candle.

    ``sr_distance_pct`` is the distance (in percent) from price to the closest
    support/resistance level.  A missing value means the level context is
    unknown, so the pattern is rejected rather than trusted blindly.
    """
    bars = _clean(candles)
    if len(bars) < 8:
        return None
    # The final Binance candle is still forming; never base an entry on it.
    closed = bars[:-1]
    if require_confirmation:
        pattern, confirm, prev = closed[-2], closed[-1], closed[-3]
        history = closed[-22:-2] if len(closed) >= 22 else closed[:-2]
    else:
        pattern, confirm, prev = closed[-1], None, closed[-2]
        history = closed[-21:-1] if len(closed) >= 21 else closed[:-1]

    if sr_distance_pct is None:
        return None
    max_sr = (settings.PATTERN_SR_MAX_DISTANCE_PCT
              if max_sr_distance_pct is None else max_sr_distance_pct)
    if float(sr_distance_pct) > float(max_sr):
        return None

    avg_volume = fmean(c["volume"] for c in history) if history else 0.0
    min_ratio = (settings.PATTERN_MIN_VOLUME_RATIO
                 if min_volume_ratio is None else min_volume_ratio)
    volume_ratio = (pattern["volume"] / avg_volume) if avg_volume > 0 else 0.0
    if volume_ratio < float(min_ratio):
        return None

    open_, high, low, close = pattern["open"], pattern["high"], pattern["low"], pattern["close"]
    body = abs(close - open_)
    candle_range = high - low
    if candle_range <= 0:
        return None

    body_ratio = body / candle_range
    upper_wick = high - max(open_, close)
    lower_wick = min(open_, close) - low
    bullish = close >= open_

    avg_body = fmean(abs(c["close"] - c["open"]) for c in history) or body
    avg_range = fmean(c["high"] - c["low"] for c in history) or candle_range
    close_5_back = closed[-7]["close"] if len(closed) >= 7 else closed[0]["close"]
    downtrend = close < close_5_back
    uptrend = close > close_5_back

    prev_open, prev_close = prev["open"], prev["close"]
    prev_body = abs(prev_close - prev_open)

    def build(name: str, label: str, direction: str, strength: float,
              invalidation: float) -> dict[str, Any] | None:
        if require_confirmation and confirm is not None:
            ok, note = _confirmation_rule(name, direction, pattern, confirm)
            if not ok:
                return None
        else:
            note = "waiting for the next closed candle to confirm"
        result = _result(name, label, direction, strength, invalidation, timeframe)
        result.update({
            "confirmed": bool(require_confirmation),
            "confirmation_note": note,
            "confirmation_close": round(confirm["close"], 10) if confirm else None,
            "volume_ratio": round(volume_ratio, 2),
            "sr_distance_pct": round(float(sr_distance_pct), 3),
        })
        return result

    # 1) Engulfing - strongest reversal confirmation.
    if bullish and prev_close < prev_open and body > prev_body:
        if open_ <= prev_close and close >= prev_open and body_ratio >= 0.45:
            return build(
                "BULLISH_ENGULFING", "Bullish engulfing", "LONG", 0.85,
                min(low, prev["low"]),
            )
    if (not bullish) and prev_close > prev_open and body > prev_body:
        if open_ >= prev_close and close <= prev_open and body_ratio >= 0.45:
            return build(
                "BEARISH_ENGULFING", "Bearish engulfing", "SHORT", 0.85,
                max(high, prev["high"]),
            )

    # 2) Hammer / shooting star - rejection wick after a short-run extreme.
    if (lower_wick >= 2.0 * body and upper_wick <= max(body * 0.6, candle_range * 0.12)
            and body_ratio <= 0.45 and downtrend):
        return build("HAMMER", "Hammer reversal", "LONG", 0.75, low)
    if (upper_wick >= 2.0 * body and lower_wick <= max(body * 0.6, candle_range * 0.12)
            and body_ratio <= 0.45 and uptrend):
        return build("SHOOTING_STAR", "Shooting star", "SHORT", 0.75, high)

    # 3) Wide-range candle closing beyond the previous candle: continuation.
    wide = body >= max(avg_body * 1.5, candle_range * 0.55)
    if wide and body >= avg_range * 0.8:
        if bullish and close >= prev["high"] and body_ratio >= 0.55:
            return build(
                "BULLISH_CONTINUATION", "Bullish breakout candle", "LONG", 0.65, low,
            )
        if (not bullish) and close <= prev["low"] and body_ratio >= 0.55:
            return build(
                "BEARISH_CONTINUATION", "Bearish breakdown candle", "SHORT", 0.65, high,
            )

    return None


def detect_pending_pattern(
    candles: list[Candle] | None,
    timeframe: str = "1m",
    *,
    sr_distance_pct: float | None = None,
    max_sr_distance_pct: float | None = None,
    min_volume_ratio: float | None = None,
) -> dict[str, Any] | None:
    """A pattern on the latest closed candle that still needs confirmation.

    This is what lets the board say "a hammer just formed on 3m, wait for the
    next candle" instead of showing a confident short against a fresh reversal
    candle.
    """
    return detect_pattern(
        candles,
        timeframe,
        sr_distance_pct=sr_distance_pct,
        max_sr_distance_pct=max_sr_distance_pct,
        min_volume_ratio=min_volume_ratio,
        require_confirmation=False,
    )


__all__ = ["detect_pattern", "detect_pending_pattern"]
