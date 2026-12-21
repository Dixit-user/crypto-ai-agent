"""Trade Quality Score (TQS) and final ranking."""
from __future__ import annotations

from typing import Any, Iterable

from config import constants as C
from data.types import SymbolData


def calculate_tqs(symbol_data: SymbolData, trade_params: dict[str, Any], direction: str) -> int:
    """Weighted 0-100 score; hard-rejects R:R below 1:2 via the caller.

    Score components (max 100):
    - Trend alignment: max 20 (VWAP alignment + trend)
    - Order book imbalance: max 20 (bid/ask depth imbalance)
    - Risk:Reward: max 20 (R:R ratio quality)
    - News/macro: max 10 (news gate + macro event proximity)
    - Momentum: max 20 (RVOL, volume z-score, price change, body ratio)
    """
    price = float(symbol_data.get("current_price", 0.0))
    vwap = float(symbol_data.get("vwap", price))
    trend = symbol_data.get("trend")

    # Trend alignment: max 20
    trend_score = 0
    if direction == "LONG":
        trend_score += 10 if price > vwap else 0
        trend_score += 10 if trend == "bullish" else 0
    else:
        trend_score += 10 if price < vwap else 0
        trend_score += 10 if trend == "bearish" else 0

    # Order book imbalance: max 20
    imbalance = float(symbol_data.get("bid_ask_imbalance", 0.0))
    if direction == "LONG" and imbalance > C.ORDER_BOOK_IMBALANCE_MIN:
        book_score = min(C.TQS_ORDER_BOOK_MAX, imbalance * 100.0)
    elif direction == "SHORT" and imbalance < -C.ORDER_BOOK_IMBALANCE_MIN:
        book_score = min(C.TQS_ORDER_BOOK_MAX, abs(imbalance) * 100.0)
    else:
        book_score = 0.0

    # Risk:Reward: max 20
    rr = float(trade_params.get("risk_reward", 0.0))
    if rr >= C.TARGET_2_RR:
        rr_score = C.TQS_RR_MAX
    elif rr >= C.TARGET_1_RR:
        rr_score = 15
    elif rr >= 1.0:
        rr_score = 10
    else:
        rr_score = 0

    # News/macro: max 10
    news_score = C.TQS_NEWS_MAX
    if symbol_data.get("negative_news_detected"):
        news_score = 0
    elif symbol_data.get("macro_event_soon"):
        news_score = 10

    # Momentum: max 20 (from Engine A - Early Momentum Detection)
    momentum_score = float(symbol_data.get("momentum_score", 0.0))
    momentum_score = min(momentum_score, 20.0)  # Cap at 20 points

    total = trend_score + book_score + rr_score + news_score + momentum_score
    mcp = symbol_data.get("mcp") or {}
    quality = int(mcp.get("quality_score", 0) or 0)
    if quality >= C.MCP_MIN_QUALITY_SCORE:
        sentiment = float(mcp.get("sentiment_score", 0.0) or 0.0)
        whale = float(mcp.get("whale_score", 0.0) or 0.0)
        direction_factor = 1.0 if direction == "LONG" else -1.0
        aligned_sentiment = max(-1.0, min(1.0, sentiment * direction_factor))
        aligned_whale = max(-1.0, min(1.0, whale * direction_factor))
        mcp_points = (
            aligned_sentiment * C.MCP_SENTIMENT_MAX_POINTS
            + aligned_whale * C.MCP_WHALE_MAX_POINTS
        )
        total = max(0, min(100, int(total + mcp_points)))
        symbol_data["mcp_tqs_adjustment"] = round(mcp_points, 2)
    else:
        symbol_data["mcp_tqs_adjustment"] = 0.0
    symbol_data["tqs_score"] = int(total)
    return int(total)


def rank_setups(setups: Iterable[dict[str, Any]], top_n: int = C.OUTPUT_TOP_N) -> list[dict[str, Any]]:
    """TQS desc -> liquidity score desc -> R:R desc."""
    ordered = sorted(
        setups,
        key=lambda s: (
            float(s.get("tqs_score", 0)),
            float(s.get("liquidity_score", 0)),
            float(s.get("risk_reward", 0)),
        ),
        reverse=True,
    )
    return ordered[:top_n]


__all__ = ["calculate_tqs", "rank_setups"]
