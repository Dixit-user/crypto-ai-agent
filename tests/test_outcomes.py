from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from database import crud
from main import TradingAgent


def _signal_payload(started: datetime, direction: str = "LONG") -> dict:
    return {
        "timestamp": started.isoformat(),
        "symbol": "OUTCOMEUSDT",
        "direction": direction,
        "strategy_type": "Micro-Momentum",
        "entry_zone": {"min": 100.0, "max": 100.2},
        "entry": 100.0,
        "stop_loss": 95.0,
        "target_1": 105.0,
        "target_2": 110.0,
        "risk_reward": 2.0,
        "tqs_score": 90,
        "probability_pct": 80,
        "position_size_usdt": 1000.0,
        "leverage": 2.0,
        "reasoning": "test",
        "status": "ACTIVE",
    }


def _candle(started: datetime, minutes: int, high: float, low: float) -> dict:
    moment = int((started + timedelta(minutes=minutes)).timestamp() * 1000)
    return {"time": moment, "open": 100.0, "high": high, "low": low, "close": 100.0, "volume": 1.0}


def test_outcome_tracking_prefers_stop_when_bar_is_ambiguous():
    agent = TradingAgent(no_ws=True)
    started = datetime.now(timezone.utc) - timedelta(minutes=10)
    stored = asyncio.run(crud.create_signal(_signal_payload(started)))
    agent.state.seed_symbol("OUTCOMEUSDT", {
        "candles_1m": [
            _candle(started, 1, high=101.0, low=99.5),
            _candle(started, 2, high=111.0, low=94.0),  # touches both T2 and SL
        ]
    })

    asyncio.run(agent.track_outcomes())

    updated = asyncio.run(crud.get_signal(stored["signal_id"]))
    assert updated is not None
    assert updated["status"] == "CLOSED"
    assert updated["outcome"] == "SL_HIT"


def test_outcome_tracking_reaches_target_2_for_short():
    agent = TradingAgent(no_ws=True)
    started = datetime.now(timezone.utc) - timedelta(minutes=10)
    payload = _signal_payload(started, direction="SHORT")
    payload.update({"stop_loss": 105.0, "target_1": 95.0, "target_2": 90.0})
    stored = asyncio.run(crud.create_signal(payload))
    agent.state.seed_symbol("OUTCOMEUSDT", {
        "candles_1m": [
            _candle(started, 1, high=100.5, low=99.0),
            _candle(started, 2, high=100.0, low=89.5),
        ]
    })

    asyncio.run(agent.track_outcomes())

    updated = asyncio.run(crud.get_signal(stored["signal_id"]))
    assert updated is not None
    assert updated["status"] == "CLOSED"
    assert updated["outcome"] == "T2_HIT"
