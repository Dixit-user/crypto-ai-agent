from analysis.strategies import detect_strategy
from engine.prediction import calculate_probability, calculate_trade_parameters
from engine.risk_manager import evaluate_risk
from engine.scoring import calculate_tqs
from filters.scanner import scan_universe
from scripts.smoke_pipeline import synthetic_snapshot


def test_full_scan_to_risk_pipeline():
    data = synthetic_snapshot()
    shortlist = scan_universe({"ETHUSDT": data}, {"price_change_1m_pct": 0.1})
    assert shortlist, "synthetic momentum snapshot should pass the four filters"
    assert shortlist[0]["mos"] >= 70

    direction, strategy, confidence = detect_strategy(data)
    assert direction == "LONG"
    assert strategy == "Micro-Momentum"
    assert confidence == 0.85

    params = calculate_trade_parameters(data, direction)
    assert params["stop_loss"] < params["entry"] < params["target_1"] < params["target_2"]
    assert params["risk_reward"] >= 2.0

    probability = calculate_probability(data, direction, strategy)
    assert 55 <= probability <= 85

    tqs = calculate_tqs(data, params, direction)
    assert tqs >= 75

    risk, reason = evaluate_risk(
        data, params,
        {"total_balance": 10_000, "available_margin": 2_000, "risk_per_trade_pct": 0.5,
         "starting_balance": 10_000, "daily_pnl": 0.0, "max_leverage": 10},
        [],
    )
    assert reason == "OK"
    assert risk is not None
    assert risk["leverage"] <= 10
    assert risk["position_size_usdt"] > 0


def test_negative_news_hard_rejects_probability():
    data = synthetic_snapshot()
    params = calculate_trade_parameters(data, "LONG")
    clean = calculate_probability(data, "LONG", "Micro-Momentum")
    data["negative_news_detected"] = True
    dirty = calculate_probability(data, "LONG", "Micro-Momentum")
    assert dirty == 55
    assert dirty < clean
    assert params["risk_reward"] >= 2.0


def test_reasoning_only_mentions_taker_flow_in_trade_direction():
    from engine.prediction import build_reasoning

    data = synthetic_snapshot()
    data["taker_ratio"] = 0.9
    long_reason = build_reasoning(data, "LONG", "Micro-Momentum")
    assert "taker buy aggression" not in long_reason
    data["taker_ratio"] = 0.7
    short_reason = build_reasoning(data, "SHORT", "Micro-Momentum")
    assert "taker sell aggression" in short_reason
