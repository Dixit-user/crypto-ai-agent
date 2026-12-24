import asyncio
from types import SimpleNamespace

import pytest
from binance_common.errors import RateLimitBanError

import data.binance_rest as rest_module
from data.binance_rest import BinanceREST
from data.data_sync import MarketState


class FakeSDKResponse:
    def __init__(self, payload) -> None:
        self.payload = payload

    def data(self):
        return self.payload


def _mock_sdk(client, monkeypatch, **methods):
    rest_api = SimpleNamespace(**methods)
    monkeypatch.setattr(
        client,
        "_sdk_client_for_thread",
        lambda: SimpleNamespace(rest_api=rest_api),
    )
    return rest_api


def test_sdk_configuration_is_public_and_uses_testnet_base_url():
    config = SimpleNamespace(
        BINANCE_TESTNET=True,
        BINANCE_FUTURES_REST=rest_module.C.BINANCE_FUTURES_REST,
        BINANCE_API_KEY="placeholder-key",
        BINANCE_API_SECRET="placeholder-secret",
        REST_CONCURRENCY=1,
        REST_WEIGHT_LIMIT=100,
    )
    client = BinanceREST(config)

    assert client._sdk_configuration.base_path == rest_module.C.BINANCE_FUTURES_TESTNET_REST
    assert client._sdk_configuration.api_key is None
    assert client._sdk_configuration.api_secret is None


def test_exchange_info_uses_sdk_and_filters_usdt_perpetuals(monkeypatch):
    client = BinanceREST()
    payload = SimpleNamespace(to_dict=lambda: {
        "symbols": [
            {
                "symbol": "BTCUSDT",
                "quoteAsset": "USDT",
                "contractType": "PERPETUAL",
                "status": "TRADING",
                "baseAsset": "BTC",
                "filters": [
                    {"filterType": "PRICE_FILTER", "tickSize": "0.10"},
                    {"filterType": "LOT_SIZE", "minQty": "0.001"},
                ],
            },
            {
                "symbol": "BTCUSDC",
                "quoteAsset": "USDC",
                "contractType": "PERPETUAL",
                "status": "TRADING",
                "baseAsset": "BTC",
                "filters": [],
            },
        ]
    })
    calls = []

    _mock_sdk(
        client,
        monkeypatch,
        exchange_information=lambda: (calls.append("exchange_information") or FakeSDKResponse(payload)),
    )

    result = asyncio.run(client.exchange_info())

    assert calls == ["exchange_information"]
    assert result == {
        "BTCUSDT": {
            "symbol": "BTCUSDT",
            "base_asset": "BTC",
            "quote_asset": "USDT",
            "tick_size": 0.1,
            "min_qty": 0.001,
            "is_active": True,
        }
    }


def test_klines_uses_sdk_and_normalizes_candle_rows(monkeypatch):
    client = BinanceREST()
    rows = [
        [60_000, "1.0", "1.2", "0.9", "1.1", "5", 119_999, "5.5", 8, "2", "2.2", "0"],
        [120_000, "1.1", "1.3", "1.0", "1.2", "6", 179_999, "7.0", 9, "3", "3.6", "0"],
    ]
    calls = []

    _mock_sdk(
        client,
        monkeypatch,
        kline_candlestick_data=lambda *args, **kwargs: (
            calls.append((args, kwargs)) or FakeSDKResponse(rows)
        ),
    )

    result = asyncio.run(client.klines("BTCUSDT", "1m", 2))

    assert calls == [(("BTCUSDT", "1m"), {"limit": 2})]
    assert [candle["time"] for candle in result] == [60_000, 120_000]


def test_open_interest_history_works_without_api_key(monkeypatch):
    client = BinanceREST()
    requests = []

    def fake_open_interest_statistics(symbol, period, limit):
        requests.append((symbol, period, limit))
        return FakeSDKResponse([
            SimpleNamespace(to_dict=lambda: {"sumOpenInterestValue": "1000"}),
            SimpleNamespace(to_dict=lambda: {"sumOpenInterestValue": "1050"}),
        ])

    _mock_sdk(client, monkeypatch, open_interest_statistics=fake_open_interest_statistics)
    history = asyncio.run(client.open_interest_hist("ETHUSDT"))

    assert history == [1000.0, 1050.0]
    assert requests == [("ETHUSDT", "15m", 2)]


def test_open_interest_history_propagates_ip_bans(monkeypatch):
    client = BinanceREST()

    def banned_request(*_args, **_kwargs):
        raise RateLimitBanError(status_code=418, retry_after=60)

    _mock_sdk(client, monkeypatch, open_interest_statistics=banned_request)

    with pytest.raises(RateLimitBanError):
        asyncio.run(client.open_interest_hist("ETHUSDT"))


def test_market_state_applies_two_point_oi_history():
    state = MarketState()
    state.seed_symbol("ETHUSDT", {"symbol": "ETHUSDT"})
    state.apply_oi_history("ETHUSDT", [1000.0, 1050.0], 123456)
    snapshot = state.snapshot("ETHUSDT")

    assert snapshot["oi"] == 1050.0
    assert snapshot["oi_15m_ago"] == 1000.0
    assert snapshot["oi_change_pct"] == 5.0
    assert snapshot["oi_source"] == "binance_rest"
    assert snapshot["oi_history_updated_at_ms"] == 123456


def test_funding_history_is_normalized(monkeypatch):
    client = BinanceREST()

    def fake_funding_rate_history(symbol, limit):
        assert symbol == "BTCUSDT"
        assert limit == 3
        return FakeSDKResponse([
            SimpleNamespace(to_dict=lambda: {"fundingTime": 1234, "fundingRate": "0.0001"})
        ])

    _mock_sdk(client, monkeypatch, get_funding_rate_history=fake_funding_rate_history)
    history = asyncio.run(client.funding_rate_history("BTCUSDT"))

    assert history == [{"funding_time": 1234.0, "funding_rate": 0.0001}]
