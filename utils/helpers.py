"""Small pure helpers shared by every phase."""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from data.types import Candle


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def safe_div(numerator: float, denominator: float, default: float = 0.0) -> float:
    """Division that never blows up on zero / NaN / inf."""
    try:
        result = numerator / denominator
    except (ZeroDivisionError, TypeError, ValueError):
        return default
    return float(result) if math.isfinite(result) else default


def pct_change(current: float, previous: float) -> float:
    """Percentage change (e.g. 1.5 == +1.5 %)."""
    if not previous:
        return 0.0
    return (current - previous) / previous * 100.0


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(moment: Optional[datetime] = None) -> str:
    return (moment or now_utc()).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def to_datetime(value: Any) -> datetime:
    """Accept epoch ms / epoch s / ISO string / datetime."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        seconds = value / 1000.0 if abs(value) > 1e11 else float(value)
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    if isinstance(value, str):
        text = value.replace("Z", "+00:00")
        return datetime.fromisoformat(text).astimezone(timezone.utc)
    raise TypeError(f"Unsupported timestamp: {value!r}")


def candle_timestamp_ms(candle: Candle) -> int:
    value = candle.get("time", candle.get("open_time", 0))
    return int(to_datetime(value).timestamp() * 1000)


def aggregate_candles(candles: Iterable[Candle], factor: int = 3) -> list[Candle]:
    """Aggregate 1m candles into an N-minute timeframe on exchange boundaries.

    Binance buckets candles by their *open time* (e.g. every 3rd minute starting
    at :00, :03, :06).  Chunking a list from its first element drifts whenever
    the history starts mid-bucket or has a gap, which makes our 3m/15m chart
    differ from the exchange.  Group by ``time - time % (factor * 60000)`` so the
    candles always line up with Binance.
    """
    items = list(candles)
    factor = max(1, int(factor))
    if not items:
        return []
    if factor == 1:
        return [dict(item) for item in items]

    times = [int(c.get("time", c.get("open_time", 0)) or 0) for c in items]
    if any(t <= 0 for t in times):
        # No timestamps: keep the old sequential behaviour.
        buckets: list[list[Candle]] = []
        for start in range(0, len(items), factor):
            buckets.append(items[start:start + factor])
    else:
        span = factor * 60_000
        grouped: dict[int, list[Candle]] = {}
        order: list[int] = []
        for candle, time in sorted(zip(items, times), key=lambda pair: pair[1]):
            key = time - (time % span)
            if key not in grouped:
                grouped[key] = []
                order.append(key)
            grouped[key].append(candle)
        buckets = [grouped[key] for key in order]

    result: list[Candle] = []
    for chunk in buckets:
        if not chunk:
            continue
        first = chunk[0]
        timestamp = int(first.get("time", first.get("open_time", 0)) or 0)
        if timestamp > 0:
            span = factor * 60_000
            timestamp -= timestamp % span
        result.append({
            "time": timestamp,
            "open": float(first["open"]),
            "high": max(float(c["high"]) for c in chunk),
            "low": min(float(c["low"]) for c in chunk),
            "close": float(chunk[-1]["close"]),
            "volume": sum(float(c["volume"]) for c in chunk),
            "quote_volume": sum(float(c.get("quote_volume", 0.0)) for c in chunk),
            "trades_count": sum(int(c.get("trades_count", 0)) for c in chunk),
            "taker_buy_volume": sum(float(c.get("taker_buy_volume", 0.0)) for c in chunk),
            "taker_buy_quote_volume": sum(float(c.get("taker_buy_quote_volume", 0.0)) for c in chunk),
        })
    return result


def round_to_tick(value: float, tick: float) -> float:
    if tick <= 0:
        return value
    return round(round(value / tick) * tick, 10)


def mean(values: Iterable[float]) -> float:
    items = list(values)
    return sum(items) / len(items) if items else 0.0


def stddev(values: Iterable[float]) -> float:
    items = list(values)
    if len(items) < 2:
        return 0.0
    avg = mean(items)
    return math.sqrt(sum((x - avg) ** 2 for x in items) / len(items))


def age_ms(data: dict[str, Any]) -> int | None:
    """Age in milliseconds of the most recent 1m candle in ``data``."""
    candles = data.get("candles_1m") or []
    if not candles:
        return None
    ts = candles[-1].get("time")
    try:
        ts_ms = int(ts)
        now_ms = int(now_utc().timestamp() * 1000)
        if ts_ms > 10_000_000_000:  # already ms
            return max(0, now_ms - ts_ms)
        return max(0, now_ms - ts_ms * 1000)
    except (TypeError, ValueError):
        return None


__all__ = [
    "clamp", "safe_div", "pct_change", "now_utc", "iso_utc", "to_datetime",
    "candle_timestamp_ms", "aggregate_candles", "round_to_tick", "mean", "stddev",
    "age_ms",
]
