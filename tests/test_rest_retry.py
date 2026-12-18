import asyncio

import data.binance_rest as rest_module
from data.binance_rest import BinanceREST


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
