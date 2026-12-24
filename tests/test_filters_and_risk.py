from analysis.indicators import adx, atr, bollinger_bands, ema, rsi, stochastic, vwap
from analysis.market_intelligence import adaptive_volatility_limits, market_regime, volume_profile
from data.data_sync import MarketState
from engine.risk_manager import calculate_position_size, calculate_required_leverage, check_circuit_breakers
from filters.liquidity import check_liquidity
from filters.market_structure import check_market_structure
from filters.volatility import check_volatility
from utils.helpers import clamp, pct_change, safe_div
from mcp.client import MCPCallError, MCPClient
from mcp.fusion import fuse_mcp
from filters.derivatives import check_derivatives
from filters.market_structure import check_market_structure
from filters.scanner import symbol_sector
from analysis.strategies import detect_strategy, _apply_htf_context


def make_candles(count=120, base=100.0, step=0.05):
    candles = []
    price = base
    for i in range(count):
        price += step
        candles.append({
            "time": 1700000000000 + i * 60000,
            "open": price - 0.02,
            "high": price + 0.04,
            "low": price - 0.04,
            "close": price,
            "volume": 1000 + i,
            "quote_volume": (1000 + i) * price,
            "trades_count": 100 + i,
        })
    return candles


def test_safe_div_helpers():
    assert safe_div(1, 0) == 0.0
    assert pct_change(101, 100) == 1.0
    assert clamp(10, 0, 5) == 5


def test_liquidity_pass_and_fail():
    candles = make_candles(60)
    symbol = {
        "quote_volume_24h": 200_000_000.0,
        "best_bid": 100.0,
        "best_ask": 100.01,
        "bids": [{"price": 100.0, "qty": 1000}] * 5,
        "asks": [{"price": 100.01, "qty": 1000}] * 5,
        "last_3_candles": candles[-3:],
    }
    ok, score = check_liquidity(symbol)
    assert ok is True
    assert score >= 0

    symbol_bad = dict(symbol)
    symbol_bad["quote_volume_24h"] = 1_000.0
    ok2, reason = check_liquidity(symbol_bad)
    assert ok2 is False
    assert "Volume" in str(reason)


def test_liquidity_uses_percentile_rank_when_universe_rank_is_present():
    candles = make_candles(60)
    common = {
        "quote_volume_24h": 20_000_000.0,
        "volume_percentile": 0.75,
        "best_bid": 100.0,
        "best_ask": 100.01,
        "bids": [{"price": 100.0, "qty": 1000}] * 5,
        "asks": [{"price": 100.0, "qty": 1000}] * 5,
        "last_3_candles": candles[-3:],
    }
    ok, score = check_liquidity(common)
    assert ok is True
    assert score > 0

    low_volume = dict(common)
    low_volume["quote_volume_24h"] = 2_000_000.0
    low_volume["volume_percentile"] = 0.50
    ok, reason = check_liquidity(low_volume)
    assert ok is False
    assert "percentile" in str(reason).lower()


def test_volatility_uses_normalized_atr_expansion():
    candles = make_candles(120)
    now_ms = int(__import__("time").time() * 1000)
    for index, candle in enumerate(candles):
        candle["time"] = now_ms - (len(candles) - index) * 60_000
    last = candles[-1]
    last.update({"high": last["close"] + 2.0, "low": last["close"] - 2.0})
    symbol = {
        "current_price": last["close"],
        "price_1m_ago": candles[-2]["close"],
        "candles_1m": candles,
        "candles_3m": candles[::3],
        "adaptive_volatility_limits": {},
        "bids": [],
        "asks": [],
    }
    ok, score = check_volatility(symbol)
    assert symbol["normalized_atr"] > 0
    assert "atr_30d_avg" in symbol
    assert isinstance(symbol["atr_expanding"], bool)
    assert ok is True
    assert score >= 0


def test_high_rvol_momentum_relaxes_volatility_caps():
    candles = make_candles(120)
    now_ms = int(__import__("time").time() * 1000)
    for index, candle in enumerate(candles):
        candle["time"] = now_ms - (len(candles) - index) * 60_000
    last = candles[-1]
    last.update({"high": last["close"] + 3.0, "low": last["close"] - 1.0,
                 "volume": 5000.0})
    for candle in candles[-10:-1]:
        candle["volume"] = 100.0
    symbol = {
        "current_price": last["close"],
        "price_1m_ago": candles[-2]["close"],
        "candles_1m": candles,
        "candles_3m": candles[::3],
        "adaptive_volatility_limits": {},
    }
    ok, _score = check_volatility(symbol)
    assert ok is True
    assert symbol["momentum_mode"] is True
    assert symbol["effective_atr_1m_max_pct"] == 4.0
    assert symbol["effective_atr_3m_max_pct"] == 6.0
    assert symbol["effective_price_change_max_pct"] == 10.0


def test_indicators_basic():
    candles = make_candles(80)
    assert ema([1, 2, 3, 4, 5], 3) > 0
    assert atr(candles, 14) > 0
    assert 0 <= rsi(candles, 14) <= 100
    assert vwap(candles) > 0
    middle, upper, lower, width = bollinger_bands([float(c["close"]) for c in candles])
    assert lower <= middle <= upper
    assert width >= 0
    stochastic_k, stochastic_d = stochastic(candles)
    assert 0 <= stochastic_k <= 100
    assert 0 <= stochastic_d <= 100
    adx_value, plus_di, minus_di = adx(candles)
    assert adx_value >= 0
    assert plus_di >= 0
    assert minus_di >= 0


def test_market_intelligence_volume_profile_and_regime():
    candles = make_candles(100)
    profile = volume_profile(candles)
    assert profile["poc"] > 0
    assert profile["value_area_high"] >= profile["poc"] >= profile["value_area_low"]
    assert isinstance(profile["high_volume_nodes"], list)

    symbol = {
        "candles_1m": candles,
        "atr_1m_pct": 0.20,
        "adx": 30.0,
    }
    regime = market_regime(symbol)
    assert regime["regime"] in {"trending", "ranging", "transitional", "unknown"}
    assert regime["volatility"] in {"high", "normal", "low", "unknown"}

    adaptive = adaptive_volatility_limits(symbol)
    assert not adaptive or adaptive["min_atr_pct"] <= adaptive["max_atr_pct"]


def test_volume_profile_clamps_flat_candle_at_highest_price():
    profile = volume_profile([
        {"low": 100.0, "high": 105.0, "volume": 5.0},
        {"low": 105.0, "high": 105.0, "volume": 3.0},
    ], buckets=5)

    assert profile["value_area_high"] <= 105.0
    assert profile["poc"] <= 105.0


def test_liquidation_force_order_metrics():
    state = MarketState()
    state.seed_symbol("BTCUSDT", {
        "symbol": "BTCUSDT",
        "current_price": 100.0,
        "candles_1m": make_candles(60),
    })
    now_ms = 1_700_000_000_000
    for side in ("SELL", "SELL", "BUY"):
        state.update_force_order({
            "o": {
                "s": "BTCUSDT",
                "S": side,
                "q": "2",
                "ap": "100",
                "T": now_ms,
            }
        })
    snapshot = state.snapshot("BTCUSDT")
    assert snapshot is not None
    assert snapshot["liquidation_events_15m"] == 3
    assert snapshot["liquidation_15m_notional"] == 600.0
    assert snapshot["liquidation_dominant_side"] == "LONG"
    assert snapshot["liquidation_cascade_score"] > 0


def test_market_structure_rejects_btc_chaos():
    candles = make_candles(60)
    symbol = {
        "current_price": 100.0,
        "vwap": 99.5,
        "ema_9": 99.8,
        "ema_21": 99.6,
        "nearest_support_resistance_distance_pct": 2.0,
    }
    btc = {"price_change_1m_pct": 1.5}
    ok, reason = check_market_structure(symbol, btc)
    assert ok is False
    assert "BTC" in str(reason)


def test_position_sizing_and_leverage_caps():
    sizing, reason = calculate_position_size(10_000, 100.0, 99.0, risk_per_trade_pct=1.0)
    assert reason == "OK"
    assert sizing is not None
    assert sizing["risk_amount_usdt"] == 100.0
    assert sizing["position_size_coins"] == 100.0
    assert sizing["position_size_usdt"] == 10_000.0

    leverage, lev_reason = calculate_required_leverage(15_000, 1000, max_leverage=10)
    assert leverage is None
    assert "too high" in lev_reason.lower()


def test_position_sizing_uses_configured_risk_without_minimum_clamping():
    sizing, reason = calculate_position_size(10_000, 100.0, 99.0, risk_per_trade_pct=0.5)
    assert reason == "OK"
    assert sizing is not None
    assert sizing["risk_amount_usdt"] == 50.0
    assert sizing["position_size_coins"] == 50.0


def test_circuit_breakers():
    paused, reason = check_circuit_breakers(
        account_data={"starting_balance": 10_000, "daily_pnl": -500},
        active_signals=[],
        market_data={},
    )
    assert paused is True
    assert "loss limit" in reason.lower()


def test_derivatives_does_not_invent_missing_oi_momentum():
    symbol = {
        "oi": 600_000.0,
        "oi_15m_ago": 0.0,
        "funding_rate": 0.0,
        "taker_buy_volume_5m": 100.0,
        "taker_sell_volume_5m": 100.0,
        "cvd": 0.0,
        "cvd_5m_ago": 0.0,
    }
    ok, _score = check_derivatives(symbol)
    assert ok is True
    assert symbol["oi_available"] is False
    assert symbol["oi_change_pct"] == 0.0
    assert symbol["oi_data_gap_fallback"] is True


def test_mcp_fusion_rejects_unknown_write_tool():
    client = MCPClient(
        "http://localhost:9999",
        enabled=True,
        allowed_tools={"market_data"},
    )
    try:
        import asyncio
        asyncio.run(client.call_tool("withdraw", {"symbol": "BTCUSDT"}))
    except MCPCallError as exc:
        assert "blocked" in str(exc).lower()
    else:
        raise AssertionError("write tool should be blocked")


def test_mcp_fusion_preserves_quality_and_oi_source():
    symbol = {"mcp": {}, "oi": 100.0, "oi_15m_ago": 90.0}
    mcp = fuse_mcp(symbol, {
        "quality_score": 92,
        "sentiment_score": 0.75,
        "whale_score": -0.25,
        "oi": 120.0,
        "oi_15m_ago": 100.0,
    })
    assert mcp["status"] == "available"
    assert mcp["quality_score"] == 92
    assert mcp["sentiment_score"] == 0.75
    assert symbol["oi"] == 120.0
    assert symbol["oi_source"] == "mcp"


def test_market_structure_penalizes_vwap_overextension():
    symbol = {
        "current_price": 103.5,
        "vwap": 100.0,
        "ema_9": 103.0,
        "ema_21": 102.0,
        "nearest_support_resistance_distance_pct": 2.0,
        "adx": 25.0,
        "rsi": 60.0,
        "macd_hist": 1.0,
    }
    ok, score = check_market_structure(symbol)
    assert ok is True
    assert abs(symbol["vwap_distance_pct"] - 3.5) < 0.001
    assert symbol["overextension"] == "high"
    assert float(score) < 100.0


def test_htf_conflict_reduces_strategy_confidence():
    direct = {
        "htf_15m_direction": "bearish",
        "htf_1h_direction": "bearish",
    }
    direct_confidence = _apply_htf_context(direct, "LONG", 0.85)
    assert direct_confidence == 0.55
    assert direct["htf_conflict"] == "strong"

    symbol = {
        "current_price": 103.0,
        "vwap": 102.0,
        "rvol": 2.0,
        "taker_ratio": 1.5,
        "cvd_slope": 1.0,
        "bid_ask_imbalance": 0.5,
        "nearest_resistance_distance_pct": 2.0,
        "nearest_support_distance_pct": 2.0,
        "bids": [{"price": 102.0, "qty": 100}],
        "asks": [{"price": 102.2, "qty": 50}],
        "previous_order_book": {
            "bids": [{"price": 101.0, "qty": 100}],
            "asks": [{"price": 102.2, "qty": 100}],
        },
        "htf_15m_direction": "bearish",
        "htf_1h_direction": "bearish",
        "confirmed_candle_pattern": None,
    }
    direction, strategy, confidence = detect_strategy(symbol)
    if direction:
        assert direction == "LONG"
        assert confidence <= 0.55
        assert symbol["htf_conflict"] == "strong"


def test_sector_diversification_mapping():
    assert symbol_sector("DOGEUSDT") == "meme"
    assert symbol_sector("BTCUSDT") == "layer1"
    assert symbol_sector("NEWCOINUSDT") == "other"
