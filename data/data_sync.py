"""Aligns every live stream to 1-minute candle boundaries and builds snapshots."""
from __future__ import annotations

import copy
from collections import defaultdict, deque
from typing import Any

from analysis import indicators as ind
from analysis.order_book import order_book_imbalance, spread_pct
from config import constants as C
from config.settings import settings
from data.candle_validator import validate_candle, is_stale
from data.types import OrderBook, SymbolData, empty_symbol_data
from utils.helpers import aggregate_candles, pct_change, safe_div
from utils.logger import logger

CVD_WINDOW_MINUTES = 15
TAKER_WINDOW_MINUTES = 5
MAX_CANDLE_HISTORY = C.HISTORICAL_KLINES


def _book_from_payload(payload: dict[str, Any]) -> OrderBook:
    def level(row: Any) -> dict[str, float]:
        if isinstance(row, dict):
            return {"price": float(row["price"]), "qty": float(row["qty"])}
        return {"price": float(row[0]), "qty": float(row[1])}

    return {
        "bids": [level(row) for row in payload.get("bids", [])],
        "asks": [level(row) for row in payload.get("asks", [])],
    }


class MarketState:
    """In-memory RAM state; Redis is the shared mirror (see redis_cache.py)."""

    def __init__(self) -> None:
        self.snapshots: dict[str, SymbolData] = {}
        self._agg_trades: dict[str, deque[dict[str, Any]]] = defaultdict(lambda: deque(maxlen=5000))
        self._taker_buckets: dict[str, dict[int, dict[str, float]]] = defaultdict(dict)
        self._cvd_buckets: dict[str, dict[int, float]] = defaultdict(dict)
        self._oi_history: dict[str, list[float]] = defaultdict(list)
        # V3 Phase 2 - Whale activity tracking
        self._whale_trades: dict[str, deque[dict[str, Any]]] = defaultdict(lambda: deque(maxlen=1000))
        # V3 Phase 3 - Out-of-order event handling & deduplication
        self._event_buffer: dict[str, dict[int, dict[str, Any]]] = defaultdict(dict)  # symbol -> {timestamp_ms: event}
        self._event_dedup: dict[str, set[int]] = defaultdict(set)  # symbol -> set of processed event IDs
        self._max_buffer_size: int = 1000  # Max events per symbol in buffer
        self._liquidations: dict[str, deque[dict[str, Any]]] = defaultdict(
            lambda: deque(maxlen=500)
        )

    # ------------------------------------------------------------------ #
    # Seeding
    # ------------------------------------------------------------------ #
    def seed_symbol(self, symbol: str, state: SymbolData) -> None:
        base = empty_symbol_data(symbol)
        base.update(copy.deepcopy(state))
        base.setdefault("candles_3m", aggregate_candles(base.get("candles_1m", []), 3))
        base.setdefault("candles_5m", aggregate_candles(base.get("candles_1m", []), 5))
        base.setdefault("candles_15m", aggregate_candles(base.get("candles_1m", []), 15))
        base.setdefault("candles_1h", aggregate_candles(base.get("candles_1m", []), 60))
        base.setdefault("candles_4h", aggregate_candles(base.get("candles_1m", []), 240))
        self.snapshots[symbol] = base
        self.refresh_derived(symbol)
        logger.debug(f"Seeded {symbol} with {len(base['candles_1m'])} 1m candles")

    # ------------------------------------------------------------------ #
    # Stream handlers
    # ------------------------------------------------------------------ #
    def update_kline(self, symbol: str, payload: dict[str, Any], interval: str = "1m",
                     now_ms: int | None = None) -> None:
        snapshot = self.snapshots.get(symbol)
        kline = payload.get("k", payload)
        if snapshot is None or not kline:
            return
        candle = {
            "time": int(kline.get("t", 0)),
            "open": float(kline.get("o", 0.0)), "high": float(kline.get("h", 0.0)),
            "low": float(kline.get("l", 0.0)), "close": float(kline.get("c", 0.0)),
            "volume": float(kline.get("v", 0.0)),
            "quote_volume": float(kline.get("q", 0.0)),
            "trades_count": int(kline.get("n", 0)),
            "taker_buy_volume": float(kline.get("V", 0.0)),
            "taker_buy_quote_volume": float(kline.get("Q", 0.0)),
        }
        # Route to the correct candle bucket for the interval.
        bucket_key = f"candles_{interval}"
        candles: list[dict[str, Any]] = snapshot.get(bucket_key) or []
        is_closed = bool(kline.get("x", False))

        # ---- V3 Phase 3 - Event Deduplication ----
        event_id = (
            f"{symbol}:{interval}:{candle['time']}:"
            f"{candle['open']}:{candle['high']}:{candle['low']}:"
            f"{candle['close']}:{candle['volume']}:{candle['trades_count']}"
        )
        if event_id in self._event_dedup[symbol]:
            return
        self._event_dedup[symbol].add(event_id)
        # Prune old dedup entries to prevent unbounded growth
        if len(self._event_dedup[symbol]) > self._max_buffer_size:
            # Remove oldest entries (keep last 500)
            old_entries = list(self._event_dedup[symbol])[:-500]
            for old in old_entries:
                self._event_dedup[symbol].discard(old)

        # ---- V3 Phase 1 - Candle Validation ----
        previous_time_ms = candles[-1]["time"] if candles else None
        try:
            candle = validate_candle(candle, previous_time_ms)
        except Exception as exc:  # noqa: BLE001 - reject invalid candles, never silently replace
            logger.warning(f"{symbol} {interval}: rejected invalid candle ({exc})")
            return

        # Reject stale candles using server time
        if is_stale(candle["time"], now_ms=now_ms, interval=interval):
            logger.warning(f"{symbol} {interval}: rejected stale candle (age > {settings.MAX_DATA_AGE_MS / 1000:.0f}s)")
            return

        # ---- V3 Phase 3 - Out-of-Order Event Handling ----
        if candles and candle["time"] < candles[-1]["time"]:
            # Out-of-order event: buffer it instead of rejecting
            buffer_key = f"{interval}:{candle['time']}"
            self._event_buffer[symbol][buffer_key] = candle
            # Prune buffer if too large
            if len(self._event_buffer[symbol]) > self._max_buffer_size:
                oldest_key = min(self._event_buffer[symbol].keys())
                del self._event_buffer[symbol][oldest_key]
            logger.debug(
                f"{symbol} {interval}: buffered out-of-order candle at {candle['time']}"
            )
            self._try_process_buffered_events(symbol, interval)
            return
        if candles and candles[-1]["time"] == candle["time"]:
            candles[-1] = candle
        elif not candles or candle["time"] > candles[-1]["time"]:
            if candles:
                snapshot["price_1m_ago"] = candles[-1]["close"]
            candles.append(candle)
            if len(candles) > MAX_CANDLE_HISTORY:
                del candles[:len(candles) - MAX_CANDLE_HISTORY]
        else:
            return

        snapshot["current_price"] = candle["close"]
        snapshot["last_3_candles"] = candles[-3:]
        if is_closed:
            # Rebuild all derived candles from the 1m bucket when a 1m candle closes.
            if interval == "1m":
                snapshot["candles_3m"] = aggregate_candles(candles, 3)
                snapshot["candles_5m"] = aggregate_candles(candles, 5)
                snapshot["candles_15m"] = aggregate_candles(candles, 15)
                snapshot["candles_1h"] = aggregate_candles(candles, 60)
                snapshot["candles_4h"] = aggregate_candles(candles, 240)
            self.refresh_derived(symbol)

    def _try_process_buffered_events(self, symbol: str, interval: str) -> None:
        """Try to process buffered out-of-order events in chronological order.

        After a new candle is appended, check if any buffered events can now
        be processed (i.e., their timestamp is exactly the next expected one).
        """
        bucket_key = f"candles_{interval}"
        candles: list[dict[str, Any]] = self.snapshots[symbol].get(bucket_key) or []
        if not candles:
            return

        last_time = candles[-1]["time"]
        expected_time = last_time + 60_000  # 1 minute interval

        while True:
            buffer_key = f"{interval}:{expected_time}"
            buffered = self._event_buffer[symbol].pop(buffer_key, None)
            if buffered is None:
                break  # No more sequential events available

            # Validate and append the buffered candle
            previous_time_ms = candles[-1]["time"]
            try:
                buffered = validate_candle(buffered, previous_time_ms)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"{symbol} {interval}: rejected buffered candle ({exc})")
                continue

            if is_stale(buffered["time"]):
                logger.warning(
                    f"{symbol} {interval}: rejected stale buffered candle "
                    f"(age > {settings.MAX_DATA_AGE_MS / 1000:.0f}s)"
                )
                continue

            candles.append(buffered)
            self.snapshots[symbol]["price_1m_ago"] = candles[-2]["close"]
            last_time = buffered["time"]
            expected_time = last_time + 60_000

            if len(candles) > MAX_CANDLE_HISTORY:
                del candles[:len(candles) - MAX_CANDLE_HISTORY]

        # Update snapshot state
        snapshot = self.snapshots[symbol]
        snapshot[bucket_key] = candles
        snapshot["current_price"] = candles[-1]["close"]
        snapshot["last_3_candles"] = candles[-3:]
        # Rebuild all derived candles when 1m bucket is updated
        if interval == "1m":
            snapshot["candles_3m"] = aggregate_candles(candles, 3)
            snapshot["candles_5m"] = aggregate_candles(candles, 5)
            snapshot["candles_15m"] = aggregate_candles(candles, 15)
            snapshot["candles_1h"] = aggregate_candles(candles, 60)
            snapshot["candles_4h"] = aggregate_candles(candles, 240)
        self.refresh_derived(symbol)

    def update_agg_trade(self, symbol: str, payload: dict[str, Any]) -> None:
        snapshot = self.snapshots.get(symbol)
        if snapshot is None:
            return
        timestamp = int(payload.get("T", 0))
        qty = float(payload.get("q", 0.0))
        price = float(payload.get("p", 0.0))
        is_buyer_maker = bool(payload.get("m", False))
        minute = timestamp // 60_000
        if minute <= 0:
            return

        usdt_value = qty * price

        self._agg_trades[symbol].append({"time": timestamp, "qty": qty, "is_buyer_maker": is_buyer_maker})
        taker_bucket = self._taker_buckets[symbol].setdefault(minute, {"buy": 0.0, "sell": 0.0})
        taker_bucket["sell" if is_buyer_maker else "buy"] += qty
        self._cvd_buckets[symbol][minute] = self._cvd_buckets[symbol].get(minute, 0.0) + (-qty if is_buyer_maker else qty)

        # ---- V3 Phase 2 - Whale trade tracking ----
        if usdt_value >= settings.WHALE_TRADE_MIN_USDT:
            whale_side = "sell" if is_buyer_maker else "buy"  # taker side
            self._whale_trades[symbol].append({
                "time": timestamp,
                "qty": qty,
                "price": price,
                "usdt_value": usdt_value,
                "side": whale_side,
            })

        self._prune_buckets(symbol, minute)
        taker_minutes = range(minute - TAKER_WINDOW_MINUTES + 1, minute + 1)
        buy = sum(self._taker_buckets[symbol].get(m, {}).get("buy", 0.0) for m in taker_minutes)
        sell = sum(self._taker_buckets[symbol].get(m, {}).get("sell", 0.0) for m in taker_minutes)
        cvd_minutes = range(minute - CVD_WINDOW_MINUTES + 1, minute + 1)
        cvd = sum(self._cvd_buckets[symbol].get(m, 0.0) for m in cvd_minutes)
        cvd_5m_ago = sum(value for m, value in self._cvd_buckets[symbol].items() if m <= minute - 5)
        history = []
        cumulative_cvd = 0.0
        for current in cvd_minutes:
            cumulative_cvd += self._cvd_buckets[symbol].get(current, 0.0)
            history.append(cumulative_cvd)

        snapshot.update({
            "taker_buy_volume_5m": buy,
            "taker_sell_volume_5m": sell,
            "taker_ratio": safe_div(buy, sell, default=1.0),
            "cvd": cvd,
            "cvd_5m_ago": cvd_5m_ago,
            "cvd_slope": cvd - cvd_5m_ago,
            "cvd_history": history,
        })

        # ---- V3 Phase 2 - Whale cluster detection ----
        self._update_whale_cluster(symbol, minute)

    def _prune_whale_trades(self, symbol: str, current_minute: int) -> None:
        """Remove whale trades outside the cluster window."""
        window_ms = settings.WHALE_CLUSTER_WINDOW_MINUTES * 60_000
        cutoff = current_minute * 60_000 - window_ms
        while self._whale_trades[symbol] and self._whale_trades[symbol][0]["time"] < cutoff:
            self._whale_trades[symbol].popleft()

    def _update_whale_cluster(self, symbol: str, current_minute: int) -> None:
        """Detect whale cluster and imbalance for a symbol."""
        snapshot = self.snapshots.get(symbol)
        if snapshot is None:
            return

        self._prune_whale_trades(symbol, current_minute)
        whales = list(self._whale_trades[symbol])

        if not whales:
            snapshot["whale_cluster_active"] = False
            snapshot["whale_cluster_count"] = 0
            snapshot["whale_buy_usdt"] = 0.0
            snapshot["whale_sell_usdt"] = 0.0
            snapshot["whale_imbalance_ratio"] = 1.0
            snapshot["whale_total_usdt"] = 0.0
            return

        buy_usdt = sum(w["usdt_value"] for w in whales if w["side"] == "buy")
        sell_usdt = sum(w["usdt_value"] for w in whales if w["side"] == "sell")
        total_usdt = buy_usdt + sell_usdt
        count = len(whales)

        # Imbalance ratio: buy/sell (or sell/buy if sell dominates)
        if buy_usdt > sell_usdt:
            imbalance_ratio = safe_div(buy_usdt, sell_usdt, default=1.0)
            imbalance_side = "buy"
        else:
            imbalance_ratio = safe_div(sell_usdt, buy_usdt, default=1.0)
            imbalance_side = "sell"

        cluster_active = count >= settings.WHALE_CLUSTER_MIN_COUNT
        strong_imbalance = imbalance_ratio >= settings.WHALE_BUY_SELL_IMBALANCE_RATIO

        snapshot["whale_cluster_active"] = cluster_active
        snapshot["whale_cluster_count"] = count
        snapshot["whale_buy_usdt"] = round(buy_usdt, 2)
        snapshot["whale_sell_usdt"] = round(sell_usdt, 2)
        snapshot["whale_total_usdt"] = round(total_usdt, 2)
        snapshot["whale_imbalance_ratio"] = round(imbalance_ratio, 2)
        snapshot["whale_imbalance_side"] = imbalance_side
        snapshot["whale_signal"] = cluster_active and strong_imbalance

    def update_depth(self, symbol: str, payload: dict[str, Any]) -> None:
        snapshot = self.snapshots.get(symbol)
        if snapshot is None:
            return
        new_book = _book_from_payload(payload)
        if new_book["bids"] and new_book["asks"]:
            snapshot["previous_order_book"] = copy.deepcopy(snapshot.get("order_book") or new_book)
            snapshot["order_book"] = new_book
            snapshot["bids"], snapshot["asks"] = new_book["bids"], new_book["asks"]
            snapshot["best_bid"] = max(level["price"] for level in new_book["bids"])
            snapshot["best_ask"] = min(level["price"] for level in new_book["asks"])
            snapshot["bid_ask_imbalance"] = order_book_imbalance(new_book)
            snapshot["spread_pct"] = spread_pct(new_book)

    def update_mark_price(self, symbol: str, payload: dict[str, Any]) -> None:
        snapshot = self.snapshots.get(symbol)
        if snapshot is not None and "r" in payload:
            previous_funding = float(snapshot.get("funding_rate", payload["r"]))
            snapshot["funding_rate"] = float(payload["r"])
            snapshot["funding_rate_1m_ago"] = previous_funding

    def update_force_order(self, payload: dict[str, Any]) -> None:
        """Ingest Binance public liquidation (forceOrder) events."""
        order = payload.get("o", payload)
        symbol = str(order.get("s", "")).upper()
        if not symbol or symbol not in self.snapshots:
            return
        try:
            side = str(order.get("S", "")).upper()
            quantity = float(order.get("q", order.get("l", 0.0)))
            average_price = float(order.get("ap", 0.0) or order.get("p", 0.0))
            timestamp_ms = int(order.get("T", order.get("time", 0)))
            notional = quantity * average_price
        except (TypeError, ValueError):
            return
        if notional <= 0:
            return

        event = {
            "time": timestamp_ms,
            "side": "SELL" if side == "SELL" else "BUY",
            "quantity": quantity,
            "price": average_price,
            "notional": notional,
        }
        self._liquidations[symbol].append(event)
        self._refresh_liquidation_metrics(symbol)

    def _refresh_liquidation_metrics(self, symbol: str) -> None:
        snapshot = self.snapshots.get(symbol)
        if snapshot is None:
            return
        events = list(self._liquidations[symbol])
        now_ms = max((int(event["time"]) for event in events), default=0)
        if not now_ms:
            now_ms = int(time.time() * 1000)

        def window(minutes: int) -> list[dict[str, Any]]:
            cutoff = now_ms - minutes * 60_000
            return [event for event in events if int(event["time"]) >= cutoff]

        recent_5m = window(5)
        recent_15m = window(15)
        long_liquidations = [event for event in recent_15m if event["side"] == "SELL"]
        short_liquidations = [event for event in recent_15m if event["side"] == "BUY"]
        long_notional = sum(float(event["notional"]) for event in long_liquidations)
        short_notional = sum(float(event["notional"]) for event in short_liquidations)
        total_15m = long_notional + short_notional
        total_5m = sum(float(event["notional"]) for event in recent_5m)
        largest = max((float(event["notional"]) for event in recent_15m), default=0.0)
        price = float(snapshot.get("current_price", 0.0))
        atr = float(snapshot.get("atr_1m", 0.0))

        clusters: dict[str, float] = {}
        if price > 0:
            for event in recent_15m:
                distance_atr = abs(float(event["price"]) - price) / atr if atr > 0 else 0.0
                bucket = int(round(distance_atr * 2.0))
                key = f"{bucket // 2}.{bucket % 2}"
                clusters[key] = clusters.get(key, 0.0) + float(event["notional"])
            cluster_items = sorted(clusters.items(), key=lambda item: item[1], reverse=True)
        else:
            cluster_items = []

        if total_15m > 0:
            side_imbalance = safe_div(long_notional - short_notional, total_15m)
        else:
            side_imbalance = 0.0
        cascade_score = min(
            100.0,
            35.0 * min(1.0, len(recent_5m) / 5.0)
            + 35.0 * min(1.0, total_5m / 100_000.0)
            + 30.0 * min(1.0, abs(side_imbalance)),
        )
        dominant_side = "LONG" if long_notional > short_notional else "SHORT" if short_notional > long_notional else "NONE"
        snapshot.update({
            "liquidation_5m_notional": total_5m,
            "liquidation_15m_notional": total_15m,
            "liquidation_long_notional": long_notional,
            "liquidation_short_notional": short_notional,
            "liquidation_events_5m": len(recent_5m),
            "liquidation_events_15m": len(recent_15m),
            "liquidation_largest_event": largest,
            "liquidation_side_imbalance": side_imbalance,
            "liquidation_dominant_side": dominant_side,
            "liquidation_cascade_score": round(cascade_score, 2),
            "liquidation_clusters": [
                {"distance_bucket": key, "notional": round(notional, 2)}
                for key, notional in cluster_items[:8]
            ],
        })

    def update_oi(self, symbol: str, value: float) -> None:
        snapshot = self.snapshots.get(symbol)
        if snapshot is None:
            return
        history = self._oi_history[symbol]
        history.append(float(value))
        if len(history) > 20:
            del history[:len(history) - 20]
        snapshot["oi"] = history[-1]
        snapshot["oi_15m_ago"] = history[0]
        snapshot["oi_change_pct"] = pct_change(history[-1], history[0])

    def apply_oi_history(self, symbol: str, values: list[float], updated_at_ms: int) -> None:
        snapshot = self.snapshots.get(symbol)
        if snapshot is None or len(values) < 2:
            return
        previous, current = float(values[-2]), float(values[-1])
        snapshot.update({
            "oi": current,
            "oi_15m_ago": previous,
            "oi_change_pct": pct_change(current, previous),
            "oi_available": current > 0 and previous > 0,
            "oi_source": "binance_rest",
            "oi_history_updated_at_ms": int(updated_at_ms),
        })

    def apply_news(self, symbol: str, verdict: dict[str, Any]) -> None:
        if snapshot := self.snapshots.get(symbol):
            snapshot["negative_news_detected"] = bool(verdict.get("negative_news_detected"))
            snapshot["negative_headlines"] = verdict.get("negative_headlines", [])

    def apply_macro(self, macro: dict[str, Any]) -> None:
        for snapshot in self.snapshots.values():
            snapshot["macro_event_soon"] = bool(macro.get("macro_event_soon"))
            snapshot["high_impact_news_soon"] = bool(macro.get("high_impact_news_soon"))

    # ------------------------------------------------------------------ #
    # REST reconciliation (fallback when a WS stream is unavailable)
    # ------------------------------------------------------------------ #
    def merge_rest_candles(self, symbol: str, candles: list[dict[str, Any]],
                           quote_volume: float | None = None,
                           funding_rate: float | None = None) -> None:
        """Merge freshly fetched REST candles into RAM and recompute indicators."""
        snapshot = self.snapshots.get(symbol)
        if snapshot is None or not candles:
            return
        merged = {int(candle.get("time", 0)): dict(candle) for candle in snapshot.get("candles_1m", [])}
        for candle in candles:
            merged[int(candle["time"])] = dict(candle)
        ordered = [merged[key] for key in sorted(merged) if key > 0]
        if len(ordered) > MAX_CANDLE_HISTORY:
            ordered = ordered[-MAX_CANDLE_HISTORY:]
        snapshot["candles_1m"] = ordered
        snapshot["candles_3m"] = aggregate_candles(ordered, 3)
        snapshot["candles_5m"] = aggregate_candles(ordered, 5)
        snapshot["candles_15m"] = aggregate_candles(ordered, 15)
        snapshot["candles_1h"] = aggregate_candles(ordered, 60)
        snapshot["candles_4h"] = aggregate_candles(ordered, 240)
        snapshot["current_price"] = float(ordered[-1]["close"])
        snapshot["last_3_candles"] = ordered[-3:]
        if len(ordered) > 1:
            snapshot["price_1m_ago"] = float(ordered[-2]["close"])
        if quote_volume is not None:
            snapshot["quote_volume_24h"] = float(quote_volume)
        if funding_rate is not None:
            snapshot["funding_rate"] = float(funding_rate)
        self.refresh_derived(symbol)

    def apply_order_book(self, symbol: str, book: OrderBook) -> None:
        """Apply a REST or cached order book in the parsed ``OrderBook`` format."""
        self.update_depth(symbol, book)

    # ------------------------------------------------------------------ #
    # Derived / accessors
    # ------------------------------------------------------------------ #
    def _prune_buckets(self, symbol: str, current_minute: int) -> None:
        for store in (self._taker_buckets[symbol], self._cvd_buckets[symbol]):
            for minute in list(store):
                if minute < current_minute - CVD_WINDOW_MINUTES:
                    del store[minute]

    def _refresh_taker_from_candles(self, snapshot: SymbolData) -> None:
        """Derive taker flow from kline taker-buy volumes.

        Binance klines include taker-buy base volume, so the CVD / taker ratio is
        still available when the aggregated-trade WebSocket stream is unavailable.
        """
        candles = snapshot.get("candles_1m") or []
        if len(candles) < 5 or not any("taker_buy_volume" in candle for candle in candles):
            return

        def flow(window: list[dict[str, Any]]) -> tuple[float, float]:
            buy = sum(float(candle.get("taker_buy_volume", 0.0)) for candle in window)
            total = sum(float(candle.get("volume", 0.0)) for candle in window)
            return buy, max(total - buy, 0.0)

        buy_5m, sell_5m = flow(candles[-5:])
        buy_15m, sell_15m = flow(candles[-15:])
        cvd = buy_15m - sell_15m
        cvd_delta = (buy_5m - sell_5m)

        history: list[float] = []
        running = 0.0
        for candle in candles[-15:]:
            buy = float(candle.get("taker_buy_volume", 0.0))
            total = float(candle.get("volume", 0.0))
            running += buy - max(total - buy, 0.0)
            history.append(running)

        snapshot.update({
            "taker_buy_volume_5m": buy_5m,
            "taker_sell_volume_5m": sell_5m,
            "taker_ratio": safe_div(buy_5m, sell_5m, default=1.0),
            "cvd": cvd,
            "cvd_5m_ago": cvd - cvd_delta,
            "cvd_slope": cvd_delta,
            "cvd_history": history,
        })

    def refresh_derived(self, symbol: str) -> None:
        snapshot = self.snapshots.get(symbol)
        if snapshot is None or not snapshot.get("candles_1m"):
            return
        ind.calculate_all_indicators(snapshot)
        self._refresh_taker_from_candles(snapshot)
        snapshot["price_change_1m_pct"] = pct_change(
            float(snapshot.get("current_price", 0.0)), float(snapshot.get("price_1m_ago", 0.0))
        )
        history = snapshot.get("cvd_history")
        if history:
            snapshot["cvd_divergence"] = ind.cvd_divergence(
                snapshot["candles_1m"], cvd_history=history
            )
        if snapshot.get("order_book"):
            snapshot["spread_pct"] = spread_pct(snapshot["order_book"])
            snapshot["bid_ask_imbalance"] = order_book_imbalance(snapshot["order_book"])

    def snapshot(self, symbol: str) -> SymbolData | None:
        data = self.snapshots.get(symbol)
        # Shallow copy is enough: consumers never mutate nested candle/order-book objects.
        return dict(data) if data else None

    def all_snapshots(self) -> dict[str, SymbolData]:
        return {symbol: dict(data) for symbol, data in self.snapshots.items()}

    def btc_data(self) -> SymbolData:
        return self.snapshots.get("BTCUSDT", {"symbol": "BTCUSDT", "price_change_1m_pct": 0.0,
                                               "current_price": 0.0, "price_1m_ago": 0.0})


__all__ = ["MarketState"]
