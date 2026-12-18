"""Filter 1 - Liquidity (Phase 2)."""
from __future__ import annotations

from typing import Tuple, Union

from config import constants as C
from config.settings import settings
from data.types import SymbolData
from utils.helpers import clamp


def _limit(name: str, fallback: float) -> float:
    return float(getattr(settings, name, fallback))


def check_liquidity(symbol_data: SymbolData) -> Tuple[bool, Union[float, str]]:
    """Return (True, liquidity_score) or (False, reason)."""
    min_volume = _limit("MIN_QUOTE_VOLUME_24H", C.MIN_QUOTE_VOLUME_24H)
    max_spread = _limit("MAX_SPREAD_PCT", C.MAX_SPREAD_PCT)
    min_depth_target = _limit("MIN_ORDER_BOOK_DEPTH_USDT", C.MIN_ORDER_BOOK_DEPTH_USDT)
    depth_band = _limit("DEPTH_BAND_PCT", C.DEPTH_BAND_PCT)

    quote_volume_24h = float(symbol_data.get("quote_volume_24h", 0.0))
    volume_percentile = symbol_data.get("volume_percentile")
    if volume_percentile is not None:
        percentile = float(volume_percentile)
        top_cutoff = float(getattr(settings, "LIQUIDITY_PERCENTILE_TOP", 0.30))
        if percentile < (1.0 - top_cutoff):
            return False, (
                f"Volume too low - percentile {percentile * 100:.1f}% "
                f"< {(1.0 - top_cutoff) * 100:.1f}%"
            )
    elif quote_volume_24h < min_volume:
        return False, f"Volume too low: ${quote_volume_24h:,.0f} < ${min_volume:,.0f}"

    best_bid = float(symbol_data.get("best_bid", 0.0))
    best_ask = float(symbol_data.get("best_ask", 0.0))
    if best_bid <= 0 or best_ask <= 0:
        return False, "Missing best bid/ask"
    spread_pct = (best_ask - best_bid) / best_ask * 100.0
    if spread_pct > max_spread:
        return False, f"Spread too wide: {spread_pct:.4f}% > {max_spread:.4f}%"

    bids = symbol_data.get("bids") or symbol_data.get("order_book", {}).get("bids", [])
    asks = symbol_data.get("asks") or symbol_data.get("order_book", {}).get("asks", [])
    top_5_bid_depth = sum(float(level["price"]) * float(level["qty"]) for level in bids[:5])
    top_5_ask_depth = sum(float(level["price"]) * float(level["qty"]) for level in asks[:5])
    top_5_depth = min(top_5_bid_depth, top_5_ask_depth)

    # Top-5 is sensitive to tick size: even a liquid book can show only a few
    # thousand dollars on the first five levels. Also measure cumulative depth
    # within a narrow band around mid so we do not mislabel ETH/BTC-size books
    # as illiquid. The deeper of the two metrics is used for the gate.
    mid = (best_bid + best_ask) / 2.0
    band = depth_band / 100.0
    band_bid = sum(
        float(level["price"]) * float(level["qty"])
        for level in bids
        if float(level["price"]) >= mid * (1.0 - band)
    )
    band_ask = sum(
        float(level["price"]) * float(level["qty"])
        for level in asks
        if float(level["price"]) <= mid * (1.0 + band)
    )
    band_depth = min(band_bid, band_ask)
    min_depth = max(top_5_depth, band_depth)

    symbol_data["top5_depth_usdt"] = top_5_depth
    symbol_data["band_depth_usdt"] = band_depth
    symbol_data["effective_depth_usdt"] = min_depth
    if min_depth < min_depth_target:
        return False, (
            f"Insufficient depth: ${min_depth:,.0f} < ${min_depth_target:,.0f} "
            f"(top-5 ${top_5_depth:,.0f}, {depth_band:.2f}% band ${band_depth:,.0f})"
        )

    last_3 = symbol_data.get("last_3_candles") or symbol_data.get("candles_1m", [])[-3:]
    if len(last_3) < 3 or any(float(candle.get("volume", 0.0)) <= 0 for candle in last_3):
        return False, "Zero volume candle detected in last 3 minutes"

    vol_score = (
        clamp(float(volume_percentile) * 100.0, 0.0, 100.0)
        if volume_percentile is not None
        else clamp((quote_volume_24h / max(min_volume, 1.0)) * 100.0, 0.0, 100.0)
    )
    depth_score = clamp((min_depth / max(min_depth_target * 2.0, 1.0)) * 100.0, 0.0, 100.0)
    spread_score = clamp(100.0 - (spread_pct / max(max_spread, 0.0001)) * 100.0, 0.0, 100.0)
    liquidity_score = vol_score * 0.5 + depth_score * 0.3 + spread_score * 0.2

    symbol_data["liquidity_score"] = liquidity_score
    symbol_data["spread_pct"] = spread_pct
    return True, float(liquidity_score)
