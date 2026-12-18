from analysis.signal_generator import generate_confluence_signal


def _base(direction: str) -> dict:
    price = 100.0
    if direction == "LONG":
        return {
            "current_price": price,
            "vwap": 99.0,
            "ema_21": 98.0,
            "macd_hist": 0.2,
            "cvd_slope": 12.0,
            "oi_change_pct": 3.0,
            "nearest_support_distance_pct": 0.3,
            "nearest_resistance_distance_pct": 2.0,
            "candles_1m": [],
        }
    return {
        "current_price": 97.0,
        "vwap": 98.0,
        "ema_21": 99.0,
        "macd_hist": -0.2,
        "cvd_slope": -12.0,
        "oi_change_pct": 3.0,
        "nearest_support_distance_pct": 2.0,
        "nearest_resistance_distance_pct": 0.3,
        "candles_1m": [],
    }


def test_generate_exact_long_confluence_signal():
    signal = generate_confluence_signal(_base("LONG"))
    assert signal["confirmed"] is True
    assert signal["direction"] == "LONG"
    assert signal["strategy_type"] == "Confluence"
    assert signal["confidence"] == 100.0
    assert all(signal["confirmations"].values())


def test_generate_exact_short_confluence_signal():
    signal = generate_confluence_signal(_base("SHORT"))
    assert signal["confirmed"] is True
    assert signal["direction"] == "SHORT"


def test_missing_oi_confirmation_rejects_signal():
    data = _base("LONG")
    data["oi_change_pct"] = 0.0
    signal = generate_confluence_signal(data)
    assert signal["confirmed"] is False
    assert signal["direction"] is None
