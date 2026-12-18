"""Candle aggregation must line up with Binance's clock buckets."""
from __future__ import annotations

from utils.helpers import aggregate_candles

MINUTE = 60_000


def candle(minute: int, price: float, volume: float = 1.0) -> dict:
    return {"time": minute * MINUTE, "open": price, "high": price + 1,
            "low": price - 1, "close": price + 0.5, "volume": volume}


def test_three_minute_buckets_align_to_the_clock():
    # Start at 12:34, i.e. mid-bucket: 12:34 and 12:35 belong to the 12:33
    # candle on Binance, 12:36-12:38 to 12:36 and 12:39 to 12:39.
    start = (12 * 60 + 34)
    bars = [candle(start + offset, 100 + offset) for offset in range(6)]

    result = aggregate_candles(bars, 3)

    assert [int(bar["time"] / MINUTE) for bar in result] == [12 * 60 + 33, 12 * 60 + 36, 12 * 60 + 39]
    assert result[0]["open"] == 100.0
    assert result[0]["close"] == 101.5
    assert result[0]["volume"] == 2.0
    assert result[1]["volume"] == 3.0


def test_gapped_history_still_groups_by_time():
    start = 12 * 60
    bars = [candle(start, 100), candle(start + 1, 101), candle(start + 5, 105)]

    result = aggregate_candles(bars, 3)

    assert [int(bar["time"] / MINUTE) for bar in result] == [start, start + 3]
    assert result[1]["open"] == 105.0
    assert result[1]["close"] == 105.5
