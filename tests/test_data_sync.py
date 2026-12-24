from data.data_sync import CVD_WINDOW_MINUTES, MarketState
from data.candle_validator import is_stale, validate_candle


def test_agg_trade_cvd_history_is_cumulative_within_recent_window():
    state = MarketState()
    state.seed_symbol("BTCUSDT", {"symbol": "BTCUSDT"})
    current_minute = 28_000_000

    for offset, quantity, buyer_is_maker in (
        (-2, 2.0, False),
        (-1, 3.0, False),
        (0, 1.0, True),
    ):
        state.update_agg_trade("BTCUSDT", {
            "T": (current_minute + offset) * 60_000,
            "q": str(quantity),
            "p": "100",
            "m": buyer_is_maker,
        })

    snapshot = state.snapshot("BTCUSDT")
    assert snapshot is not None
    assert len(snapshot["cvd_history"]) == CVD_WINDOW_MINUTES
    assert snapshot["cvd_history"][-3:] == [2.0, 5.0, 4.0]


def test_candle_gap_does_not_make_candle_invalid_for_live_reconciliation():
    candle = {
        "time": 960_000,
        "open": 100.0,
        "high": 101.0,
        "low": 99.0,
        "close": 100.5,
        "volume": 10.0,
    }

    assert validate_candle(candle, previous_time_ms=0, interval="1m") == candle


def test_staleness_allows_one_full_longer_interval_of_grace():
    now_ms = 4 * 60 * 60 * 1000
    ten_hours_old = now_ms - 10 * 60 * 60 * 1000

    assert is_stale(ten_hours_old, max_age_ms=120_000, now_ms=now_ms, interval="4h")
    assert not is_stale(
        now_ms - 7 * 60 * 60 * 1000,
        max_age_ms=120_000,
        now_ms=now_ms,
        interval="4h",
    )
