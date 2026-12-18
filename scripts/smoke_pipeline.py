"""Offline smoke test for Phases 2-6 using a deterministic synthetic snapshot."""
from __future__ import annotations

from analysis.strategies import detect_strategy
from data.data_sync import MarketState
from engine.prediction import calculate_probability, calculate_trade_parameters
from engine.risk_manager import evaluate_risk
from engine.scoring import calculate_tqs
from filters.scanner import scan_universe
from utils.helpers import aggregate_candles, now_utc


def synthetic_snapshot() -> dict:
    candles = []
    price = 96.0
    # Generate fresh timestamps anchored to "now" so the scanner's freshness gate
    # (MAX_DATA_AGE_MS) does not reject synthetic test data.
    base_ms = int(now_utc().timestamp() * 1000) - 120 * 60_000
    for i in range(120):
        price += 0.03
        volume = 5000.0 if i == 119 else 1000.0
        candles.append({
            "time": base_ms + i * 60_000,
            "open": price - 0.05,
            "high": price + (0.35 if i == 119 else 0.20),
            "low": price - (0.65 if i == 119 else 0.20),
            "close": price,
            "volume": volume,
            "quote_volume": volume * price,
            "trades_count": 100,
        })
    # Force the final candle to close near 100 with a +0.8 % 1m move.
    candles[-2]["close"] = 99.2
    candles[-2]["open"] = 99.15
    candles[-2]["high"] = 99.4
    candles[-2]["low"] = 99.0
    candles[-1].update({"open": 99.2, "high": 100.4, "low": 98.9, "close": 100.0})

    state = MarketState()
    state.seed_symbol("ETHUSDT", {
        "symbol": "ETHUSDT",
        "candles_1m": candles,
        "quote_volume_24h": 200_000_000.0,
        "funding_rate": 0.0001,
        "oi": 1030.0,
        "oi_15m_ago": 1000.0,
        "taker_buy_volume_5m": 1500.0,
        "taker_sell_volume_5m": 1000.0,
        "cvd": 500.0,
        "cvd_5m_ago": 100.0,
    })
    snapshot = state.snapshots["ETHUSDT"]
    snapshot.update({
        "best_bid": 100.0,
        "best_ask": 100.01,
        "bids": [{"price": 100.0, "qty": 1000.0}] * 5,
        "asks": [{"price": 100.01, "qty": 400.0}] * 5,
        "order_book": {
            "bids": [{"price": 100.0, "qty": 1000.0}] * 5,
            "asks": [{"price": 100.01, "qty": 400.0}] * 5,
        },
        "previous_order_book": {
            "bids": [{"price": 100.0, "qty": 1000.0}] * 5,
            "asks": [{"price": 100.01, "qty": 900.0}] * 5,
        },
        "bid_ask_imbalance": 0.428,
        "spread_pct": 0.01,
        "negative_news_detected": False,
        "macro_event_soon": False,
        "current_spread_pct": 0.01,
        "high_impact_news_soon": False,
        "candles_15m": aggregate_candles(candles, 15),
        "nearest_resistance_price": 104.0,
        "nearest_support_price": 98.0,
    })
    return snapshot


def main() -> None:
    data = synthetic_snapshot()
    print("price", data["current_price"], "vwap", round(data["vwap"], 3),
          "ema9", round(data["ema_9"], 3), "ema21", round(data["ema_21"], 3))
    print("atr1m", round(data["atr_1m"], 4), "atr3m", round(data["atr_3m"], 4),
          "rsi", round(data["rsi"], 2), "rvol", round(data["rvol"], 2))
    print("support", data["nearest_support_distance_pct"],
          "resistance", data["nearest_resistance_distance_pct"])
    shortlist = scan_universe({"ETHUSDT": data}, {"price_change_1m_pct": 0.1})
    print("shortlist", [(item["symbol"], round(item["mos"], 1)) for item in shortlist])

    direction, strategy, confidence = detect_strategy(data)
    print("strategy", direction, strategy, confidence)
    params = calculate_trade_parameters(data, direction or "LONG")
    print("params", {k: params.get(k) for k in ("entry", "stop_loss", "target_1", "target_2", "risk_reward")})
    probability = calculate_probability(data, direction or "LONG", strategy)
    tqs = calculate_tqs(data, params, direction or "LONG")
    print("probability", probability, "tqs", tqs)
    risk, reason = evaluate_risk(
        data, params,
        {"total_balance": 10_000, "available_margin": 2_000, "risk_per_trade_pct": 0.5,
         "starting_balance": 10_000, "daily_pnl": 0.0, "max_leverage": 10},
        [],
    )
    print("risk", reason, risk)


if __name__ == "__main__":
    main()
