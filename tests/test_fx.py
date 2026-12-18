from __future__ import annotations

from fastapi.testclient import TestClient

from api.main import app


def test_fx_endpoint_uses_configured_fallback():
    client = TestClient(app)  # no lifespan: the FX route is independent of Redis/DB
    response = client.get("/api/market/fx")
    assert response.status_code == 200
    payload = response.json()
    assert payload["quote"] == "INR"
    assert payload["rate"] == 88.0
    assert payload["source"].startswith("config")
