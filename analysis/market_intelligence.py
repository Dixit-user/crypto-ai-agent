"""Volume profile and market-regime intelligence."""
from __future__ import annotations

from typing import Any, Sequence

from data.types import Candle, SymbolData
from utils.helpers import mean, safe_div


def volume_profile(candles: Sequence[Candle], buckets: int = 24) -> dict[str, Any]:
    """Compute POC, value area (70%), and low/high volume nodes."""
    clean = [
        candle for candle in candles
        if float(candle.get("high", 0)) > 0 and float(candle.get("low", 0)) > 0
    ]
    if not clean:
        return {
            "poc": 0.0, "value_area_high": 0.0, "value_area_low": 0.0,
            "high_volume_nodes": [], "low_volume_gaps": [],
        }
    low = min(float(c["low"]) for c in clean)
    high = max(float(c["high"]) for c in clean)
    if high <= low:
        price = high
        return {
            "poc": price, "value_area_high": price, "value_area_low": price,
            "high_volume_nodes": [price], "low_volume_gaps": [],
        }
    width = (high - low) / buckets
    volumes = [0.0] * buckets
    for candle in clean:
        c_low = float(candle["low"])
        c_high = float(candle["high"])
        c_volume = float(candle.get("volume", 0.0))
        start = min(buckets - 1, max(0, int((c_low - low) / width)))
        end = min(buckets - 1, max(0, int((c_high - low) / width)))
        if end < start:
            end = start
        per_bucket = c_volume / max(1, end - start + 1)
        for index in range(start, end + 1):
            volumes[index] += per_bucket

    poc_index = max(range(buckets), key=volumes.__getitem__)
    total_volume = sum(volumes)
    selected = {poc_index}
    while sum(volumes[index] for index in selected) < total_volume * 0.70:
        left = min(selected) - 1
        right = max(selected) + 1
        candidates = [
            (index, volumes[index])
            for index in (left, right)
            if 0 <= index < buckets
            and index not in selected
        ]
        if not candidates:
            break
        selected.add(max(candidates, key=lambda item: item[1])[0])

    first = min(selected)
    last = max(selected)
    threshold_high = sorted(volumes, reverse=True)[max(0, buckets // 5)]
    threshold_low = sorted(volumes)[max(0, buckets // 5)]
    high_nodes = [
        low + (index + 0.5) * width
        for index, volume in enumerate(volumes)
        if volume >= threshold_high
    ]
    low_gaps = [
        low + (index + 0.5) * width
        for index, volume in enumerate(volumes)
        if volume <= threshold_low
    ]
    return {
        "poc": low + (poc_index + 0.5) * width,
        "value_area_high": low + (last + 1) * width,
        "value_area_low": low + first * width,
        "high_volume_nodes": high_nodes,
        "low_volume_gaps": low_gaps,
    }


def market_regime(symbol_data: SymbolData) -> dict[str, Any]:
    """Classify trend/range and high/low volatility regimes."""
    candles = symbol_data.get("candles_1m") or []
    closes = [float(c["close"]) for c in candles[-100:]]
    if len(closes) < 20:
        return {"regime": "unknown", "volatility": "unknown", "trend_strength": 0.0}
    start = mean(closes[:20])
    end = mean(closes[-20:])
    net_change = safe_div(end - start, start) * 100.0
    returns = [
        safe_div(closes[index] - closes[index - 1], closes[index - 1]) * 100.0
        for index in range(1, len(closes))
    ]
    realized = (sum(value * value for value in returns) / max(1, len(returns))) ** 0.5
    atr_pct = float(symbol_data.get("atr_1m_pct", 0.0))
    adx_value = float(symbol_data.get("adx", 0.0))
    if adx_value >= 25.0 and abs(net_change) >= 0.5:
        trend = "trending"
    elif adx_value < 20.0:
        trend = "ranging"
    else:
        trend = "transitional"
    normalized_atr = float(symbol_data.get("normalized_atr", 1.0))
    volatility = (
        "high" if normalized_atr >= 1.20 or realized >= 0.35
        else "low" if normalized_atr < 0.80
        else "normal"
    )
    trend_strength = min(100.0, adx_value)
    return {
        "regime": trend,
        "volatility": volatility,
        "trend_strength": round(trend_strength, 2),
        "net_change_pct": round(net_change, 3),
        "realized_vol_pct": round(realized, 3),
    }


def adaptive_volatility_limits(symbol_data: SymbolData) -> dict[str, float]:
    """Adapt ATR bounds to the symbol's recent historical distribution."""
    candles = symbol_data.get("candles_1m") or []
    if len(candles) < 30:
        return {}
    atr_pct_values: list[float] = []
    period = 14
    for end in range(period, len(candles)):
        window = candles[max(0, end - period):end]
        if not window:
            continue
        ranges = [
            abs(float(bar["high"]) - float(bar["low"]))
            for bar in window
        ]
        close = float(candles[end - 1]["close"])
        if close:
            atr_pct_values.append((sum(ranges) / len(ranges)) / close * 100.0)
    if len(atr_pct_values) < 10:
        return {}
    ordered = sorted(atr_pct_values)
    def percentile(value: float) -> float:
        index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * value))))
        return ordered[index]
    return {"min_atr_pct": percentile(0.10), "max_atr_pct": percentile(0.90)}
