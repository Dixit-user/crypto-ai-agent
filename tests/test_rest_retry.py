import asyncio

import data.binance_rest as rest_module
from data.binance_rest import BinanceREST
from data.data_sync import MarketState


class FakeResponse:
    def __init__(self, status: int, payload=None, headers=None) -> None:
        self.status = status
        self._payload = payload if payload is not None else []
        self.headers = headers or {}

    async def text(self) -> str:
        return "{}"

    async def json(self, content_type=None):
        return self._payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False


class FakeSession:
    closed = False

    def __init__(self, responses) -> None:
        self.responses = list(responses)
        self.calls = 0

    def get(self, url, params=None):
        response = self.responses[min(self.calls, len(self.responses) - 1)]
        self.calls += 1
        return response


def test_rest_client_retries_rate_limit(monkeypatch):
    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(rest_module.asyncio, "sleep", no_sleep)
    client = BinanceREST()
    client._session = FakeSession([
        FakeResponse(429, headers={"Retry-After": "0"}),
        FakeResponse(200, payload=[{"ok": True}]),
    ])

    result = asyncio.run(client._get("/fapi/v1/klines"))

    assert result == [{"ok": True}]
    assert client._session.calls == 2


def test_rest_client_raises_on_client_error(monkeypatch):
    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(rest_module.asyncio, "sleep", no_sleep)
    client = BinanceREST()
    client._session = FakeSession([FakeResponse(400)])

    try:
        asyncio.run(client._get("/fapi/v1/klines"))
    except RuntimeError as exc:
        assert "returned 400" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected RuntimeError")
    assert client._session.calls == 1


def test_rest_client_does_not_send_api_key_headers(monkeypatch):
    client = BinanceREST()
    captured = {}

    class Session:
        closed = False

    def fake_session(**kwargs):
        captured.update(kwargs)
        return Session()

    monkeypatch.setattr(rest_module.aiohttp, "ClientSession", fake_session)
    asyncio.run(client._session_obj())

    assert "headers" not in captured


def test_open_interest_history_works_without_api_key(monkeypatch):
    client = BinanceREST()
    monkeypatch.setattr(client.config, "BINANCE_API_KEY", "", raising=False)
    requests = []

    async def fake_get(path, params=None, weight=1):
        requests.append((path, params, weight))
        return [
            {"sumOpenInterestValue": "1000"},
            {"sumOpenInterestValue": "1050"},
        ]

    monkeypatch.setattr(client, "_get", fake_get)
    history = asyncio.run(client.open_interest_hist("ETHUSDT"))

    assert history == [1000.0, 1050.0]
    assert requests[0][0] == "/futures/data/openInterestHist"
    assert requests[0][1] == {"symbol": "ETHUSDT", "period": "15m", "limit": 2}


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

    async def fake_get(path, params=None, weight=1):
        assert path == "/fapi/v1/fundingRate"
        assert params == {"symbol": "BTCUSDT", "limit": 3}
        return [{"fundingTime": 1234, "fundingRate": "0.0001"}]

    monkeypatch.setattr(client, "_get", fake_get)
    history = asyncio.run(client.funding_rate_history("BTCUSDT"))

    assert history == [{"funding_time": 1234.0, "funding_rate": 0.0001}]
