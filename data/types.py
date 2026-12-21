"""Shared type aliases.

The blueprint describes a single ``symbol_data`` dictionary that is passed from
phase to phase.  Keeping that contract in one place avoids key drift between
the scanner, the strategy detector and the risk engine.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

Candle = Dict[str, Any]          # time, open, high, low, close, volume, quote_volume, trades_count
OrderBookLevel = Dict[str, float]  # price, qty
OrderBook = Dict[str, List[OrderBookLevel]]
SymbolData = Dict[str, Any]


def empty_symbol_data(symbol: str) -> SymbolData:
    """Return a fully shaped (empty) symbol state; guards against KeyErrors."""
    return {
        "symbol": symbol,
        "current_price": 0.0,
        "price_1m_ago": 0.0,
        "quote_volume_24h": 0.0,
        "best_bid": 0.0,
        "best_ask": 0.0,
        "bids": [],
        "asks": [],
        "order_book": {"bids": [], "asks": []},
        "last_3_candles": [],
        "candles_1m": [],
        "candles_3m": [],
        "candles_5m": [],
        "candles_15m": [],
        "candles_1h": [],
        "candles_4h": [],
        "taker_buy_volume_5m": 0.0,
        "taker_sell_volume_5m": 0.0,
        "cvd": 0.0,
        "cvd_5m_ago": 0.0,
        "cvd_slope": 0.0,
        "cvd_divergence": None,
        "oi": 0.0,
        "oi_15m_ago": 0.0,
        "funding_rate": 0.0,
        "vwap": 0.0,
        "vwap_zscore": 0.0,
        "ema_9": 0.0,
        "ema_21": 0.0,
        "ema_9_3m": 0.0,
        "ema_21_3m": 0.0,
        "rsi": 50.0,
        "macd": 0.0,
        "macd_signal": 0.0,
        "macd_hist": 0.0,
        "atr_1m": 0.0,
        "atr_3m": 0.0,
        "rvol": 0.0,
        "bid_ask_imbalance": 0.0,
        "nearest_support_resistance_distance_pct": 999.0,
        "nearest_resistance_distance_pct": 999.0,
        "nearest_support_distance_pct": 999.0,
        "recent_5m_high": 0.0,
        "recent_5m_low": 0.0,
        "volume_spike": False,
        "trend": "neutral",
        "btc_1m_change_pct": 0.0,
        "negative_news_detected": False,
        "macro_event_soon": False,
        "liquidity_score": 0.0,
        "volatility_score": 0.0,
        "derivatives_score": 0.0,
        "structure_score": 0.0,
        "mos": 0.0,
        # V3 Phase 2 - Whale activity fields
        "whale_cluster_active": False,
        "whale_cluster_count": 0,
        "whale_buy_usdt": 0.0,
        "whale_sell_usdt": 0.0,
        "whale_total_usdt": 0.0,
        "whale_imbalance_ratio": 1.0,
        "whale_imbalance_side": "none",
        "whale_signal": False,
        # V3 Phase 4 - Momentum detection fields
        "body_ratio": 0.0,
        "momentum_score": 0.0,
        "momentum_direction": None,
        "volume_profile": {},
        "market_regime": {},
        "adaptive_volatility_limits": {},
        "liquidation_5m_notional": 0.0,
        "liquidation_15m_notional": 0.0,
        "liquidation_long_notional": 0.0,
        "liquidation_short_notional": 0.0,
        "liquidation_events_5m": 0,
        "liquidation_events_15m": 0,
        "liquidation_largest_event": 0.0,
        "liquidation_side_imbalance": 0.0,
        "liquidation_dominant_side": "NONE",
        "liquidation_cascade_score": 0.0,
        "liquidation_clusters": [],
        "htf_15m_ema_50": 0.0,
        "htf_15m_direction": "mixed",
        "htf_1h_ema_50": 0.0,
        "htf_1h_ema_21": 0.0,
        "htf_1h_direction": "mixed",
        "vwap_distance_pct": 0.0,
        "overextension": "none",
        # MCP intelligence metadata
        "mcp": {
            "status": "disabled",
            "quality_score": 0,
            "sentiment_score": 0.0,
            "sentiment_confidence": 0.0,
            "whale_score": 0.0,
            "whale_confidence": 0.0,
            "news_items": [],
            "last_success_ms": 0,
            "source_errors": [],
        },
    }
