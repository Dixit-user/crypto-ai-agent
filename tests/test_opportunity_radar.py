"""The always-on opportunity radar and the retail liquidity floor."""
from __future__ import annotations

import pytest

import engine.opportunity_radar as radar_module
from engine.opportunity_radar import _candles_for, build_opportunities
from filters.liquidity import check_liquidity
from utils.helpers import aggregate_candles


def make_candles(count: int = 60, base: float = 100.0, step: float = 0.05) -> list[dict]:
    candles = []
    price = base
    for index in range(count):
        price += step
        candles.append({
            "time": 1_700_000_000_000 + index * 60_000,
            "open": price - 0.02,
            "high": price + 0.04,
            "low": price - 0.05,
            "close": price,
            "volume": 1_000 + index,
        })
    return candles


def make_snapshot(symbol: str = "AAAUSDT") -> dict:
    candles = make_candles()
    price = candles[-1]["close"]
    return {
        "symbol": symbol,
        "current_price": price,
        "candles_1m": candles,
        "candles_3m": candles[::3],
        "ema_21": price - 0.3,
        "vwap": price - 0.2,
        "trend": "bullish",
        "atr_1m": 0.2,
        "atr_1m_pct": 0.2,
        "quote_volume_24h": 50_000_000.0,
        "spread_pct": 0.01,
        "best_bid": price - 0.01,
        "best_ask": price,
        "order_book": {"bids": [{"price": price - 0.01, "qty": 1000}],
                       "asks": [{"price": price, "qty": 1000}]},
    }


def make_row(symbol: str = "AAAUSDT", liquidity: bool = True, published: bool = False) -> dict:
    return {
        "symbol": symbol,
        "stages": {"liquidity": {"pass": liquidity}},
        "quote_volume_24h": 50_000_000.0,
        "spread_pct": 0.01,
        "rvol": 1.6,
        "atr_1m_pct": 0.2,
        "return_1m_pct": 0.2,
        "return_5m_pct": 0.5,
        "return_15m_pct": 0.3,
        "final_status": "REJECTED_VOLATILITY" if not published else "PUBLISHED",
        "final_reason": "RVOL too low: 1.60",
        "final_reason_code": "VOLATILITY_RVOL_TOO_LOW",
        "published": published,
        "hard_safety_status": "CLEAR",
    }


def test_radar_returns_a_trade_plan_for_liquid_symbols():
    snapshot = make_snapshot()
    ideas = build_opportunities({"AAAUSDT": snapshot}, [make_row()], limit=5)

    assert len(ideas) == 1
    idea = ideas[0]
    assert idea["direction"] == "LONG"
    assert idea["horizon"] in {"SCALP", "INTRADAY"}
    assert idea["tier"] == "WATCH"
    assert idea["entry"] > 0
    assert idea["stop_loss"] < idea["entry"] < idea["target_1"] < idea["target_2"]
    assert idea["holding_time"]
    assert "Buy AAA" in idea["summary"]
    assert idea["confidence"] >= 25
    assert idea["chart_interval"] in {"3m", "15m"}
    assert idea["action_advice"]
    assert idea["direction_plain"] == "UP"
    assert "go UP" in idea["direction_note"]
    assert "Why:" in idea["direction_note"]
    assert "above EMA21" in idea["direction_note"]
    assert idea["strategy"]
    assert idea["confidence_label"] in {"Low", "Moderate", "Good", "High"}
    assert "not a promise" in idea["probability_note"]


def test_radar_rebuilds_3m_candles_from_fresh_1m_history():
    """Stored candles_3m lags a whole minute; patterns must read fresh buckets."""
    snapshot = make_snapshot()
    snapshot["candles_3m"] = [{"time": 1, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}]

    fresh = _candles_for(snapshot, "3m")

    assert fresh == aggregate_candles(snapshot["candles_1m"], 3)
    assert all(bar["time"] % 180_000 == 0 for bar in fresh)
    assert fresh[-1]["close"] == snapshot["candles_1m"][-1]["close"]


def test_radar_targets_are_two_r_and_three_r():
    idea = build_opportunities({"AAAUSDT": make_snapshot()}, [make_row()], limit=5)[0]
    risk = abs(idea["entry"] - idea["stop_loss"])

    assert idea["target_1"] == pytest.approx(idea["entry"] + 2.0 * risk)
    assert idea["target_2"] == pytest.approx(idea["entry"] + 3.0 * risk)
    assert idea["risk_reward"] == 2.0


def test_radar_flags_extended_moves_as_late_entries():
    row = make_row()
    row["return_15m_pct"] = 3.0

    idea = build_opportunities({"AAAUSDT": make_snapshot()}, [row], limit=5)[0]

    assert idea["late_entry"] is True
    assert idea["grade"] == "EARLY"
    assert "extended" in idea["guidance"].lower()


def test_radar_never_returns_empty_in_a_quiet_market():
    """Flat, indicator-less snapshots still yield a ranked (weak) idea."""
    snapshot = make_snapshot()
    snapshot.pop("ema_21")
    snapshot.pop("vwap")
    snapshot.pop("trend")
    row = make_row()
    row.update({
        "rvol": 0.01,
        "return_1m_pct": 0.0,
        "return_5m_pct": 0.0,
        "return_15m_pct": -0.02,
    })

    ideas = build_opportunities({"AAAUSDT": snapshot}, [row], limit=5)

    assert len(ideas) == 1
    assert ideas[0]["direction"] == "SHORT"
    assert ideas[0]["weak_setup"] is True
    assert "quiet" in ideas[0]["guidance"].lower()


def test_fresh_entry_is_ranked_above_an_extended_one():
    snapshots = {"AAAUSDT": make_snapshot("AAAUSDT"), "BBBUSDT": make_snapshot("BBBUSDT")}
    late_row = make_row("AAAUSDT")
    late_row["return_15m_pct"] = 3.0
    fresh_row = make_row("BBBUSDT")

    ideas = build_opportunities(snapshots, [late_row, fresh_row], limit=5)

    assert ideas[0]["symbol"] == "BBBUSDT"
    assert ideas[0]["late_entry"] is False
    assert ideas[1]["late_entry"] is True


def test_radar_marks_published_alerts_ready_and_skips_illiquid_symbols():
    snapshots = {"AAAUSDT": make_snapshot(), "BBBUSDT": make_snapshot("BBBUSDT")}
    rows = [
        make_row("AAAUSDT", published=True),
        make_row("BBBUSDT", liquidity=False),
    ]
    ideas = build_opportunities(snapshots, rows, limit=5)

    assert [idea["symbol"] for idea in ideas] == ["AAAUSDT"]
    assert ideas[0]["tier"] == "READY"


def test_radar_skips_stale_market_data():
    row = make_row()
    row["data_age_ms"] = radar_module.C.MAX_DATA_AGE_MS + 1

    ideas = build_opportunities({"AAAUSDT": make_snapshot()}, [row], limit=5)

    assert ideas == []


def make_bearish_snapshot() -> dict:
    """Price below EMA/VWAP with bearish structure -> momentum says SHORT."""
    snapshot = make_snapshot()
    price = snapshot["current_price"]
    snapshot["ema_21"] = price + 0.5
    snapshot["vwap"] = price + 0.4
    snapshot["trend"] = "bearish"
    return snapshot


def make_bearish_row() -> dict:
    row = make_row()
    row.update({"return_1m_pct": -0.2, "return_5m_pct": -0.4, "return_15m_pct": -0.2})
    return row


def pattern(direction: str = "LONG", *, confirmed: bool = True) -> dict:
    return {
        "name": "HAMMER" if direction == "LONG" else "SHOOTING_STAR",
        "label": "Hammer reversal" if direction == "LONG" else "Shooting star",
        "direction": direction,
        "strength": 0.75,
        "invalidation": 97.5,
        "timeframe": "3m",
        "confirmed": confirmed,
        "confirmation_note": (
            "next candle closed above the pattern body" if confirmed
            else "waiting for the next closed candle to confirm"
        ),
        "volume_ratio": 1.8,
        "sr_distance_pct": 0.2,
    }


def test_confirmed_reversal_candle_flips_a_scalp_to_the_pattern_side(monkeypatch):
    monkeypatch.setattr(radar_module, "detect_pattern", lambda *a, **k: pattern("LONG"))
    monkeypatch.setattr(radar_module, "detect_pending_pattern", lambda *a, **k: None)

    idea = build_opportunities(
        {"AAAUSDT": make_bearish_snapshot()}, [make_bearish_row()], limit=5
    )[0]

    assert idea["direction"] == "LONG"
    assert idea["pattern_flip"] is True
    assert idea["entry_timeframe"] == "3m"
    assert "flips LONG" in idea["direction_note"]


def test_pending_reversal_candle_blocks_a_confident_opposite_scalp(monkeypatch):
    monkeypatch.setattr(radar_module, "detect_pattern", lambda *a, **k: None)
    monkeypatch.setattr(
        radar_module, "detect_pending_pattern", lambda *a, **k: pattern("LONG", confirmed=False)
    )

    idea = build_opportunities(
        {"AAAUSDT": make_bearish_snapshot()}, [make_bearish_row()], limit=5
    )[0]

    assert idea["direction"] == "SHORT"
    assert idea["pattern_conflict"] is True
    assert idea["grade"] != "STRONG"
    assert "wait for the next" in idea["action_advice"].lower()


def test_radar_explains_why_a_late_idea_ranks_below_a_fresh_one():
    late_row = make_row("AAAUSDT")
    late_row["return_15m_pct"] = 3.0
    late_row["confidence"] = 95
    fresh_row = make_row("BBBUSDT")

    ideas = build_opportunities(
        {"AAAUSDT": make_snapshot("AAAUSDT"), "BBBUSDT": make_snapshot("BBBUSDT")},
        [late_row, fresh_row], limit=5,
    )

    assert ideas[0]["rank"] == 1
    assert ideas[0]["symbol"] == "BBBUSDT"
    late = next(item for item in ideas if item["symbol"] == "AAAUSDT")
    assert late["rank"] == 2
    assert "extended" in late["rank_note"]


def test_retail_liquidity_floor_accepts_a_20m_contract(monkeypatch):
    from config.settings import settings

    monkeypatch.setattr(settings, "MIN_QUOTE_VOLUME_24H", 10_000_000.0, raising=False)
    monkeypatch.setattr(settings, "MAX_SPREAD_PCT", 0.05, raising=False)
    monkeypatch.setattr(settings, "MIN_ORDER_BOOK_DEPTH_USDT", 25_000.0, raising=False)

    symbol = {
        "quote_volume_24h": 20_000_000.0,
        "best_bid": 100.0,
        "best_ask": 100.03,  # 0.03% spread
        "bids": [{"price": 100.0, "qty": 300}] * 5,
        "asks": [{"price": 100.03, "qty": 300}] * 5,
        "last_3_candles": make_candles()[-3:],
    }
    ok, score = check_liquidity(symbol)
    assert ok is True, score


def test_depth_band_covers_thin_top5_books(monkeypatch):
    """Top-5 alone can mislabel a liquid book as thin; the 0.1% band fixes that."""
    from config.settings import settings

    monkeypatch.setattr(settings, "MIN_QUOTE_VOLUME_24H", 10_000_000.0, raising=False)
    monkeypatch.setattr(settings, "MAX_SPREAD_PCT", 0.05, raising=False)
    monkeypatch.setattr(settings, "MIN_ORDER_BOOK_DEPTH_USDT", 25_000.0, raising=False)
    monkeypatch.setattr(settings, "DEPTH_BAND_PCT", 0.10, raising=False)

    symbol = {
        "quote_volume_24h": 50_000_000.0,
        "best_bid": 99.99,
        "best_ask": 100.01,
        "bids": [{"price": 99.99, "qty": 2}] * 5 + [{"price": 99.95, "qty": 500}] * 10,
        "asks": [{"price": 100.01, "qty": 2}] * 5 + [{"price": 100.05, "qty": 500}] * 10,
        "last_3_candles": make_candles()[-3:],
    }
    ok, score = check_liquidity(symbol)
    assert ok is True, score
    assert symbol["effective_depth_usdt"] > 25_000
