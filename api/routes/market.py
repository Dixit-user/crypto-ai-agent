"""Market state and OHLCV endpoints.

When the agent runs in the same process the live ``MarketState`` is used directly.
When it runs in a separate container/process (the docker-compose default) the
endpoints fall back to the Redis snapshots the agent mirrors every second.
"""
from __future__ import annotations

from datetime import timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from api.schemas import CandleResponse, MarketOverview, SymbolSnapshot
from api.state import get_cache, get_runtime
from config.settings import settings
from database import crud
from utils.fx import get_usd_inr_rate
from utils.helpers import aggregate_candles, iso_utc, now_utc

router = APIRouter(prefix="/market", tags=["market"])

_FIELDS = (
    "current_price", "direction", "strategy_type", "mos", "tqs_score", "rvol", "rsi",
    "atr_1m", "atr_3m", "vwap", "spread_pct", "bid_ask_imbalance", "funding_rate",
    "oi_change_pct", "negative_news_detected", "macro_event_soon",
)


async def _snapshot(symbol: str) -> dict[str, Any] | None:
    symbol = symbol.upper()
    runtime = get_runtime()
    if runtime is not None:
        return runtime.state.snapshots.get(symbol)
    cache = get_cache()
    if cache is not None:
        cached = await cache.get_snapshot(symbol)
        if cached:
            return cached
    # Last resort: rebuild a minimal snapshot from persisted candles so the
    # dashboard still charts data when the agent runs in another process and
    # Redis is unavailable (local development without Docker).
    candles = await crud.recent_candles(symbol, limit=200)
    if not candles:
        return None
    last = candles[-1]
    previous = candles[-2] if len(candles) > 1 else last
    prior_close = float(previous.get("close", 0.0) or 0.0)
    change = ((float(last["close"]) - prior_close) / prior_close * 100.0) if prior_close else 0.0
    return {
        "symbol": symbol,
        "candles_1m": candles,
        "candles_3m": aggregate_candles(candles, 3),
        "current_price": float(last["close"]),
        "price_change_1m_pct": change,
    }


async def _universe() -> list[str]:
    runtime = get_runtime()
    if runtime is not None:
        return sorted(runtime.state.snapshots.keys())
    cache = get_cache()
    if cache is not None:
        names = sorted(await cache.get_universe())
        if names:
            return names
    return await crud.list_symbols()


@router.get("/overview", response_model=MarketOverview)
async def overview() -> MarketOverview:
    runtime = get_runtime()
    if runtime is not None:
        state = runtime.state
        btc = state.btc_data()
        breaker = await runtime.cache.get_circuit_breaker() if runtime.cache else {"paused": False, "reason": ""}
        return MarketOverview(
            status=runtime.status,
            total_symbols=len(state.snapshots),
            opportunities=len(runtime.latest_signals),
            btc_change_1m_pct=float(btc.get("price_change_1m_pct", 0.0)),
            circuit_breaker_paused=bool(breaker.get("paused")),
            circuit_breaker_reason=str(breaker.get("reason", "")),
            last_scan_at=iso_utc(runtime.last_scan_at) if runtime.last_scan_at else None,
            output_top_n=settings.OUTPUT_TOP_N,
            top_symbols=[{"symbol": s.get("symbol"), "mos": s.get("mos")} for s in runtime.latest_signals[:5]],
        )

    symbols = await _universe()
    if not symbols:
        return MarketOverview(
            status="STARTING", total_symbols=0, opportunities=0, btc_change_1m_pct=0.0,
            circuit_breaker_paused=False, circuit_breaker_reason="Runtime not started",
            output_top_n=settings.OUTPUT_TOP_N,
        )

    cache = get_cache()
    breaker = (await cache.get_circuit_breaker() if cache is not None
               else {"paused": False, "reason": "Database snapshot mode (no live runtime)"})
    btc = await _snapshot("BTCUSDT") or {}
    active_ids = await cache.get_active_signals() if cache is not None else []
    opportunities = len(active_ids) if active_ids else len(await crud.list_active_signals())
    last_scan = await cache.get_last_scan() if cache is not None else None
    status = "RUNNING"
    stale = False
    if not last_scan:
        latest = await crud.latest_candle_time()
        last_scan = iso_utc(latest.replace(tzinfo=timezone.utc)) if latest else None
        if latest is None:
            status = "STARTING"
        else:
            age = (now_utc() - latest.replace(tzinfo=timezone.utc)).total_seconds()
            # Three missed scan intervals means the split-mode agent is not writing.
            stale = age > max(300.0, 3 * settings.SCAN_INTERVAL_SECONDS)
            status = "STALE" if stale else "RUNNING"
    return MarketOverview(
        status=status,
        total_symbols=len(symbols),
        opportunities=opportunities,
        btc_change_1m_pct=float(btc.get("price_change_1m_pct", 0.0) or 0.0),
        circuit_breaker_paused=bool(breaker.get("paused")),
        circuit_breaker_reason=("Agent offline — no recent candles. Start: python main.py"
                                if stale else str(breaker.get("reason", ""))),
        last_scan_at=last_scan,
        output_top_n=settings.OUTPUT_TOP_N,
        top_symbols=[],
    )


@router.get("/symbols")
async def symbols() -> dict[str, object]:
    names = await _universe()
    return {"count": len(names), "symbols": names}


@router.get("/scanner")
async def scanner_report() -> dict[str, Any]:
    """Legacy compact scanner report (see also /api/audit/latest)."""
    from filters import scanner
    report = scanner.get_last_report()
    if not report:
        return {
            "available": False,
            "rows": [],
            "message": "No scan yet - run python main.py --once",
        }
    return {"available": True, **report}


@router.get("/fx")
async def fx(force: bool = Query(default=False)) -> dict[str, Any]:
    """USD/INR reference rate used by the dashboard's rupee display."""
    return await get_usd_inr_rate(force=force)


@router.get("/{symbol}", response_model=SymbolSnapshot)
async def symbol_snapshot(symbol: str) -> SymbolSnapshot:
    data = await _snapshot(symbol)
    if not data:
        raise HTTPException(status_code=404, detail=f"No state for {symbol}")
    payload = {"symbol": symbol.upper(), **{key: data.get(key) for key in _FIELDS}}
    payload["negative_news_detected"] = bool(data.get("negative_news_detected", False))
    payload["macro_event_soon"] = bool(data.get("macro_event_soon", False))
    return SymbolSnapshot.model_validate(payload)


@router.get("/{symbol}/candles", response_model=list[CandleResponse])
async def candles(symbol: str, interval: str = Query(default="1m", pattern="^(1m|3m|5m|15m|1h|4h)$"),
                  limit: int = Query(default=200, ge=1, le=1000)) -> list[CandleResponse]:
    data = await _snapshot(symbol)
    if not data:
        raise HTTPException(status_code=404, detail=f"No state for {symbol}")
    minutes = {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "1h": 60, "4h": 240}[interval]
    source: list[dict[str, Any]] = []
    # Prefer real exchange candles for the requested interval so chart timelines
    # line up with Binance (aggregation from 1m can drift at bucket boundaries).
    runtime = get_runtime()
    rest = getattr(runtime, "rest", None) if runtime is not None else None
    if rest is not None:
        try:
            fetched = await rest.klines(symbol, interval, limit)
            if fetched:
                source = fetched
                data[f"candles_{interval}"] = fetched
        except Exception:  # noqa: BLE001 - chart falls back to local data
            source = []
    if not source:
        source = data.get(f"candles_{interval}") or []
    if not source:
        base = data.get("candles_1m") or []
        source = aggregate_candles(base, minutes) if minutes > 1 else list(base)
    source = source[-limit:]
    return [CandleResponse(
        time=int(c.get("time", 0)), open=float(c["open"]), high=float(c["high"]),
        low=float(c["low"]), close=float(c["close"]), volume=float(c.get("volume", 0.0)),
    ) for c in source]


@router.get("/{symbol}/orderbook")
async def orderbook(symbol: str) -> dict[str, object]:
    data = await _snapshot(symbol)
    if not data:
        raise HTTPException(status_code=404, detail=f"No state for {symbol}")
    book = data.get("order_book", {})
    return {"symbol": symbol.upper(), "bids": book.get("bids", [])[:20],
            "asks": book.get("asks", [])[:20], "spread_pct": data.get("spread_pct", 0.0),
            "imbalance": data.get("bid_ask_imbalance", 0.0)}
