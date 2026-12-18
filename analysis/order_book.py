"""Order-book imbalance, depth and liquidity-void detection."""
from __future__ import annotations

from typing import Any, Iterable, Sequence

from config import constants as C
from data.types import OrderBook, OrderBookLevel
from utils.helpers import safe_div


def _notional(levels: Iterable[OrderBookLevel]) -> float:
    return sum(float(level.get("price", 0.0)) * float(level.get("qty", 0.0)) for level in levels)


def order_book_imbalance(order_book: OrderBook, top_n: int = 5) -> float:
    """Signed [-1, 1]: positive = more bid liquidity, negative = more ask liquidity."""
    bids = sorted(order_book.get("bids", []), key=lambda x: float(x["price"]), reverse=True)[:top_n]
    asks = sorted(order_book.get("asks", []), key=lambda x: float(x["price"]))[:top_n]
    bid_volume, ask_volume = _notional(bids), _notional(asks)
    total = bid_volume + ask_volume
    return float(safe_div(bid_volume - ask_volume, total))


def spread_pct(order_book: OrderBook) -> float:
    bids, asks = order_book.get("bids", []), order_book.get("asks", [])
    if not bids or not asks:
        return 0.0
    best_bid = max(float(level["price"]) for level in bids)
    best_ask = min(float(level["price"]) for level in asks)
    return float(safe_div(best_ask - best_bid, best_ask) * 100.0)


def find_liquidity_voids(levels: Sequence[OrderBookLevel], start_price: float, end_price: float,
                         min_gap_pct: float = 0.05) -> list[dict[str, float]]:
    """Find price gaps between resting limit orders inside [start, end]."""
    low, high = sorted((float(start_price), float(end_price)))
    prices = sorted({float(level["price"]) for level in levels if low <= float(level["price"]) <= high})
    voids: list[dict[str, float]] = []
    for first, second in zip(prices, prices[1:]):
        gap_pct = safe_div(second - first, first) * 100.0
        if gap_pct >= min_gap_pct:
            voids.append({"start": first, "end": second, "size_pct": gap_pct})
    return voids


def check_liquidity_void(order_book: OrderBook, entry_price: float, target_price: float,
                         min_gap_pct: float = 0.05) -> float | None:
    """Return the near edge of the first usable void between entry and target."""
    direction = "LONG" if float(target_price) >= float(entry_price) else "SHORT"
    side = "asks" if direction == "LONG" else "bids"
    voids = find_liquidity_voids(order_book.get(side, []), entry_price, target_price, min_gap_pct)
    if not voids:
        return None
    # LONG: nearest void above entry is the lowest one; SHORT: highest one.
    void = voids[0] if direction == "LONG" else voids[-1]
    return float(void["start"] if direction == "LONG" else void["end"])


def liquidity_consumed(previous: OrderBook | None, current: OrderBook, direction: str) -> bool:
    """True when the opposing side is thinning compared with the last snapshot."""
    if not previous:
        # Fall back to a static imbalance proxy when no previous book is available.
        imbalance = order_book_imbalance(current)
        return imbalance > C.ORDER_BOOK_IMBALANCE_MIN if direction == "LONG" else imbalance < -C.ORDER_BOOK_IMBALANCE_MIN
    side = "asks" if direction == "LONG" else "bids"
    old_depth = _notional(previous.get(side, [])[:5])
    new_depth = _notional(current.get(side, [])[:5])
    return new_depth < old_depth


def order_book_metrics(order_book: OrderBook) -> dict[str, Any]:
    bids = sorted(order_book.get("bids", []), key=lambda x: float(x["price"]), reverse=True)[:5]
    asks = sorted(order_book.get("asks", []), key=lambda x: float(x["price"]))[:5]
    bid_depth = _notional(bids)
    ask_depth = _notional(asks)
    return {
        "best_bid": max((float(level["price"]) for level in bids), default=0.0),
        "best_ask": min((float(level["price"]) for level in asks), default=0.0),
        "bid_depth_usdt": bid_depth,
        "ask_depth_usdt": ask_depth,
        "min_depth_usdt": min(bid_depth, ask_depth),
        "spread_pct": spread_pct(order_book),
        "imbalance": float(safe_div(bid_depth - ask_depth, bid_depth + ask_depth)),
    }


__all__ = [
    "order_book_imbalance", "spread_pct", "find_liquidity_voids",
    "check_liquidity_void", "liquidity_consumed", "order_book_metrics",
]
