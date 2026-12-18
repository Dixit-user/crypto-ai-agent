"""Scanner report: the dashboard must be able to say *why* nothing passed."""
import json

from filters import scanner
from tests.test_filters_and_risk import make_candles


def _symbol(volume: float) -> dict:
    candles = make_candles(60)
    return {
        "current_price": candles[-1]["close"],
        "quote_volume_24h": volume,
        "best_bid": 100.0,
        "best_ask": 100.01,
        "bids": [{"price": 100.0, "qty": 1000}] * 5,
        "asks": [{"price": 100.01, "qty": 1000}] * 5,
        "candles_1m": candles,
        "candles_3m": candles[::3],
        "last_3_candles": candles[-3:],
    }


def test_report_separates_rejected_from_watching(tmp_path, monkeypatch):
    monkeypatch.setattr(scanner, "REPORT_PATH", tmp_path / "scan_report.json")
    monkeypatch.setattr(scanner, "_last_report", {})

    snapshots = {
        "THINUSDT": _symbol(1_000_000.0),   # fails liquidity (volume)
        "MIDUSDT": _symbol(150_000_000.0),  # liquid, but fails a later filter
    }
    assert scanner.scan_universe(snapshots) == []

    report = scanner.get_last_report()
    assert report["scanned"] == 2
    assert report["liquid"] == 1
    assert report["passed"] == 0
    by_symbol = {row["symbol"]: row for row in report["rows"]}
    assert by_symbol["THINUSDT"]["status"] == "REJECTED"
    assert "Volume too low" in by_symbol["THINUSDT"]["reason"]
    assert by_symbol["MIDUSDT"]["status"] == "WATCHING"
    assert by_symbol["MIDUSDT"]["stage"] != "liquidity"
    # WATCHING sorts ahead of REJECTED so near-misses are visible first
    assert [row["symbol"] for row in report["rows"]] == ["MIDUSDT", "THINUSDT"]


def test_report_file_is_valid_json_for_the_api_process(tmp_path, monkeypatch):
    path = tmp_path / "scan_report.json"
    monkeypatch.setattr(scanner, "REPORT_PATH", path)
    monkeypatch.setattr(scanner, "_last_report", {})
    scanner.scan_universe({"THINUSDT": _symbol(1.0)})
    assert json.loads(path.read_text())["scanned"] == 1
    # A separate API process has no in-memory copy and reads the file instead.
    monkeypatch.setattr(scanner, "_last_report", {})
    assert scanner.get_last_report()["scanned"] == 1


def test_scanner_endpoint_not_shadowed_by_symbol_route(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from api.main import app

    monkeypatch.setattr(scanner, "REPORT_PATH", tmp_path / "missing.json")
    monkeypatch.setattr(scanner, "_last_report", {})
    body = TestClient(app).get("/api/market/scanner").json()
    assert body["available"] is False and body["rows"] == []
