from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone

from database import crud
from main import TradingAgent


def test_auto_journal_defaults_to_upper_source():
    entry = asyncio.run(crud.create_journal_entry({
        "user_entry_price": 100.0,
        "notes": "AUTO TESTUSDT LONG",
        "source": "auto",
    }))
    assert entry["source"] == "AUTO"
    assert entry["user_exit_price"] is None


def test_close_auto_journal_only_touches_matching_signal():
    signal_id = str(uuid.uuid4())
    auto = asyncio.run(crud.create_journal_entry({
        "signal_id": signal_id,
        "user_entry_price": 100.0,
        "source": "AUTO",
    }))
    manual = asyncio.run(crud.create_journal_entry({
        "signal_id": signal_id,
        "user_entry_price": 100.0,
        "source": "MANUAL",
    }))

    updated = asyncio.run(crud.close_journal_for_signal(signal_id, 105.0, 5.0))
    assert updated >= 1

    rows = {row["trade_id"]: row for row in asyncio.run(crud.list_journal(limit=500))}
    assert rows[auto["trade_id"]]["user_exit_price"] == 105.0
    assert rows[auto["trade_id"]]["actual_pnl_pct"] == 5.0
    assert rows[manual["trade_id"]]["user_exit_price"] is None


def test_published_signal_is_mirrored_into_journal():
    agent = TradingAgent(no_ws=True)
    signal_id = str(uuid.uuid4())
    asyncio.run(agent._auto_journal({
        "signal_id": signal_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "symbol": "AUTOUSDTTEST",
        "direction": "LONG",
        "strategy_type": "Micro-Momentum",
        "entry_zone": {"min": 100.0, "max": 100.2},
        "stop_loss": 95.0,
        "target_1": 105.0,
        "target_2": 110.0,
        "tqs_score": 90,
        "probability_pct": 80,
    }))

    entry = next(row for row in asyncio.run(crud.list_journal(limit=100))
                 if row["signal_id"] == signal_id)
    assert entry["source"] == "AUTO"
    assert entry["user_entry_price"] == 100.1
    assert "AUTO" in entry["notes"]

    # Paper records never count as the user's open manual trades.
    active = asyncio.run(agent._load_active_signals())
    assert signal_id not in active
