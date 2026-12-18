"""Confirmation, volume and level checks for the candle patterns."""
from __future__ import annotations

from analysis.candle_patterns import detect_pattern, detect_pending_pattern


def bar(open_: float, high: float, low: float, close: float, volume: float = 1.0) -> dict:
    return {"open": open_, "high": high, "low": low, "close": close, "volume": volume}


def flat(count: int = 21, price: float = 100.0, volume: float = 1.0) -> list[dict]:
    # Small bullish bodies so pattern-size comparisons are realistic.
    return [bar(price, price + 0.15, price - 0.05, price + 0.10, volume) for _ in range(count)]


def hammer_setup(*, confirm_close: float = 100.2, pattern_volume: float = 1.6) -> list[dict]:
    return flat() + [
        bar(99.9, 100.0, 97.5, 99.8, pattern_volume),   # hammer (pattern candle)
        bar(99.8, 100.3, 99.7, confirm_close, 1.4),     # next closed candle
        bar(100.2, 100.25, 100.15, 100.2, 1.0),         # still forming
    ]


def test_hammer_needs_confirmation_volume_and_a_level():
    pattern = detect_pattern(hammer_setup(), "3m", sr_distance_pct=0.2)

    assert pattern is not None
    assert pattern["name"] == "HAMMER"
    assert pattern["direction"] == "LONG"
    assert pattern["invalidation"] == 97.5
    assert pattern["confirmed"] is True
    assert pattern["volume_ratio"] == 1.6
    assert pattern["sr_distance_pct"] == 0.2
    assert "next candle" in pattern["confirmation_note"]


def test_hammer_without_support_resistance_context_is_rejected():
    assert detect_pattern(hammer_setup(), "3m") is None


def test_hammer_far_from_support_resistance_is_rejected():
    assert detect_pattern(hammer_setup(), "3m", sr_distance_pct=1.5) is None


def test_hammer_on_low_volume_is_rejected():
    assert detect_pattern(hammer_setup(pattern_volume=0.5), "3m", sr_distance_pct=0.2) is None


def test_hammer_without_confirmation_close_is_rejected():
    assert detect_pattern(hammer_setup(confirm_close=99.7), "3m", sr_distance_pct=0.2) is None


def test_shooting_star_after_a_rise_is_a_confirmed_short():
    candles = flat() + [
        bar(100.0, 102.5, 99.9, 100.3, 1.7),
        bar(100.3, 100.35, 99.7, 99.8, 1.5),
        bar(99.8, 99.9, 99.7, 99.8, 1.0),
    ]

    pattern = detect_pattern(candles, "15m", sr_distance_pct=0.25)

    assert pattern is not None
    assert pattern["name"] == "SHOOTING_STAR"
    assert pattern["direction"] == "SHORT"
    assert pattern["invalidation"] == 102.5


def test_bearish_engulfing_is_a_confirmed_short():
    candles = flat() + [
        bar(100.0, 100.5, 99.9, 100.4, 1.0),
        bar(100.5, 100.6, 99.6, 99.7, 1.8),
        bar(99.7, 99.8, 99.4, 99.5, 1.5),
        bar(99.5, 99.6, 99.4, 99.5, 1.0),
    ]

    pattern = detect_pattern(candles, "3m", sr_distance_pct=0.3)

    assert pattern is not None
    assert pattern["name"] == "BEARISH_ENGULFING"
    assert pattern["direction"] == "SHORT"
    assert pattern["invalidation"] == 100.6


def test_bullish_engulfing_is_a_confirmed_long():
    candles = flat() + [
        bar(100.0, 100.1, 99.9, 99.7, 1.0),
        bar(99.6, 100.6, 99.5, 100.4, 1.9),
        bar(100.4, 100.7, 99.9, 100.5, 1.6),
        bar(100.5, 100.6, 100.4, 100.5, 1.0),
    ]

    pattern = detect_pattern(candles, "3m", sr_distance_pct=0.1)

    assert pattern is not None
    assert pattern["name"] == "BULLISH_ENGULFING"
    assert pattern["direction"] == "LONG"
    assert pattern["invalidation"] == 99.5


def test_wide_breakdown_candle_needs_a_close_below_its_low():
    candles = flat() + [
        bar(100.0, 100.1, 99.9, 100.0, 1.0),
        bar(100.0, 100.05, 98.3, 98.4, 2.0),
        bar(98.4, 98.45, 98.1, 98.2, 1.6),
        bar(98.2, 98.3, 98.1, 98.2, 1.0),
    ]

    pattern = detect_pattern(candles, "15m", sr_distance_pct=0.1)

    assert pattern is not None
    assert pattern["name"] == "BEARISH_CONTINUATION"
    assert pattern["direction"] == "SHORT"
    assert pattern["invalidation"] == 100.05


def test_pending_hammer_is_detected_before_the_next_candle_closes():
    """The latest closed hammer must not be ignored while confirmation forms."""
    candles = flat() + [
        bar(99.9, 100.0, 97.5, 99.8, 1.6),   # latest closed candle = hammer
        bar(99.8, 99.95, 99.7, 99.9, 1.0),   # still forming
    ]

    pattern = detect_pending_pattern(candles, "3m", sr_distance_pct=0.2)

    assert pattern is not None
    assert pattern["name"] == "HAMMER"
    assert pattern["direction"] == "LONG"
    assert pattern["confirmed"] is False
    assert "waiting" in pattern["confirmation_note"]


def test_pending_hammer_still_needs_a_level_and_volume():
    candles = flat() + [
        bar(99.9, 100.0, 97.5, 99.8, 0.4),
        bar(99.8, 99.95, 99.7, 99.9, 1.0),
    ]

    assert detect_pending_pattern(candles, "3m", sr_distance_pct=0.2) is None
    assert detect_pending_pattern(candles, "3m") is None


def test_flat_candles_produce_no_pattern():
    candles = [bar(100.0, 100.2, 99.8, 100.02, 1.0) for _ in range(24)]

    assert detect_pattern(candles, "3m", sr_distance_pct=0.1) is None
