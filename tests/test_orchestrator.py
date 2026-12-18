import asyncio

from main import TradingAgent
from scripts.smoke_pipeline import synthetic_snapshot


def test_scan_once_publishes_ranked_signal(monkeypatch):
    agent = TradingAgent(no_ws=True)
    agent.state.seed_symbol("ETHUSDT", synthetic_snapshot())

    async def fake_guard(symbol):
        return {
            "negative_news_detected": False,
            "macro_event_soon": False,
            "high_impact_news_soon": False,
            "headlines": [],
        }

    async def no_alert(signal):
        return None

    monkeypatch.setattr(agent.news, "guard", fake_guard)
    monkeypatch.setattr(agent.alerts, "notify_signal", no_alert)

    async def run():
        return await agent.scan_once()

    signals = asyncio.run(run())
    assert signals, "orchestrator should publish the synthetic momentum setup"
    assert signals[0]["symbol"] == "ETHUSDT"
    assert signals[0]["direction"] == "LONG"
    assert signals[0]["tqs_score"] >= 75
    assert signals[0]["signal_id"]

    # Task 1: the same scan must leave an exportable audit trail on disk.
    from filters import scanner

    audit = scanner.read_audit_snapshot()
    assert audit is not None
    assert audit["summary"]["funnel"]["universe"] >= 1
    rows = {row["symbol"]: row for row in audit["rows"]}
    assert rows["ETHUSDT"]["published"] is True
    assert rows["ETHUSDT"]["final_reason_code"] == "PUBLISHED"
    assert rows["ETHUSDT"]["scan_id"] == audit["scan_id"]
    assert rows["ETHUSDT"]["timestamp"].endswith("Z")


def test_scan_once_deduplicates_identical_setups(monkeypatch):
    agent = TradingAgent(no_ws=True)
    agent.state.seed_symbol("ETHUSDT", synthetic_snapshot())

    async def fake_guard(symbol):
        return {"negative_news_detected": False, "macro_event_soon": False,
                "high_impact_news_soon": False, "headlines": []}

    async def no_alert(signal):
        return None

    monkeypatch.setattr(agent.news, "guard", fake_guard)
    monkeypatch.setattr(agent.alerts, "notify_signal", no_alert)

    async def run():
        first = await agent.scan_once()
        second = await agent.scan_once()
        return first, second

    first, second = asyncio.run(run())
    assert first
    assert second == []
