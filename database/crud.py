"""Async CRUD helpers. Writes also mirror into memory so the dashboard still
works when PostgreSQL/Redis are not running (e.g. local development)."""
from __future__ import annotations

import json
import uuid
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from config.settings import settings
from database.models import (
    Base, Candle1m, DerivativesMetric, ExecutionEvent, ScanAudit, Signal, SymbolMetadata,
    SystemLog, TradeJournal,
)
from utils.helpers import to_datetime
from utils.logger import logger

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=settings.DB_ECHO,
    pool_pre_ping=True,
    pool_timeout=3,
    connect_args={"timeout": 3, "command_timeout": 3},
)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

# Fail-silent fallback: a stopped/unreachable PostgreSQL surfaces either as a
# SQLAlchemy error (missing schema) or a raw OSError (connection refused).
_DB_ERRORS = (SQLAlchemyError, OSError)

_MEMORY_SIGNALS: list[dict[str, Any]] = []
_MEMORY_JOURNAL: list[dict[str, Any]] = []
_MEMORY_SCAN_AUDITS: list[dict[str, Any]] = []
_MEMORY_EXECUTION_EVENTS: list[dict[str, Any]] = []


def _utc_iso(moment: datetime) -> str:
    """Serialise a naive DB timestamp as explicit UTC so browsers parse it right."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _serialize(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return _utc_iso(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


def model_to_dict(model: Any) -> dict[str, Any]:
    return {column.name: _serialize(getattr(model, column.name)) for column in model.__table__.columns}


def _as_datetime(value: Any) -> datetime:
    moment = to_datetime(value)
    return moment.replace(tzinfo=None)


async def init_db() -> None:
    """Create tables and (when available) TimescaleDB hypertables."""
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        # Lightweight forward-migrations for databases created before these columns existed.
        await connection.execute(text(
            "ALTER TABLE signals_and_predictions ADD COLUMN IF NOT EXISTS outcome VARCHAR(20)"
        ))
        await connection.execute(text(
            "ALTER TABLE trade_journal ADD COLUMN IF NOT EXISTS source VARCHAR(10) DEFAULT 'MANUAL'"
        ))
    # Forward-migration: Binance base assets can exceed VARCHAR(10) (e.g. BROCCOLI714).
    for column in ("base_asset", "quote_asset"):
        try:
            async with engine.begin() as connection:
                await connection.execute(text(
                    f"ALTER TABLE symbols_metadata ALTER COLUMN {column} TYPE VARCHAR(30)"
                ))
        except _DB_ERRORS as exc:
            logger.debug(f"Could not widen symbols_metadata.{column}: {exc}")
    try:
        async with engine.begin() as connection:
            for table, column in (("candles_1m", "time"), ("derivatives_metrics", "time")):
                await connection.execute(text(
                    f"SELECT create_hypertable('{table}', '{column}', if_not_exists => TRUE)"
                ))
        logger.info("TimescaleDB hypertables ready")
    except _DB_ERRORS as exc:
        logger.warning(f"TimescaleDB extension not active (plain PostgreSQL mode): {exc}")


async def upsert_symbols(metadata: Iterable[dict[str, Any]]) -> None:
    try:
        async with SessionLocal() as session:
            for item in metadata:
                existing = await session.get(SymbolMetadata, item["symbol"])
                if existing:
                    for key, value in item.items():
                        setattr(existing, key, value)
                else:
                    session.add(SymbolMetadata(**item))
            await session.commit()
    except _DB_ERRORS as exc:
        logger.warning(f"Could not persist symbol metadata: {exc}")


async def insert_candles(symbol: str, candles: Iterable[dict[str, Any]]) -> None:
    rows = [{
        "time": _as_datetime(candle.get("time", candle.get("open_time"))),
        "symbol": symbol,
        "open": candle["open"], "high": candle["high"], "low": candle["low"], "close": candle["close"],
        "volume": candle.get("volume", 0.0), "quote_volume": candle.get("quote_volume", 0.0),
        "trades_count": int(candle.get("trades_count", 0)),
    } for candle in candles]
    if not rows:
        return
    try:
        async with SessionLocal() as session:
            # Re-seeding overlaps recent candles; upsert instead of failing the batch.
            statement = pg_insert(Candle1m).values(rows)
            statement = statement.on_conflict_do_update(
                index_elements=["time", "symbol"],
                set_={key: getattr(statement.excluded, key)
                      for key in ("open", "high", "low", "close", "volume", "quote_volume", "trades_count")},
            )
            await session.execute(statement)
            await session.commit()
    except _DB_ERRORS as exc:
        logger.warning(f"Could not persist candles for {symbol}: {exc}")


async def list_symbols() -> list[str]:
    """Active symbols from the database (dashboard fallback when Redis is absent)."""
    try:
        async with SessionLocal() as session:
            result = await session.execute(
                select(SymbolMetadata.symbol).where(SymbolMetadata.is_active.is_(True))
                .order_by(SymbolMetadata.symbol)
            )
            return [row[0] for row in result]
    except _DB_ERRORS as exc:
        logger.debug(f"Could not read symbols from database: {exc}")
        return []


async def recent_candles(symbol: str, limit: int = 200) -> list[dict[str, Any]]:
    """Most recent 1m candles in ascending time order (dashboard fallback)."""
    try:
        async with SessionLocal() as session:
            result = await session.execute(
                select(Candle1m).where(Candle1m.symbol == symbol)
                .order_by(Candle1m.time.desc()).limit(limit)
            )
            rows = [model_to_dict(row) for row in result.scalars().all()]
    except _DB_ERRORS as exc:
        logger.debug(f"Could not read candles for {symbol}: {exc}")
        return []
    rows.reverse()
    for row in rows:
        row["time"] = int(_as_datetime(row["time"]).replace(tzinfo=timezone.utc).timestamp() * 1000)
    return rows


async def latest_candle_time() -> datetime | None:
    try:
        async with SessionLocal() as session:
            return await session.scalar(select(func.max(Candle1m.time)))
    except _DB_ERRORS:
        return None


async def insert_derivatives(symbol: str, metrics: dict[str, Any]) -> None:
    try:
        async with SessionLocal() as session:
            session.add(DerivativesMetric(
                time=_as_datetime(metrics.get("time", datetime.now(timezone.utc))), symbol=symbol,
                open_interest=metrics.get("oi", 0.0), funding_rate=metrics.get("funding_rate", 0.0),
                taker_buy_volume=metrics.get("taker_buy_volume_5m", 0.0),
                taker_sell_volume=metrics.get("taker_sell_volume_5m", 0.0),
                cvd=metrics.get("cvd", 0.0),
            ))
            await session.commit()
    except _DB_ERRORS as exc:
        logger.warning(f"Could not persist derivatives for {symbol}: {exc}")


def _signal_kwargs(payload: dict[str, Any]) -> dict[str, Any]:
    entry = payload.get("entry_zone", {})
    return {
        "timestamp": _as_datetime(payload.get("timestamp", datetime.now(timezone.utc))),
        "symbol": payload["symbol"],
        "direction": payload["direction"],
        "strategy_type": payload.get("strategy_type", "unknown"),
        "entry_zone_min": entry.get("min", payload.get("entry", 0.0)),
        "entry_zone_max": entry.get("max", payload.get("entry", 0.0)),
        "stop_loss": payload["stop_loss"],
        "target_1": payload["target_1"],
        "target_2": payload["target_2"],
        "risk_reward": payload.get("risk_reward", 0.0),
        "tqs_score": payload.get("tqs_score", 0),
        "probability_pct": payload.get("probability_pct", 0),
        "position_size_usdt": payload.get("position_size_usdt"),
        "leverage": payload.get("leverage"),
        "reasoning": payload.get("reasoning", ""),
        "status": payload.get("status", "ACTIVE"),
    }


async def create_signal(payload: dict[str, Any]) -> dict[str, Any]:
    signal_id = payload.get("signal_id") or str(uuid.uuid4())
    stored = {**payload, "signal_id": str(signal_id),
              "timestamp": str(payload.get("timestamp", datetime.now(timezone.utc).isoformat()))}
    try:
        async with SessionLocal() as session:
            signal = Signal(signal_id=uuid.UUID(str(signal_id)) if _is_uuid(signal_id) else uuid.uuid4(),
                            **_signal_kwargs(payload))
            session.add(signal)
            await session.commit()
            stored = model_to_dict(signal)
    except (*_DB_ERRORS, ValueError, TypeError) as exc:
        logger.warning(f"Could not persist signal (memory fallback): {exc}")
    _MEMORY_SIGNALS.insert(0, stored)
    del _MEMORY_SIGNALS[200:]
    return stored


def _is_uuid(value: Any) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, TypeError, AttributeError):
        return False


async def list_active_signals() -> list[dict[str, Any]]:
    try:
        async with SessionLocal() as session:
            result = await session.execute(
                select(Signal).where(Signal.status == "ACTIVE").order_by(Signal.timestamp.desc()).limit(20)
            )
            return [model_to_dict(row) for row in result.scalars().all()]
    except _DB_ERRORS as exc:
        logger.warning(f"Could not read active signals (memory fallback): {exc}")
        return [s for s in _MEMORY_SIGNALS if s.get("status") == "ACTIVE"]


async def list_signal_history(hours: int = 24, limit: int = 200) -> list[dict[str, Any]]:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    try:
        async with SessionLocal() as session:
            result = await session.execute(
                select(Signal).where(Signal.timestamp >= cutoff.replace(tzinfo=None))
                .order_by(Signal.timestamp.desc()).limit(limit)
            )
            return [model_to_dict(row) for row in result.scalars().all()]
    except _DB_ERRORS as exc:
        logger.warning(f"Could not read signal history (memory fallback): {exc}")
        return [s for s in _MEMORY_SIGNALS if s.get("timestamp", "") >= cutoff.isoformat()][:limit]


async def get_signal(signal_id: str) -> dict[str, Any] | None:
    for item in _MEMORY_SIGNALS:
        if str(item.get("signal_id")) == signal_id:
            return item
    try:
        async with SessionLocal() as session:
            signal = await session.get(Signal, uuid.UUID(signal_id))
            return model_to_dict(signal) if signal else None
    except (*_DB_ERRORS, ValueError) as exc:
        logger.warning(f"Could not read signal {signal_id}: {exc}")
        return None


async def update_signal_status(signal_id: str, status: str, outcome: str | None = None) -> dict[str, Any] | None:
    for item in _MEMORY_SIGNALS:
        if str(item.get("signal_id")) == signal_id:
            item["status"] = status
            if outcome:
                item["outcome"] = outcome
    try:
        values: dict[str, Any] = {"status": status}
        if outcome:
            values["outcome"] = outcome
        async with SessionLocal() as session:
            await session.execute(
                update(Signal).where(Signal.signal_id == uuid.UUID(signal_id)).values(**values)
            )
            await session.commit()
    except (*_DB_ERRORS, ValueError) as exc:
        logger.warning(f"Could not update signal {signal_id}: {exc}")
    return await get_signal(signal_id)


async def create_journal_entry(payload: dict[str, Any]) -> dict[str, Any]:
    source = str(payload.get("source") or "MANUAL").upper()
    source = source if source in ("AUTO", "MANUAL") else "MANUAL"
    entry = {
        "trade_id": str(payload.get("trade_id", uuid.uuid4())),
        "signal_id": payload.get("signal_id"),
        "user_entry_price": payload.get("user_entry_price"),
        "user_exit_price": payload.get("user_exit_price"),
        "actual_pnl_pct": payload.get("actual_pnl_pct"),
        "slippage_pct": payload.get("slippage_pct"),
        "execution_time": payload.get("execution_time"),
        "notes": payload.get("notes"),
        "source": source,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        async with SessionLocal() as session:
            kwargs = {**payload, "source": source}
            for key in ("signal_id", "trade_id"):
                if kwargs.get(key) and _is_uuid(kwargs[key]):
                    kwargs[key] = uuid.UUID(str(kwargs[key]))
                else:
                    kwargs.pop(key, None)
            if kwargs.get("execution_time"):
                kwargs["execution_time"] = _as_datetime(kwargs["execution_time"])
            journal = TradeJournal(**kwargs)
            session.add(journal)
            await session.commit()
            entry = model_to_dict(journal)
    except (*_DB_ERRORS, ValueError, TypeError) as exc:
        logger.warning(f"Could not persist journal entry (memory fallback): {exc}")
    _MEMORY_JOURNAL.insert(0, entry)
    return entry


async def close_journal_for_signal(signal_id: str, exit_price: float,
                                   pnl_pct: float) -> int:
    """Fill the auto-journal record linked to a signal once its outcome is known.

    Returns how many memory entries were updated (the database update is
    best-effort). Manual entries are never touched.
    """
    updated = 0
    for item in _MEMORY_JOURNAL:
        if (str(item.get("signal_id")) == str(signal_id)
                and str(item.get("source", "MANUAL")).upper() == "AUTO"
                and item.get("user_exit_price") is None):
            item["user_exit_price"] = exit_price
            item["actual_pnl_pct"] = pnl_pct
            updated += 1
    if not _is_uuid(signal_id):
        return updated
    try:
        async with SessionLocal() as session:
            result = await session.execute(
                update(TradeJournal)
                .where(TradeJournal.signal_id == uuid.UUID(signal_id),
                       TradeJournal.source == "AUTO",
                       TradeJournal.user_exit_price.is_(None))
                .values(user_exit_price=exit_price, actual_pnl_pct=pnl_pct)
            )
            updated = max(updated, int(result.rowcount or 0))
            await session.commit()
    except (*_DB_ERRORS, ValueError) as exc:
        logger.warning(f"Could not close auto journal for signal {signal_id}: {exc}")
    return updated


async def list_journal(limit: int = 100) -> list[dict[str, Any]]:
    try:
        async with SessionLocal() as session:
            result = await session.execute(select(TradeJournal).order_by(TradeJournal.created_at.desc()).limit(limit))
            return [model_to_dict(row) for row in result.scalars().all()]
    except _DB_ERRORS as exc:
        logger.warning(f"Could not read journal (memory fallback): {exc}")
        return _MEMORY_JOURNAL[:limit]


async def update_journal_entry(trade_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    for item in _MEMORY_JOURNAL:
        if str(item.get("trade_id")) == trade_id:
            item.update(payload)
    try:
        async with SessionLocal() as session:
            values = dict(payload)
            if values.get("execution_time"):
                values["execution_time"] = _as_datetime(values["execution_time"])
            await session.execute(update(TradeJournal).where(TradeJournal.trade_id == uuid.UUID(trade_id)).values(**values))
            await session.commit()
    except (*_DB_ERRORS, ValueError) as exc:
        logger.warning(f"Could not update journal entry {trade_id}: {exc}")
    return next((item for item in _MEMORY_JOURNAL if str(item.get("trade_id")) == trade_id), payload)


async def save_scan_audit(scan_id: str, timestamp: Any, summary: dict[str, Any],
                          rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Persist one scan's funnel summary + per-symbol audit rows (Task 1)."""
    moment = _as_datetime(timestamp)
    entry = {
        "scan_id": str(scan_id),
        "timestamp": _utc_iso(moment),
        "summary": summary,
        "rows": rows,
    }
    try:
        async with SessionLocal() as session:
            session.add(ScanAudit(
                scan_id=str(scan_id)[:40],
                timestamp=moment,
                summary_json=json.dumps(summary, default=str),
                rows_json=json.dumps(rows, default=str),
            ))
            await session.commit()
        # Keep storage bounded: the audit is a rolling diagnostic window.
        keep = max(1, int(getattr(settings, "SCAN_AUDIT_KEEP", 120)))
        try:
            async with SessionLocal() as session:
                keep_ids = (
                    select(ScanAudit.scan_id)
                    .order_by(ScanAudit.timestamp.desc())
                    .limit(keep)
                )
                await session.execute(
                    delete(ScanAudit).where(ScanAudit.scan_id.not_in(keep_ids))
                )
                await session.commit()
        except _DB_ERRORS as exc:
            logger.debug(f"Could not prune scan audit history: {exc}")
    except (*_DB_ERRORS, TypeError, ValueError) as exc:
        logger.warning(f"Could not persist scan audit (memory fallback): {exc}")
    _MEMORY_SCAN_AUDITS.insert(0, entry)
    del _MEMORY_SCAN_AUDITS[20:]
    return entry


def _audit_model_to_dict(model: Any, include_rows: bool = True) -> dict[str, Any]:
    try:
        summary = json.loads(model.summary_json or "{}")
    except (TypeError, ValueError):
        summary = {}
    entry: dict[str, Any] = {
        "scan_id": str(model.scan_id),
        "timestamp": _serialize(model.timestamp),
        "summary": summary,
    }
    if include_rows:
        try:
            entry["rows"] = json.loads(model.rows_json or "[]")
        except (TypeError, ValueError):
            entry["rows"] = []
    return entry


async def list_scan_audits(limit: int = 10, include_rows: bool = False) -> list[dict[str, Any]]:
    try:
        async def _read() -> list[dict[str, Any]]:
            async with SessionLocal() as session:
                result = await session.execute(
                    select(ScanAudit).order_by(ScanAudit.timestamp.desc()).limit(limit)
                )
                return [_audit_model_to_dict(row, include_rows=include_rows)
                        for row in result.scalars().all()]
        return await asyncio.wait_for(_read(), timeout=3.0)
    except (*_DB_ERRORS, asyncio.TimeoutError) as exc:
        logger.warning(f"Could not read scan audits (memory fallback): {exc}")
        entries = []
        for item in _MEMORY_SCAN_AUDITS[:limit]:
            if include_rows:
                entries.append(item)
            else:
                entries.append({key: value for key, value in item.items() if key != "rows"})
        return entries


async def latest_scan_audit() -> dict[str, Any] | None:
    entries = await list_scan_audits(limit=1, include_rows=True)
    return entries[0] if entries else None


async def get_scan_audit(scan_id: str) -> dict[str, Any] | None:
    for item in _MEMORY_SCAN_AUDITS:
        if str(item.get("scan_id")) == str(scan_id):
            return item
    try:
        async with SessionLocal() as session:
            row = await session.get(ScanAudit, str(scan_id))
            return _audit_model_to_dict(row, include_rows=True) if row else None
    except _DB_ERRORS as exc:
        logger.warning(f"Could not read scan audit {scan_id}: {exc}")
        return None


async def record_execution_event(event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Persist an execution lifecycle event; falls back to bounded memory."""
    moment = datetime.now(timezone.utc)
    entry = {
        "id": str(uuid.uuid4()),
        "timestamp": _utc_iso(moment),
        "event_type": str(event_type)[:40],
        "symbol": str(payload.get("symbol", "") or "")[:20] or None,
        "intent_id": str(payload.get("intent_id", "") or "")[:64] or None,
        "payload": payload,
    }
    try:
        async with SessionLocal() as session:
            session.add(ExecutionEvent(
                timestamp=moment.replace(tzinfo=None),
                event_type=entry["event_type"],
                symbol=entry["symbol"],
                intent_id=entry["intent_id"],
                payload_json=json.dumps(payload, default=str),
            ))
            await session.commit()
    except (*_DB_ERRORS, TypeError, ValueError) as exc:
        logger.debug(f"Execution event persisted in memory only: {exc}")
    _MEMORY_EXECUTION_EVENTS.insert(0, entry)
    del _MEMORY_EXECUTION_EVENTS[500:]
    return entry


async def list_execution_events(limit: int = 100) -> list[dict[str, Any]]:
    try:
        async with SessionLocal() as session:
            result = await session.execute(
                select(ExecutionEvent).order_by(ExecutionEvent.timestamp.desc()).limit(limit)
            )
            rows: list[dict[str, Any]] = []
            for row in result.scalars().all():
                payload = json.loads(row.payload_json or "{}")
                rows.append({
                    "id": str(row.id),
                    "timestamp": _utc_iso(row.timestamp),
                    "event_type": row.event_type,
                    "symbol": row.symbol,
                    "intent_id": row.intent_id,
                    "payload": payload,
                })
            return rows
    except (*_DB_ERRORS, ValueError) as exc:
        logger.debug(f"Execution events read from memory fallback: {exc}")
        return _MEMORY_EXECUTION_EVENTS[:limit]


async def log_system(module: str, level: str, message: str) -> None:
    try:
        async with SessionLocal() as session:
            session.add(SystemLog(module=module[:50], level=level[:10], message=message[:2000]))
            await session.commit()
    except _DB_ERRORS as exc:
        logger.debug(f"Could not write system log: {exc}")


async def list_system_logs(limit: int = 100) -> list[dict[str, Any]]:
    try:
        async with SessionLocal() as session:
            result = await session.execute(select(SystemLog).order_by(SystemLog.timestamp.desc()).limit(limit))
            return [model_to_dict(row) for row in result.scalars().all()]
    except _DB_ERRORS as exc:
        logger.debug(f"Could not read system logs: {exc}")
        return []


async def performance_metrics(days: int = 7) -> dict[str, Any]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    signals = await list_signal_history(hours=days * 24, limit=5000)
    journal = await list_journal(limit=5000)
    decided = [item for item in signals if item.get("outcome") in ("T1_HIT", "T2_HIT", "SL_HIT")]
    expired = [item for item in signals if item.get("outcome") == "EXPIRED"]
    wins = [item for item in decided if item.get("outcome") in ("T1_HIT", "T2_HIT")]

    def in_window(item: dict[str, Any]) -> bool:
        try:
            return to_datetime(item.get("created_at")) >= cutoff
        except (TypeError, ValueError):
            return False

    pnls = [float(item.get("actual_pnl_pct") or 0.0) for item in journal
            if in_window(item) and item.get("actual_pnl_pct") is not None]
    gross_profit = sum(pnl for pnl in pnls if pnl > 0)
    gross_loss = abs(sum(pnl for pnl in pnls if pnl < 0))
    auto_entries = [item for item in journal
                    if str(item.get("source", "MANUAL")).upper() == "AUTO"]
    manual_entries = [item for item in journal
                      if str(item.get("source", "MANUAL")).upper() != "AUTO"]
    return {
        "period_days": days,
        "signals_generated": len(signals),
        "signals_closed": len(decided),
        "expired": len(expired),
        "wins": len(wins),
        "win_rate_pct": round(len(wins) / len(decided) * 100, 2) if decided else 0.0,
        "profit_factor": round(gross_profit / gross_loss, 2) if gross_loss else (gross_profit or 0.0),
        "total_pnl_pct": round(sum(pnls), 3),
        "journal_entries": len(journal),
        "auto_journal_entries": len(auto_entries),
        "manual_journal_entries": len(manual_entries),
    }


__all__ = [
    "engine", "SessionLocal", "init_db", "upsert_symbols", "insert_candles",
    "insert_derivatives", "create_signal", "list_active_signals", "list_signal_history",
    "get_signal", "update_signal_status", "create_journal_entry", "close_journal_for_signal",
    "list_journal", "update_journal_entry", "log_system", "list_system_logs",
    "record_execution_event", "list_execution_events",
    "performance_metrics",
]
