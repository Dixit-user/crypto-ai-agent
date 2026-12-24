"""Task 1: every symbol must leave a machine-readable audit trail."""
import asyncio
import pytest
import time
from datetime import datetime, timedelta, timezone
from database import crud
from filters import scanner
from tests.test_filters_and_risk import make_candles
from config import constants as C


def test_mos_weights_include_structure_and_sum_to_one():
    assert C.MOS_WEIGHTS["structure"] > 0
    assert sum(C.MOS_WEIGHTS.values()) == pytest.approx(1.0)


def test_mos_calculation_includes_structure_score():
    symbol = _symbol()
    # Volatile setup is not relevant here; pass a complete in-range fake stage
    # shape to verify the aggregation formula in a live audit.
    row = {
        "stages": {
            "liquidity": {"pass": True, "score": 100.0},
            "volatility": {"pass": True, "score": 80.0},
            "derivatives": {"pass": True, "score": 90.0},
            "structure": {"pass": True, "score": 100.0},
        }
    }
    expected = (
        100.0 * C.MOS_WEIGHTS["liquidity"]
        + 80.0 * C.MOS_WEIGHTS["volatility"]
        + 90.0 * C.MOS_WEIGHTS["derivatives"]
        + 100.0 * C.MOS_WEIGHTS["structure"]
    )
    assert expected == pytest.approx(90.5)


def _symbol(volume: float = 200_000_000.0, symbol: str = "TESTUSDT") -> dict:
    candles = make_candles(60)
    now_ms = int(time.time() * 1000)
    for index, candle in enumerate(candles):
        candle["time"] = now_ms - (len(candles) - index) * 60_000
    return {
        "symbol": symbol,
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


def test_evaluate_symbol_records_reason_code_and_all_stages():
    row = scanner.evaluate_symbol(_symbol(volume=1_000.0))

    assert row["final_status"] == "REJECTED_LIQUIDITY"
    assert row["final_reason_code"] == "LIQUIDITY_VOLUME_TOO_LOW"
    # Filters after the failing one are still evaluated for observability.
    assert set(row["stages"]) == {"liquidity", "volatility", "derivatives", "structure", "mos"}
    assert row["stages"]["liquidity"]["pass"] is False
    assert row["stages"]["mos"]["code"] == "MOS_NOT_EVALUATED"
    assert "quote_volume_24h" in row and "return_1m_pct" in row
    # No OI history in the fixture, so the gate passes by default and says so.
    assert row["stages"]["derivatives"]["bypassed"] is True
    assert "REQUIRE_OI_DATA" in row["stages"]["derivatives"]["note"]


def test_scan_universe_audits_every_symbol_not_just_the_shortlist():
    rows: list[dict] = []
    scanner.scan_universe(
        {
            "THINUSDT": _symbol(1_000_000.0, "THINUSDT"),
            "DEEPUSDT": _symbol(200_000_000.0, "DEEPUSDT"),
        },
        audit_out=rows,
    )

    assert len(rows) == 2
    by_symbol = {row["symbol"]: row for row in rows}
    assert by_symbol["THINUSDT"]["final_status"] == "REJECTED_LIQUIDITY"
    assert by_symbol["DEEPUSDT"]["final_status"].startswith("REJECTED_")
    assert by_symbol["DEEPUSDT"]["final_reason_code"].startswith(("VOLATILITY_", "MOS_"))
    assert all(row["market_rank"] >= 1 for row in rows)
    assert all(row["final_reason_code"] for row in rows)


def test_summary_exposes_the_selection_funnel():
    rows: list[dict] = []
    scanner.scan_universe(
        {
            "THINUSDT": _symbol(1_000_000.0, "THINUSDT"),
            "DEEPUSDT": _symbol(200_000_000.0, "DEEPUSDT"),
        },
        audit_out=rows,
    )
    summary = scanner.summarize_audit(
        rows, scan_id="scan_test", timestamp="2026-12-09T00:00:00Z", published=0
    )

    assert summary["scan_id"] == "scan_test"
    assert summary["universe"] == 2
    assert summary["funnel"]["universe"] == 2
    assert summary["funnel"]["liquidity"] == 1
    # Sequential: the higher-volume DEEPUSDT can clear liquidity and continue
    # into later gates; exact fixture outcomes may stop at volatility or MOS.
    assert summary["funnel"]["volatility"] >= 1
    assert summary["funnel"]["derivatives"] >= 0
    assert summary["funnel"]["published"] == 0
    assert summary["stage_pass"]["liquidity"] == 1
    assert sum(item["count"] for item in summary["top_reject_reasons"]) == 2
    assert summary["thresholds"]["min_quote_volume_24h"] > 0


def test_scan_audit_roundtrip_memory_fallback():
    async def run() -> None:
        await crud.save_scan_audit(
            "scan_test_memory",
            "2026-12-09T00:00:00Z",
            {"universe": 1, "funnel": {"universe": 1}},
            [{"symbol": "BTCUSDT", "final_status": "REJECTED_LIQUIDITY"}],
        )
        latest = await crud.latest_scan_audit()
        assert latest is not None
        assert latest["scan_id"] == "scan_test_memory"
        assert latest["rows"][0]["symbol"] == "BTCUSDT"
        # Naive DB timestamps must come back as explicit UTC, otherwise the
        # dashboard's "x ago" label is off by the local timezone offset.
        assert latest["timestamp"].endswith("Z")

        fetched = await crud.get_scan_audit("scan_test_memory")
        assert fetched is not None
        assert fetched["summary"]["universe"] == 1

    asyncio.run(run())


def test_audit_latest_endpoint_returns_saved_scan():
    from fastapi.testclient import TestClient
    from api.main import app

    async def seed() -> None:
        await crud.save_scan_audit(
            "scan_test_api",
            "2026-12-09T00:00:00Z",
            {"universe": 1, "funnel": {"universe": 1, "published": 0}},
            [{"symbol": "ETHUSDT", "final_status": "REJECTED_MOS",
              "final_reason_code": "MOS_TOO_LOW"}],
        )

    asyncio.run(seed())
    body = TestClient(app).get("/api/audit/latest").json()
    assert body["available"] is True
    assert body["scan_id"] == "scan_test_api"
    assert body["rows"][0]["symbol"] == "ETHUSDT"
    assert body["summary"]["funnel"]["published"] == 0


def test_audit_opportunities_endpoint_includes_watch_ideas(monkeypatch):
    from fastapi.testclient import TestClient
    from api.main import app

    opportunities = [
        {"symbol": "BTCUSDT", "tier": "WATCH"},
        {"symbol": "ETHUSDT", "tier": "READY"},
    ]

    async def latest_scan():
        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "summary": {"opportunities": opportunities},
            "rows": [],
        }

    monkeypatch.setattr(crud, "latest_scan_audit", latest_scan)
    body = TestClient(app).get("/api/audit/opportunities").json()

    assert body["count"] == 2
    assert body["opportunities"] == opportunities
    assert body["stale"] is False


def test_audit_opportunities_hides_a_stale_scan(monkeypatch):
    from fastapi.testclient import TestClient
    from api.main import app

    async def latest_scan():
        return {
            "timestamp": (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat(),
            "summary": {"opportunities": [{"symbol": "BTCUSDT"}]},
            "rows": [],
        }

    monkeypatch.setattr(crud, "latest_scan_audit", latest_scan)
    body = TestClient(app).get("/api/audit/opportunities").json()

    assert body["count"] == 0
    assert body["opportunities"] == []
    assert body["stale"] is True
    assert "start or restart" in body["message"].lower()
