"""Merge MCP enrichment with existing local/Binance data."""
from __future__ import annotations

import time
from typing import Any

from utils.helpers import clamp


def clamp_score(value: Any) -> float:
    try:
        return clamp(float(value), -1.0, 1.0)
    except (TypeError, ValueError):
        return 0.0


def fuse_mcp(symbol_data: dict[str, Any], result: dict[str, Any] | None) -> dict[str, Any]:
    mcp = symbol_data.setdefault("mcp", {})
    if not result:
        mcp["status"] = "unavailable"
        return mcp

    mcp["status"] = "available"
    mcp["last_success_ms"] = int(time.time() * 1000)

    quality = result.get("quality_score", result.get("quality", 0))
    try:
        mcp["quality_score"] = max(0, min(100, int(float(quality))))
    except (TypeError, ValueError):
        mcp["quality_score"] = 0

    mcp["sentiment_score"] = clamp_score(result.get("sentiment_score", result.get("sentiment", 0)))
    mcp["sentiment_confidence"] = clamp_score(result.get("sentiment_confidence", 0)) * 100.0
    mcp["whale_score"] = clamp_score(result.get("whale_score", result.get("whale_imbalance", 0)))
    mcp["whale_confidence"] = clamp_score(result.get("whale_confidence", 0)) * 100.0
    mcp["news_items"] = result.get("news_items", []) if isinstance(result.get("news_items", []), list) else []
    oi = result.get("oi")
    oi_15m_ago = result.get("oi_15m_ago")
    if oi is not None and oi_15m_ago is not None:
        try:
            oi_value = float(oi)
            oi_history_value = float(oi_15m_ago)
            if oi_value > 0 and oi_history_value > 0:
                symbol_data["oi"] = oi_value
                symbol_data["oi_15m_ago"] = oi_history_value
                symbol_data["oi_source"] = "mcp"
        except (TypeError, ValueError):
            pass
    funding_history = result.get("funding_history")
    if isinstance(funding_history, list) and funding_history:
        symbol_data["funding_history"] = funding_history
    return mcp
