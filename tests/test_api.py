import pytest
from fastapi.testclient import TestClient

from api import state as api_state
from api.main import app
from main import app as orchestrator_app


def test_health_and_overview_without_runtime():
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        overview = client.get("/api/market/overview")
        assert overview.status_code == 200
        assert overview.json()["status"] == "STARTING"


def test_orchestrator_module_exposes_dashboard_api():
    with TestClient(orchestrator_app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/api/market/overview").status_code == 200
        with client.websocket_connect("/ws/signals"):
            pass


def test_binance_credential_status_never_returns_credentials(monkeypatch):
    from config.settings import settings

    monkeypatch.setattr(settings, "BINANCE_API_KEY", "local-test-key")
    monkeypatch.setattr(settings, "BINANCE_API_SECRET", "local-test-secret")

    response = TestClient(app).get("/api/integrations/binance/status")

    assert response.status_code == 200
    assert response.json() == {
        "api_key_configured": True,
        "api_secret_configured": True,
        "credentials_validated": False,
    }
    assert "local-test-key" not in response.text
    assert "local-test-secret" not in response.text


def test_binance_credential_status_marks_placeholders_unconfigured(monkeypatch):
    from config.settings import settings

    monkeypatch.setattr(settings, "BINANCE_API_KEY", "your_api_key")
    monkeypatch.setattr(settings, "BINANCE_API_SECRET", "your_secret_key")

    response = TestClient(app).get("/api/integrations/binance/status")

    assert response.status_code == 200
    assert response.json() == {
        "api_key_configured": False,
        "api_secret_configured": False,
        "credentials_validated": False,
    }


def test_backtest_api_rejects_market_type_override():
    response = TestClient(app).post(
        "/api/signals/backtest",
        json={"symbol": "BTCUSDT", "market_type": "cash"},
    )

    assert response.status_code == 422


class FakeCache:
    enabled = True

    async def get_snapshot(self, symbol):
        return {
            "symbol": symbol,
            "current_price": 60000.0,
            "price_change_1m_pct": 0.12,
            "candles_1m": [{"time": 1700000000000, "open": 1, "high": 2,
                            "low": 0.5, "close": 1.5, "volume": 10}],
        }

    async def get_universe(self):
        return ["BTCUSDT"]

    async def get_circuit_breaker(self):
        return {"paused": False, "reason": ""}

    async def get_active_signals(self):
        return ["signal-1"]

    async def get_last_scan(self):
        return "2026-12-02T16:00:00Z"


def test_market_endpoints_fall_back_to_redis_snapshots(monkeypatch):
    monkeypatch.setattr(api_state, "runtime", None)
    monkeypatch.setattr(api_state, "cache", FakeCache())

    client = TestClient(app)  # no lifespan: exercise the cross-process fallback
    overview = client.get("/api/market/overview")
    assert overview.status_code == 200
    assert overview.json()["status"] == "RUNNING"
    assert overview.json()["total_symbols"] == 1
    assert overview.json()["opportunities"] == 1
    assert overview.json()["btc_change_1m_pct"] == pytest.approx(0.12)

    candles = client.get("/api/market/BTCUSDT/candles")
    assert candles.status_code == 200
    assert candles.json()[0]["close"] == 1.5


def test_journal_roundtrip_memory_fallback():
    with TestClient(app) as client:
        created = client.post("/api/journal", json={
            "user_entry_price": 3000.5,
            "notes": "manual test entry",
        })
        assert created.status_code == 201
        trade_id = created.json()["trade_id"]

        listed = client.get("/api/journal")
        assert listed.status_code == 200
        assert any(entry["trade_id"] == trade_id for entry in listed.json()["entries"])
