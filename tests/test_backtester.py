from backtester.grid import run_grid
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
        "max_drawdown_pct": 12.0,
    })
    assert weak is False
    assert len(weak_reasons) == 4
