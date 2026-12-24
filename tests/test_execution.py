import asyncio
from decimal import ROUND_DOWN, ROUND_HALF_UP
from pathlib import Path
from types import SimpleNamespace

import pytest

from config.settings import validate_startup_config
from engine.execution import (
    ExecutionEngine,
    SafetyGuard,
    SymbolRules,
    TradeIntent,
    UserDataStream,
    floor_quantity,
    format_step_value,
    round_price,
    validate_intent,
)
from output.alerts import AlertManager


class FakeClient:
    def __init__(self):
        self.calls: list[dict] = []
        self.canceled: list[dict] = []
        self.cancel_all: list[str] = []
        self._order_id = 100
        self.positions: list[dict] = []
        self.orders: list[dict] = []

    async def exchange_info(self):
        return {
            "symbols": [{
                "symbol": "BTCUSDT",
                "pricePrecision": 1,
                "quantityPrecision": 3,
                "filters": [
                    {"filterType": "PRICE_FILTER", "tickSize": "0.1"},
                    {"filterType": "LOT_SIZE", "stepSize": "0.001", "minQty": "0.001", "maxQty": "1000"},
                    {"filterType": "MIN_NOTIONAL", "notional": "5"},
                ],
            }]
        }

    async def account(self):
        return {
            "canTrade": True,
            "assets": [{"asset": "USDT", "walletBalance": "1000", "availableBalance": "1000"}],
        }

    async def place_order(self, **params):
        self.calls.append(params)
        self._order_id += 1
        return {
            "orderId": str(self._order_id),
            "clientOrderId": params.get("newClientOrderId"),
            "status": "NEW",
            "executedQty": "0",
            "avgPrice": "0",
            "price": params.get("price", "0"),
        }

    async def cancel_order(self, symbol, *, order_id=None, client_order_id=None):
        self.canceled.append({
            "symbol": symbol, "order_id": order_id, "client_order_id": client_order_id
        })
        return {}

    async def cancel_all_open_orders(self, symbol):
        self.cancel_all.append(symbol)
        return {"code": 200}

    async def position_risk(self, symbol=None):
        return list(self.positions)

    async def open_orders(self, symbol=None):
        return list(self.orders)

    async def listen_key_create(self):
        return {"listenKey": "fake-listen-key"}

    async def listen_key_keepalive(self):
        return {}

    async def listen_key_delete(self):
        return {}

    async def close(self):
        return None


class FakeAlerts:
    def __init__(self):
        self.events: list[tuple] = []

    async def _record(self, name, *args):
        self.events.append((name, args))
        return True

    async def notify_trade_fill(self, fill):
        return await self._record("trade_fill", fill)

    async def notify_order_rejection(self, order, reason):
        return await self._record("order_rejection", order, reason)

    async def notify_websocket_disconnect(self, stream, reason, attempt=0):
        return await self._record("ws_disconnect", stream, reason, attempt)

    async def notify_rate_limit(self, status, endpoint="", retry_after=None):
        return await self._record("rate_limit", status, endpoint, retry_after)

    async def notify_risk_lock(self, reason, locked_until=None):
        return await self._record("risk_lock", reason, locked_until)

    async def notify_reconciliation(self, report):
        return await self._record("reconciliation", report)

    async def notify_telegram_text(self, text):
        return await self._record("telegram", text)


def make_config(tmp_path, **overrides):
    values = {
        "EXECUTION_ENABLED": True,
        "EXECUTION_DRY_RUN": False,
        "EXECUTION_TESTNET": True,
        "BINANCE_TESTNET": True,
        "BINANCE_API_KEY": "key",
        "BINANCE_API_SECRET": "secret",
        "EXECUTION_LIVE_CONFIRM": "",
        "EXECUTION_API_KEY_HYGIENE_CONFIRMED": True,
        "EXECUTION_AUTO_ENTRY": False,
        "EXECUTION_ENTRY_ORDER_TYPE": "LIMIT",
        "EXECUTION_MAKER_TIMEOUT_SECONDS": 30,
        "EXECUTION_RECONCILE_SECONDS": 45,
        "EXECUTION_MAX_OPEN_POSITIONS": 2,
        "EXECUTION_MAX_MARGIN_PER_TRADE_PCT": 10.0,
        "EXECUTION_MAX_DAILY_LOSS_PCT": 2.5,
        "EXECUTION_DEFAULT_LEVERAGE": 5.0,
        "EXECUTION_STATE_PATH": str(tmp_path / "execution_state.json"),
        "EXECUTION_EVENT_PERSISTENCE": True,
        "ACCOUNT_BALANCE_USDT": 1000.0,
        "AVAILABLE_MARGIN_USDT": 1000.0,
        "MAX_LEVERAGE": 10.0,
        "RISK_PER_TRADE_PCT": 1.0,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def make_intent(intent_id="intent-1", **overrides):
    values = {
        "symbol": "BTCUSDT",
        "direction": "LONG",
        "entry_price": 100.0,
        "stop_loss": 95.0,
        "target_1": 110.0,
        "target_2": 120.0,
        "quantity": 1.0,
        "leverage": 5.0,
        "intent_id": intent_id,
        "entry_mode": "LIMIT",
        "margin_required": 20.0,
    }
    values.update(overrides)
    return TradeIntent(**values)


def make_engine(tmp_path, client=None, alerts=None, **config_overrides):
    config = make_config(tmp_path, **config_overrides)
    recorded: list[tuple] = []

    def recorder(event_type, payload):
        recorded.append((event_type, payload))

    engine = ExecutionEngine(
        config=config,
        client=client or FakeClient(),
        alerts=alerts or FakeAlerts(),
        event_recorder=recorder,
    )
    return engine, recorded


def test_precision_helpers_round_to_exchange_steps():
    assert format_step_value(0.123456, 0.001, ROUND_DOWN) == "0.123"
    assert floor_quantity(1.23456, 0.01) == 1.23
    assert round_price(100.04, 0.1) == 100.0
    assert round_price(100.05, 0.1) == 100.1
    assert format_step_value(12.5, 0.1, ROUND_HALF_UP) == "12.5"
    rules = SymbolRules.from_exchange_info(
        {
            "symbols": [{
                "symbol": "BTCUSDT",
                "filters": [
                    {"filterType": "PRICE_FILTER", "tickSize": "0.10"},
                    {"filterType": "LOT_SIZE", "stepSize": "0.001", "minQty": "0.001"},
                    {"filterType": "MIN_NOTIONAL", "notional": "5"},
                ],
            }]
        },
        "btcusdt",
    )
    assert rules.symbol == "BTCUSDT"
    assert rules.tick_size == 0.1
    assert rules.step_size == 0.001
    assert rules.min_notional == 5.0


def test_validate_intent_rejects_inverted_levels():
    validate_intent(make_intent())
    with pytest.raises(Exception):
        validate_intent(make_intent(stop_loss=105.0))
    with pytest.raises(Exception):
        validate_intent(make_intent(target_1=90.0))
    with pytest.raises(Exception):
        validate_intent(make_intent(leverage=99.0))


def test_safety_guard_enforces_hard_caps_and_persists_lock(tmp_path):
    state_path = tmp_path / "guard.json"
    guard = SafetyGuard(
        state_path=str(state_path),
        max_daily_loss_pct=99.0,
        max_open_positions=99,
        max_margin_per_trade_pct=99.0,
        clock=lambda: 1_700_000_000.0,
    )
    assert guard.max_daily_loss_pct == 3.0
    assert guard.max_open_positions == 3
    assert guard.max_margin_per_trade_pct == 20.0
    ok, _ = guard.check_entry(open_positions=3, balance=1000.0, required_margin=10.0)
    assert ok is False
    locked, _ = guard.update_equity(1000.0)
    assert locked is False
    locked, reason = guard.update_equity(970.0)
    assert locked is True
    assert "Daily loss limit" in reason
    assert guard.is_locked()

    # Reload from disk: the 24h lock survives a process restart.
    reloaded = SafetyGuard(state_path=str(state_path), clock=lambda: 1_700_000_010.0)
    assert reloaded.is_locked()
    assert reloaded.lock_reason == reason
    assert not reloaded.is_locked(now=1_700_000_000.0 + 25 * 3600)


def test_maker_entry_bracket_orders_and_idempotency(tmp_path):
    async def scenario():
        client = FakeClient()
        alerts = FakeAlerts()
        engine, recorded = make_engine(tmp_path, client=client, alerts=alerts)

        first = await engine.submit_intent(make_intent())
        assert first["status"] == "NEW"
        entry_calls = [c for c in client.calls if c["type"] == "LIMIT"]
        assert len(entry_calls) == 1
        entry_call = entry_calls[0]
        assert entry_call["timeInForce"] == "GTX"
        assert entry_call["side"] == "BUY"
        assert entry_call["quantity"] == "1.000"
        assert entry_call["price"] == "100.0"
        entry_cid = entry_call["newClientOrderId"]
        assert entry_cid.startswith("ca-e-")

        # Retrying the same intent must not place a duplicate entry.
        duplicate = await engine.submit_intent(make_intent())
        assert duplicate["status"] == "DUPLICATE_IGNORED"
        assert len([c for c in client.calls if c.get("newClientOrderId") == entry_cid]) == 1

        # Fill arrives on the user data stream.
        await engine.handle_order_update({
            "c": entry_cid,
            "i": first["order_id"],
            "s": "BTCUSDT",
            "S": "BUY",
            "o": "LIMIT",
            "X": "FILLED",
            "x": "TRADE",
            "l": "1.0",
            "z": "1.0",
            "ap": "100.0",
            "rp": "0",
        })
        assert "BTCUSDT" in engine.positions
        assert engine.positions["BTCUSDT"].quantity == pytest.approx(1.0)

        protective = [c for c in client.calls if c["type"] in {"STOP_MARKET", "TAKE_PROFIT_MARKET"}]
        sl_calls = [c for c in protective if c["type"] == "STOP_MARKET"]
        tp_calls = [c for c in protective if c["type"] == "TAKE_PROFIT_MARKET"]
        assert len(sl_calls) == 1
        assert sl_calls[0]["side"] == "SELL"
        assert sl_calls[0]["closePosition"] is True
        assert "quantity" not in sl_calls[0]
        assert "reduceOnly" not in sl_calls[0]
        assert sl_calls[0]["stopPrice"] == "95.0"
        assert sl_calls[0]["workingType"] == "MARK_PRICE"
        assert len(tp_calls) == 2
        assert {c["stopPrice"] for c in tp_calls} == {"110.0", "120.0"}
        for tp in tp_calls:
            assert tp["reduceOnly"] is True
            assert "closePosition" not in tp
            assert tp["quantity"] == "0.500"
            assert tp["side"] == "SELL"
        # Unique client order ids across all legs.
        cids = [c["newClientOrderId"] for c in client.calls]
        assert len(cids) == len(set(cids))
        assert any(name == "trade_fill" for name, *_ in alerts.events)
        assert any(event == "position_opened" for event, _ in recorded)

    asyncio.run(scenario())


def test_protective_stop_rejection_emergency_closes(tmp_path):
    class RejectStopClient(FakeClient):
        async def place_order(self, **params):
            if params.get("type") == "STOP_MARKET":
                self.calls.append(params)
                from engine.execution import BinanceAPIError

                raise BinanceAPIError(400, -2021, "Order would immediately trigger")
            return await super().place_order(**params)

    async def scenario():
        client = RejectStopClient()
        alerts = FakeAlerts()
        engine, _ = make_engine(tmp_path, client=client, alerts=alerts)
        result = await engine.submit_intent(make_intent())
        entry_cid = [c for c in client.calls if c["type"] == "LIMIT"][0]["newClientOrderId"]
        await engine.handle_order_update({
            "c": entry_cid, "i": result["order_id"], "s": "BTCUSDT", "S": "BUY",
            "o": "LIMIT", "X": "FILLED", "x": "TRADE", "l": "1.0", "z": "1.0",
            "ap": "100.0", "rp": "0",
        })
        emergency = [c for c in client.calls if c.get("role") is None and c["type"] == "MARKET"]
        assert emergency, "a rejected protective stop must trigger an emergency close"
        assert emergency[0]["reduceOnly"] is True
        assert emergency[0]["side"] == "SELL"
        assert any(name == "order_rejection" for name, *_ in alerts.events)

    asyncio.run(scenario())


def test_kill_switch_flattens_cancels_and_locks_for_24h(tmp_path):
    async def scenario():
        client = FakeClient()
        client.positions = [{
            "symbol": "BTCUSDT", "positionAmt": "0.5", "entryPrice": "100",
            "leverage": "5", "positionInitialMargin": "10",
        }]
        client.orders = [{
            "symbol": "BTCUSDT", "orderId": "9", "clientOrderId": "manual-stop",
            "type": "STOP_MARKET", "closePosition": True, "side": "SELL",
            "status": "NEW", "origQty": "0", "executedQty": "0", "price": "0",
            "stopPrice": "95", "reduceOnly": False,
        }]
        alerts = FakeAlerts()
        engine, recorded = make_engine(tmp_path, client=client, alerts=alerts)

        result = await engine.trigger_kill_switch("test kill")
        assert result["status"] == "LOCKED"
        assert engine.guard.is_locked()
        assert engine.guard.kill_switch is True
        assert "BTCUSDT" in client.cancel_all
        flatten = [c for c in client.calls if c["type"] == "MARKET"]
        assert len(flatten) == 1
        assert flatten[0]["side"] == "SELL"
        assert flatten[0]["quantity"] == "0.500"
        assert flatten[0]["reduceOnly"] is True
        assert any(name == "risk_lock" for name, *_ in alerts.events)
        assert any(event == "flatten_all" for event, _ in recorded)

        # Any subsequent intent is blocked while the lock is active.
        blocked = await engine.submit_intent(make_intent(intent_id="intent-2"))
        assert blocked["status"] == "BLOCKED"
        assert "24" not in blocked["reason"] or "Safety lock" in blocked["reason"]
        assert len([c for c in client.calls if c["type"] == "LIMIT"]) == 0

        # Persisted lock survives restart.
        state = SimpleNamespace(**vars(engine.config))
        restarted_client = FakeClient()
        restarted = ExecutionEngine(
            config=state, client=restarted_client, alerts=FakeAlerts(),
        )
        assert restarted.guard.is_locked()
        assert restarted.guard.kill_switch is True
        blocked_restart = await restarted.submit_intent(make_intent(intent_id="intent-3"))
        assert blocked_restart["status"] == "BLOCKED"

    asyncio.run(scenario())


def test_daily_loss_from_realized_pnl_triggers_lock_and_flatten(tmp_path):
    async def scenario():
        client = FakeClient()
        client.positions = [{
            "symbol": "BTCUSDT", "positionAmt": "0.5", "entryPrice": "100",
            "leverage": "5", "positionInitialMargin": "10",
        }]
        alerts = FakeAlerts()
        engine, _ = make_engine(tmp_path, client=client, alerts=alerts)
        engine.guard.reset_day(1000.0)
        engine.guard.record_realized_pnl(-30.0)
        await engine._maybe_check_daily_loss_locked()
        assert engine.guard.is_locked()
        assert any(c["type"] == "MARKET" and c.get("reduceOnly") for c in client.calls)
        assert any(name == "risk_lock" for name, *_ in alerts.events)

    asyncio.run(scenario())


def test_reconciliation_syncs_external_positions_and_alerts(tmp_path):
    async def scenario():
        client = FakeClient()
        client.positions = [{
            "symbol": "ETHUSDT", "positionAmt": "-2.0", "entryPrice": "200",
            "leverage": "3", "positionInitialMargin": "130",
        }]
        client.orders = []
        alerts = FakeAlerts()
        engine, recorded = make_engine(tmp_path, client=client, alerts=alerts)
        report = await engine.reconcile_once()
        assert report.positions_added == ["ETHUSDT"]
        assert report.exchange_positions == 1
        assert "ETHUSDT" in engine.positions
        assert engine.positions["ETHUSDT"].side == "SHORT"
        assert engine.positions["ETHUSDT"].quantity == pytest.approx(2.0)
        assert any("UNPROTECTED POSITION" in warning for warning in report.warnings)
        assert any(name == "reconciliation" for name, *_ in alerts.events)
        assert any(event == "reconciliation" for event, _ in recorded)

        # Manual close on exchange removes the local position on next sync.
        client.positions = []
        report2 = await engine.reconcile_once()
        assert report2.positions_removed == ["ETHUSDT"]
        assert "ETHUSDT" not in engine.positions

    asyncio.run(scenario())


def test_rate_limit_and_websocket_disconnect_alert_callbacks(tmp_path):
    async def scenario():
        alerts = FakeAlerts()
        engine, _ = make_engine(tmp_path, alerts=alerts)
        await engine._on_rate_limit(429, "/fapi/v1/order", 2.0)
        await engine._on_ws_disconnect("user_data", "connection closed", 3)
        names = [name for name, *_ in alerts.events]
        assert "rate_limit" in names
        assert "ws_disconnect" in names
        rate_event = next(args for name, args in alerts.events if name == "rate_limit")
        assert rate_event == (429, "/fapi/v1/order", 2.0)
        ws_event = next(args for name, args in alerts.events if name == "ws_disconnect")
        assert ws_event == ("user_data", "connection closed", 3)

    asyncio.run(scenario())


def test_user_data_stream_dispatches_order_and_account_events():
    async def scenario():
        orders = []
        accounts = []

        async def on_order(order):
            orders.append(order)

        async def on_account(account):
            accounts.append(account)

        stream = UserDataStream(
            FakeClient(),
            on_order_update=on_order,
            on_account_update=on_account,
            ws_base_url="wss://example.invalid",
        )
        await stream.handle_message({"e": "ORDER_TRADE_UPDATE", "o": {"s": "BTCUSDT"}})
        await stream.handle_message({"e": "ACCOUNT_UPDATE", "a": {"B": []}})
        await stream.handle_raw('{"e": "ORDER_TRADE_UPDATE", "o": {"s": "ETHUSDT"}}')
        assert [item["s"] for item in orders] == ["BTCUSDT", "ETHUSDT"]
        assert accounts == [{"B": []}]

    asyncio.run(scenario())


def test_execution_disabled_and_dry_run_never_send_orders(tmp_path):
    async def scenario():
        client = FakeClient()
        engine, _ = make_engine(
            tmp_path, client=client,
            EXECUTION_ENABLED=False, EXECUTION_DRY_RUN=True,
        )
        disabled = await engine.submit_intent(make_intent())
        assert disabled["status"] == "DISABLED"
        assert client.calls == []

        dry_client = FakeClient()
        dry, recorded = make_engine(
            tmp_path / "dry", client=dry_client,
            EXECUTION_ENABLED=True, EXECUTION_DRY_RUN=True,
        )
        result = await dry.submit_intent(make_intent())
        assert result["status"] == "DRY_RUN"
        assert dry_client.calls == []
        assert any(event == "dry_run_order" for event, _ in recorded)
        assert not dry.positions

    asyncio.run(scenario())


def test_alert_manager_numeric_text_notifications_are_plain_text():
    async def scenario():
        manager = AlertManager()
        calls = []

        async def fake_send(text, parse_mode="Markdown"):
            calls.append((text, parse_mode))
            return True

        manager.send_telegram = fake_send
        await manager.notify_trade_fill({
            "symbol": "BTCUSDT", "side": "SELL", "role": "t1",
            "status": "FILLED", "filled_qty": 0.5, "avg_price": 110.0,
            "realized_pnl": 4.2, "client_order_id": "ca-t1-1",
        })
        await manager.notify_order_rejection({"symbol": "BTCUSDT"}, "precision error")
        await manager.notify_websocket_disconnect("user_data", "closed", 2)
        await manager.notify_rate_limit(418, "/fapi/v1/order", 60)
        await manager.notify_risk_lock("Daily loss limit", "2026-12-25T00:00:00Z")
        await manager.notify_reconciliation({"positions_added": 1, "warnings": ["w"]})
        assert len(calls) == 6
        assert all(parse_mode is None for _, parse_mode in calls)
        assert "TRADE FILL" in calls[0][0]
        assert "ORDER REJECTED" in calls[1][0]
        assert "WEBSOCKET DISCONNECTED" in calls[2][0]
        assert "RATE LIMIT" in calls[3][0]
        assert "SAFETY LOCK" in calls[4][0]
        assert "RECONCILIATION" in calls[5][0]

    asyncio.run(scenario())


def test_startup_validation_requires_live_confirmations_and_hygiene():
    live = SimpleNamespace(
        BINANCE_API_KEY="key",
        BINANCE_API_SECRET="secret",
        BINANCE_FUTURES_REST="https://fapi.binance.com",
        EXECUTION_ENABLED=True,
        EXECUTION_DRY_RUN=False,
        EXECUTION_TESTNET=False,
        BINANCE_TESTNET=False,
        EXECUTION_LIVE_CONFIRM="",
        EXECUTION_API_KEY_HYGIENE_CONFIRMED=False,
    )
    errors = validate_startup_config(live)
    assert any("EXECUTION_LIVE_CONFIRM" in err for err in errors)
    assert any("EXECUTION_API_KEY_HYGIENE_CONFIRMED" in err for err in errors)

    live.EXECUTION_LIVE_CONFIRM = "I_UNDERSTAND_LIVE_RISK"
    live.EXECUTION_API_KEY_HYGIENE_CONFIRMED = True
    assert validate_startup_config(live) == []

    mismatched_testnet = SimpleNamespace(**{
        **vars(live),
        "EXECUTION_TESTNET": True,
        "BINANCE_TESTNET": False,
    })
    errors = validate_startup_config(mismatched_testnet)
    assert any("must agree" in err for err in errors)
