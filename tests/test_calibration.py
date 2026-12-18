from engine.calibration import build_calibration_report


def _signal(outcome: str, strategy: str = "Micro-Momentum") -> dict:
    return {
        "outcome": outcome,
        "status": "CLOSED",
        "strategy_type": strategy,
        "tqs_score": 80,
    }


def test_calibration_flags_weak_win_rate_and_returns_overrides():
    signals = [_signal("SL_HIT") for _ in range(14)] + [_signal("T1_HIT") for _ in range(6)]
    journal = [{"actual_pnl_pct": 1.5}] * 6 + [{"actual_pnl_pct": -1.0}] * 14

    report = build_calibration_report(signals, journal)

    assert report["decided_trades"] == 20
    assert report["win_rate_pct"] == 30.0
    assert report["profit_factor"] == 0.64
    assert report["suggested_thresholds"]["MOS_THRESHOLD"] > 70
    assert report["suggested_thresholds"]["TQS_THRESHOLD"] > 75
    assert any("below 45" in item for item in report["recommendations"])


def test_calibration_holds_thresholds_with_small_sample():
    report = build_calibration_report([_signal("T1_HIT")])

    assert report["suggested_thresholds"] == {}
    assert any("keep current thresholds" in item for item in report["recommendations"])
