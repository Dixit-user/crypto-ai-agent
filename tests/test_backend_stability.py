from data.candle_validator import is_stale, validate_candle


def test_missing_candle_gap_does_not_reject_next_valid_candle():
    candle = {
        "time": 960_000,
        "open": 100.0,
        "high": 101.0,
        "low": 99.0,
        "close": 100.5,
        "volume": 10.0,
    }

    assert validate_candle(candle, previous_time_ms=0) == candle


def test_staleness_grace_scales_with_candle_interval():
    now_ms = 20 * 24 * 60 * 60 * 1000

    assert is_stale(
        now_ms - 10 * 60 * 60 * 1000,
        max_age_ms=120_000,
        now_ms=now_ms,
        interval="4h",
    )
    assert not is_stale(
        now_ms - 7 * 60 * 60 * 1000,
        max_age_ms=120_000,
        now_ms=now_ms,
        interval="4h",
    )
