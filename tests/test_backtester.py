import math

from backtester.grid import (
    classify_regime,
    run_grid,
    run_walk_forward,
    simulate_detailed,
    split_in_out_sample,
)
from backtester.validate import qualify


def make_candles(count=320, trend=0.05):
    candles = []
    price = 100.0
    for index in range(count):
        price += trend if index % 20 < 10 else -trend * 0.2
        candles.append({
            "time": 1700000000000 + index * 60_000,
            "open": price - 0.02,
            "high": price + 0.10,
            "low": price - 0.10,
            "close": price,
            "volume": 1000.0 + (500.0 if index % 10 == 0 else 0.0),
        })
    return candles


def make_tradeable_candles(count=340):
    """Uptrend with a distant resistance wick so momentum trades trigger."""
    candles = []
    for index in range(count):
        price = 100 + 0.002 * index + 0.15 * math.sin(index / 3)
        high = 130.0 if index == 60 else price
        candles.append({
            "time": 1700000000000 + index * 60_000,
            "open": price - 0.06,
            "high": high,
            "low": price - 0.08,
            "close": price,
            "volume": 3000.0 if index >= 260 else 1000.0,
        })
    return candles


def test_backtester_grid_returns_ranked_candidates():
    results = run_grid(make_candles())
    assert len(results) == 48
    assert "min_rvol" in results[0]
    assert "atr_1m_max_pct" in results[0]
    assert "total_trades" in results[0]


def test_backtester_qualification_requires_all_safety_gates():
    qualified, reasons = qualify({
        "total_trades": 40,
        "win_rate_pct": 58.0,
        "profit_factor": 1.8,
        "max_drawdown_pct": 8.0,
    })
    assert qualified is True
    assert reasons == []

    weak, weak_reasons = qualify({
        "total_trades": 10,
        "win_rate_pct": 50.0,
        "profit_factor": 1.2,
        "max_drawdown_pct": 16.0,
    })
    assert weak is False
    assert len(weak_reasons) == 3
    assert any("trades" in reason for reason in weak_reasons)
    assert any("profit factor" in reason for reason in weak_reasons)
    assert any("drawdown" in reason for reason in weak_reasons)


def test_backtester_qualification_rejects_oos_and_regime_overfit():
    candidate = {
        "total_trades": 40,
        "profit_factor": 1.8,
        "max_drawdown_pct": 8.0,
        "out_of_sample": {
            "total_trades": 5,
            "profit_factor": 1.1,
            "max_drawdown_pct": 20.0,
        },
        "regimes": {
            "trending": {
                "total_trades": 20,
                "profit_factor": 1.6,
                "max_drawdown_pct": 6.0,
            },
            "sideways": {
                "total_trades": 0,
                "profit_factor": 0.0,
                "max_drawdown_pct": 0.0,
            },
        },
    }
    qualified, reasons = qualify(candidate)
    assert qualified is False
    assert any("out-of-sample fewer" in reason for reason in reasons)
    assert any("out-of-sample profit factor" in reason for reason in reasons)
    assert any("out-of-sample maximum drawdown" in reason for reason in reasons)
    assert any("no trades in sideways regime" in reason for reason in reasons)

    candidate["out_of_sample"] = {
        "total_trades": 15,
        "profit_factor": 1.5,
        "max_drawdown_pct": 9.0,
    }
    candidate["regimes"]["sideways"] = {
        "total_trades": 12,
        "profit_factor": 1.4,
        "max_drawdown_pct": 7.0,
    }
    qualified, reasons = qualify(candidate)
    assert qualified is True
    assert reasons == []


def test_realistic_cost_model_deducts_fees_slippage_and_funding():
    candles = make_tradeable_candles()
    free = simulate_detailed(
        candles,
        min_rvol=0.5,
        atr_1m_max_pct=3.0,
        atr_stop_multiplier=1.5,
        fee_per_side_pct=0.0,
        slippage_pct=0.0,
        funding_rate_8h_pct=0.0,
        max_hold_bars=20,
    )
    costed = simulate_detailed(
        candles,
        min_rvol=0.5,
        atr_1m_max_pct=3.0,
        atr_stop_multiplier=1.5,
        fee_per_side_pct=0.05,
        slippage_pct=0.025,
        funding_rate_8h_pct=0.01,
        max_hold_bars=20,
    )
    assert free["total_trades"] > 0
    assert costed["total_trades"] == free["total_trades"]
    assert free["total_fees_usdt"] == 0.0
    assert costed["total_fees_usdt"] > 0.0
    assert costed["total_slippage_usdt"] > 0.0
    assert costed["total_funding_usdt"] > 0.0
    assert costed["ending_balance"] < free["ending_balance"]
    trade = costed["trades"][0]
    assert trade["entry_fee_usdt"] > 0
    assert trade["exit_fee_usdt"] > 0
    assert trade["slippage_usdt"] > 0
    assert trade["entry_fill_price"] != trade["entry_price"]


def test_walk_forward_splits_data_and_reports_oos_and_regimes():
    candles = make_tradeable_candles(700)
    train, test = split_in_out_sample(candles, 0.70)
    assert len(train) > 260
    assert len(test) >= 300
    assert train[-1]["time"] < test[0]["time"]

    walk = run_walk_forward(
        candles,
        split_ratio=0.70,
        grid=[(0.5, 3.0, 1.5)],
        fee_per_side_pct=0.05,
        slippage_pct=0.025,
        funding_rate_8h_pct=0.01,
        max_hold_bars=20,
    )
    assert set(walk) >= {"in_sample", "out_of_sample", "regimes", "candidate", "qualified", "reasons"}
    assert set(walk["regimes"]) == {"trending", "sideways"}
    assert isinstance(walk["qualified"], bool)
    assert isinstance(walk["reasons"], list)
    assert classify_regime(candles[:40]) in {"trending", "sideways", "unknown"}
