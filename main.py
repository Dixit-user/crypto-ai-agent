"""Central orchestrator - 8-phase crypto scalping agent (manual execution only).

Run:
    python main.py                 # full 24/7 pipeline
    python main.py --once          # seed + one scan, then exit
    python main.py --no-ws         # REST polling only (no WebSocket streams)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from typing import Any

import aiohttp

import api.main as api_main
import api.state as api_state
from analysis.news_guard import NewsGuard
from analysis.strategies import detect_strategy
from config import constants as C
from config.settings import settings
from data.binance_rest import BinanceREST
from data.binance_ws import BinanceWebSocketManager
from data.data_sync import MarketState
from data.redis_cache import RedisCache
from data.types import SymbolData
from data.universe_discovery import UniverseDiscovery
from database import crud
from engine.prediction import build_reasoning, calculate_probability, calculate_trade_parameters
from engine.calibration import build_calibration_report
from engine.momentum_detector import detect_momentum
from engine.derivatives_intelligence import detect_derivatives_intelligence
from engine.momentum_detector import detect_momentum
from engine.opportunity_radar import build_opportunities
from engine.opportunity_tracker import load_state, lock_ideas, save_state
from engine.paper_execution import PaperExecutionEngine
from engine.performance_analyzer import analyze_trades
from engine.backtest_engine import run_backtest
from engine.execution import ExecutionEngine
from engine.risk_manager import check_circuit_breakers, evaluate_risk
from engine.scoring import calculate_tqs, rank_setups
from filters.scanner import scan_universe, summarize_audit, write_audit_snapshot
from mcp.client import MCPClient
from mcp.fusion import fuse_mcp
from output.alerts import AlertManager
from output.dashboard import format_signal_json
from utils.helpers import age_ms, iso_utc, now_utc, to_datetime
from utils.logger import logger

app = api_main.app


class TradingAgent:
    def __init__(self, no_ws: bool = False) -> None:
        self.state = MarketState()
        self.cache = RedisCache()
        self.alerts = AlertManager()
        self.rest = BinanceREST(alerts=self.alerts)
        self.universe_discovery = UniverseDiscovery(self.rest)
        self.news = NewsGuard()
        self.ws: BinanceWebSocketManager | None = None
        self.execution: ExecutionEngine | None = None
        self._execution_ready = False
        self.no_ws = no_ws
        self.status = "INITIALIZING"
        self.started_at = time.time()
        self.last_scan_at: datetime | None = None
        self.latest_signals: list[dict[str, Any]] = []
        self.active_signals: list[str] = []
        self.account_data: dict[str, Any] = {
            "total_balance": settings.ACCOUNT_BALANCE_USDT,
            "starting_balance": settings.ACCOUNT_BALANCE_USDT,
            "available_margin": settings.AVAILABLE_MARGIN_USDT,
            "risk_per_trade_pct": settings.RISK_PER_TRADE_PCT,
            "max_leverage": settings.MAX_LEVERAGE,
            "daily_pnl": 0.0,
        }
        self._tasks: list[asyncio.Task[Any]] = []
        self._last_cache_write: dict[str, float] = {}
        self._recent_signals: dict[tuple[str, str], datetime] = {}
        self._ws_last_seen: dict[str, float] = {}
        self._last_rest_refresh: float = 0.0
        self._fallback_warnings: set[str] = set()
        # ---- V3 Phase 1 - Kill Switch & Protection State ----
        self.kill_switch_enabled: bool = settings.KILL_SWITCH_ENABLED
        self.consecutive_losses: int = 0
        self.daily_drawdown_pct: float = 0.0
        self.weekly_drawdown_pct: float = 0.0
        self.market_regime: str = "neutral"  # bull / bear / sideways / high_vol / low_vol
        self._last_regime_check: float = 0.0
        # ---- Isolated live execution (disabled by default) -----------------
        if settings.EXECUTION_ENABLED:
            recorder = (
                crud.record_execution_event
                if settings.EXECUTION_EVENT_PERSISTENCE else None
            )
            self.execution = ExecutionEngine(
                config=settings,
                alerts=self.alerts,
                event_recorder=recorder,
            )
        allowed_tools = {
            tool.strip()
            for tool in settings.MCP_ALLOWED_TOOLS.split(",")
            if tool.strip()
        }
        blocked_tools = {
            tool.strip()
            for tool in settings.MCP_BLOCKED_TOOLS.split(",")
            if tool.strip()
        }
        self.mcp = MCPClient(
            settings.MCP_URL,
            timeout_seconds=settings.MCP_TIMEOUT_SECONDS,
            max_retries=settings.MCP_MAX_RETRIES,
            allowed_tools=allowed_tools,
            blocked_tools=blocked_tools,
            enabled=settings.MCP_ENABLED,
        )

    # ------------------------------------------------------------------ #
    # Phase 1 - ingestion & state
    # ------------------------------------------------------------------ #
    async def initialize(self) -> None:
        logger.info("Initialising crypto scalping agent")
        try:
            # Ensure tables + forward migrations exist before the first read,
            # including split mode where no API process runs init_db().
            await crud.init_db()
        except Exception as exc:  # noqa: BLE001 - the agent keeps running on fallbacks
            logger.warning(f"Database initialisation failed (fallbacks active): {exc}")
        await self.cache.connect()
        # ---- V3 Phase 3 - Sync server time with Binance ----
        await self.rest.sync_server_time()
        logger.info(
            f"Server time synced: offset={self.rest._server_time_offset_ms}ms"
        )
        # ---- V3 Phase 2 - Dynamic Universe Discovery ----
        snapshot = await self.universe_discovery.discover_universe()
        symbols = self.universe_discovery.get_tradable_symbols()
        if settings.MAX_SYMBOLS > 0 and len(symbols) > settings.MAX_SYMBOLS:
            # Cap by liquidity tier first, then volume within tier
            tier_a = self.universe_discovery.get_tier_a_symbols()
            tier_b_c = [s for s in symbols if s not in set(tier_a)]
            symbols = tier_a + tier_b_c[: settings.MAX_SYMBOLS - len(tier_a)]
        if "BTCUSDT" not in symbols and symbols:
            symbols.insert(0, "BTCUSDT")
        logger.info(
            f"Universe: {len(symbols)} USDT-M perpetual contracts "
            f"(Tier A={snapshot.tier_counts['A']}, B={snapshot.tier_counts['B']}, "
            f"C={snapshot.tier_counts['C']})"
        )

        # Build metadata dict for crud.upsert_symbols from universe snapshot
        metadata_list = []
        for symbol in symbols:
            info = self.universe_discovery.get_contract_info(symbol)
            if info:
                metadata_list.append({
                    "symbol": info.symbol,
                    "base_asset": info.base_asset,
                    "quote_asset": info.quote_asset,
                    "tick_size": info.tick_size,
                    "min_qty": info.min_qty,
                    "is_active": info.is_active,
                })
        await crud.upsert_symbols(metadata_list)
        states = await self.rest.seed_universe(symbols)
        for symbol, seeded in states.items():
            self.state.seed_symbol(symbol, seeded)
            await self.cache.set_snapshot(symbol, self.state.snapshots[symbol])
        # Persist the last 100 candles per symbol (the rest are already in RAM).
        persist_gate = asyncio.Semaphore(8)

        async def persist_seed(symbol: str, seeded: SymbolData) -> None:
            async with persist_gate:
                await crud.insert_candles(symbol, seeded["candles_1m"][-100:])

        await asyncio.gather(*(persist_seed(symbol, seeded) for symbol, seeded in states.items()))
        await self.cache.set_universe(sorted(self.state.snapshots.keys()))
        # The REST seed is fresh; avoid a duplicate refresh on an immediate first scan.
        self._last_rest_refresh = time.monotonic()

        self.active_signals = await self._load_active_signals()
        api_state.set_runtime(self)

        if not self.no_ws:
            self.ws = BinanceWebSocketManager(
                symbols,
                on_kline=self._on_kline,
                on_agg_trade=self._on_agg_trade,
                on_depth=self._on_depth,
                on_mark_price=self._on_mark_price,
                on_ticker_arr=self._on_ticker_arr,
                on_force_order=self._on_force_order,
                alerts=self.alerts,
            )
            await self.ws.start()
        if self.execution is not None:
            try:
                await self.execution.start()
                self._execution_ready = True
                if self.execution.guard.kill_switch:
                    self.kill_switch_enabled = True
            except Exception as exc:  # noqa: BLE001 - fail closed, keep scanner alive
                logger.error(f"Execution engine failed to start (entries disabled): {exc}")
                await self.alerts.notify_telegram_text(
                    f"EXECUTION STARTUP FAILED - entries disabled\nReason: {exc}"
                )
        self.status = "RUNNING"
        logger.info("Agent initialised - scanner is live")

    async def _load_active_signals(self) -> list[str]:
        """Signals the user actually executed (manual journal), not paper records."""
        entries = await crud.list_journal(limit=500)
        return [str(entry["signal_id"]) for entry in entries
                if entry.get("signal_id") and not entry.get("user_exit_price")
                and str(entry.get("source", "MANUAL")).upper() != "AUTO"]

    async def _auto_journal(self, signal: dict[str, Any]) -> None:
        """Mirror every published signal into the journal (paper record).

        The user no longer has to recreate each signal manually; real fills can
        still be added later as separate MANUAL entries.
        """
        zone = signal.get("entry_zone") or {}
        try:
            entry_low = float(zone.get("min", signal.get("entry_zone_min", signal.get("entry", 0.0))))
            entry_high = float(zone.get("max", signal.get("entry_zone_max", signal.get("entry", 0.0))))
        except (TypeError, ValueError):
            entry_low = entry_high = float(signal.get("entry", 0.0) or 0.0)
        if entry_low <= 0 or entry_high <= 0:
            return
        midpoint = round((entry_low + entry_high) / 2.0, 10)
        notes = (
            f"AUTO {signal.get('symbol')} {signal.get('direction')} · {signal.get('strategy_type')} · "
            f"zone {entry_low:g}-{entry_high:g} · SL {float(signal.get('stop_loss', 0.0)):g} · "
            f"T1 {float(signal.get('target_1', 0.0)):g} · T2 {float(signal.get('target_2', 0.0)):g} · "
            f"TQS {signal.get('tqs_score')} · Prob {signal.get('probability_pct')}%"
        )
        try:
            await crud.create_journal_entry({
                "signal_id": signal.get("signal_id"),
                "user_entry_price": midpoint,
                "execution_time": signal.get("timestamp"),
                "notes": notes,
                "source": "AUTO",
            })
        except Exception as exc:  # noqa: BLE001 - journal mirroring must never stop a scan
            logger.warning(f"Could not auto-journal {signal.get('symbol')}: {exc}")

    async def _maybe_cache(self, symbol: str, interval: float = 2.0) -> None:
        now = time.monotonic()
        if now - self._last_cache_write.get(symbol, 0.0) < interval:
            return
        self._last_cache_write[symbol] = now
        if snapshot := self.state.snapshot(symbol):
            await self.cache.set_snapshot(symbol, snapshot)

    async def _on_kline(self, symbol: str, payload: dict[str, Any], interval: str = "1m") -> None:
        self._ws_last_seen["kline"] = time.monotonic()
        now_ms = self.rest.server_now_ms()
        self.state.update_kline(symbol, payload, interval, now_ms=now_ms)
        if payload.get("k", {}).get("x"):
            snapshot = self.state.snapshot(symbol)
            if snapshot:
                await self.cache.set_snapshot(symbol, snapshot)
                await crud.insert_candles(symbol, snapshot["candles_1m"][-1:])
                await crud.insert_derivatives(symbol, snapshot)

    async def _on_agg_trade(self, symbol: str, payload: dict[str, Any]) -> None:
        self._ws_last_seen["agg_trade"] = time.monotonic()
        self.state.update_agg_trade(symbol, payload)
        await self._maybe_cache(symbol)

    async def _on_depth(self, symbol: str, payload: dict[str, Any]) -> None:
        self._ws_last_seen["depth"] = time.monotonic()
        self.state.update_depth(symbol, payload)
        await self._maybe_cache(symbol)

    async def _on_mark_price(self, symbol: str, payload: dict[str, Any]) -> None:
        self._ws_last_seen["mark_price"] = time.monotonic()
        self.state.update_mark_price(symbol, payload)

    async def _on_force_order(self, stream: str, data: Any, interval: str) -> None:
        """Update live liquidation intelligence from Binance forceOrder events."""
        self._ws_last_seen["force_order"] = time.monotonic()
        if isinstance(data, dict):
            self.state.update_force_order(data)

    async def _on_ticker_arr(self, stream: str, data: Any, interval: str) -> None:
        """Handle market-wide ticker array (!ticker@arr).

        Updates all symbol snapshots with latest price and 24h stats from the
        market-wide ticker stream. Used for lightweight broad discovery.
        """
        self._ws_last_seen["ticker_arr"] = time.monotonic()
        if not isinstance(data, list):
            return
        for ticker in data:
            try:
                symbol = str(ticker.get("s", "")).upper()
                if not symbol:
                    continue
                price = float(ticker.get("c", 0) or 0)
                if price <= 0:
                    continue
                snapshot = self.state.snapshot(symbol)
                if snapshot:
                    snapshot["current_price"] = price
                    snapshot["ticker_last_price"] = price
                    snapshot["ticker_high_24h"] = float(ticker.get("h", 0) or 0)
                    snapshot["ticker_low_24h"] = float(ticker.get("l", 0) or 0)
                    snapshot["ticker_volume_24h"] = float(ticker.get("v", 0) or 0)
                    snapshot["ticker_quote_volume_24h"] = float(ticker.get("q", 0) or 0)
                    await self.cache.set_snapshot(symbol, snapshot)
            except (TypeError, ValueError, KeyError):
                continue

    def _ws_stream_stale(self, kind: str, max_age: float = 75.0) -> bool:
        """True when a stream type has produced no messages recently (or WS is off)."""
        if self.no_ws or self.ws is None:
            return True
        return time.monotonic() - self._ws_last_seen.get(kind, 0.0) > max_age

    async def _ensure_fresh_market_data(self) -> None:
        """Reconcile RAM with REST at the start of every scan.

        Depth is always refreshed for volume-qualified symbols because the
        exchange's diff-depth WebSocket is harder to keep consistent than a
        top-20 snapshot.  Candles/funding are fetched over REST only when their
        WebSocket streams are silent (some networks only deliver trade/depth),
        which keeps request weight far below Binance's limits.
        """
        if self.status != "RUNNING":
            return
        if time.monotonic() - self._last_rest_refresh < 30.0:
            return
        stale_kline = self._ws_stream_stale("kline")
        if stale_kline and "kline" not in self._fallback_warnings:
            self._fallback_warnings.add("kline")
            logger.warning("kline WebSocket stream is silent; using REST kline refresh")

        try:
            volumes = await self.rest.all_quote_volumes()
            fundings = await self.rest.all_funding_rates()
        except (RuntimeError, ValueError, aiohttp.ClientError) as exc:
            logger.warning(f"REST reconciliation skipped: {exc}")
            return

        ranked_volumes = sorted(volumes.values(), reverse=True)
        top_volume_cutoff = (
            ranked_volumes[max(0, int(len(ranked_volumes) * (1.0 - settings.LIQUIDITY_PERCENTILE_TOP)) - 1)]
            if ranked_volumes
            else 0.0
        )
        qualified = [
            symbol for symbol in self.state.snapshots
            if volumes.get(symbol, 0.0) >= top_volume_cutoff
        ]
        # Always keep symbols with a live signal fresh for outcome tracking.
        qualified.extend(
            signal.get("symbol") for signal in self.latest_signals
            if signal.get("symbol") and signal.get("status") == "ACTIVE"
        )
        qualified = list(dict.fromkeys(qualified))
        qualified = qualified[:20]
        gate = asyncio.Semaphore(min(4, int(settings.REST_CONCURRENCY)))

        async def refresh_one(symbol: str) -> None:
            async with gate:
                try:
                    snapshot = self.state.snapshots.get(symbol, {})
                    candle_age = age_ms(snapshot)
                    refresh_klines = (
                        stale_kline
                        or candle_age is None
                        or candle_age > C.MAX_DATA_AGE_MS
                    )
                    candles = (
                        await self.rest.klines(symbol, "1m", limit=10)
                        if refresh_klines else None
                    )
                    book = await self.rest.depth(symbol)
                    oi_updated_at = int(snapshot.get("oi_history_updated_at_ms", 0) or 0)
                    oi_is_stale = (
                        not snapshot.get("oi_15m_ago")
                        or time.time() * 1000 - oi_updated_at > 15 * 60 * 1000
                    )
                    oi_history = (
                        await self.rest.open_interest_hist(symbol)
                        if oi_is_stale else []
                    )
                except (RuntimeError, ValueError, aiohttp.ClientError) as exc:
                    logger.debug(f"REST reconciliation failed for {symbol}: {exc}")
                    return
            if oi_history:
                self.state.apply_oi_history(symbol, oi_history, int(time.time() * 1000))
            if candles:
                self.state.merge_rest_candles(
                    symbol, candles, volumes.get(symbol), fundings.get(symbol)
                )
                # The dashboard API may run in another process without Redis;
                # mirror the reconciled candles so its PostgreSQL fallback stays fresh.
                await crud.insert_candles(symbol, candles[-2:])
            if book and book.get("bids") and book.get("asks"):
                self.state.apply_order_book(symbol, book)
            if snapshot := self.state.snapshots.get(symbol):
                snapshot["quote_volume_24h"] = float(volumes.get(symbol, snapshot.get("quote_volume_24h", 0.0)))
                snapshot["funding_rate"] = float(fundings.get(symbol, snapshot.get("funding_rate", 0.0)))
            await self.cache.set_snapshot(symbol, self.state.snapshots[symbol])

        try:
            await asyncio.wait_for(
                asyncio.gather(*(refresh_one(symbol) for symbol in qualified)),
                timeout=30.0,
            )
        except asyncio.TimeoutError:
            logger.warning("REST reconciliation timed out after 30s; partial refresh will be used")
        self._last_rest_refresh = time.monotonic()
        logger.info(
            f"REST reconciliation: {len(qualified)} symbols "
            f"(klines={'REST' if stale_kline else 'WS'}, depth=REST)"
        )

    # ------------------------------------------------------------------ #
    # Phases 2-6 - scan, detect, predict, risk, rank
    # ------------------------------------------------------------------ #
    async def scan_once(self) -> list[dict[str, Any]]:
        await self._ensure_fresh_market_data()
        # ---- V3 Phase 2 - Periodic Universe Refresh ----
        await self.universe_discovery.maybe_refresh()
        # ---- V3 Phase 3 - Periodic Server Time Sync ----
        if self.rest._should_sync_server_time():
            await self.rest.sync_server_time()
        macro = await asyncio.to_thread(self.news.check_macro)
        self.state.apply_macro(macro)
        snapshots = self.state.all_snapshots()
        # ---- V3 Phase 1 - Market regime detection ----
        self.market_regime = self._detect_market_regime(snapshots)
        scan_id = f"scan_{now_utc().strftime('%Y%m%dT%H%M%S%f')}"
        # Task 1: one audit row per symbol, including rejects. Selection logic is
        # unchanged; the rows only record why each symbol advanced or stopped.
        audit_rows: list[dict[str, Any]] = []
        if settings.MCP_ENABLED:
            async def enrich_before_scan(symbol: str, data: dict[str, Any]) -> None:
                combined: dict[str, Any] = {}
                errors: list[str] = []
                tool_requests = (
                    ("derivatives", {"symbol": symbol, "include": ["oi_history", "funding_history"]}),
                    ("sentiment", {"symbol": symbol, "include": ["binance_square", "social_sentiment"]}),
                    ("whale", {"symbol": symbol, "include": ["cluster_activity", "taker_activity"]}),
                )
                for tool, arguments in tool_requests:
                    try:
                        result = await self.mcp.call_tool(tool, arguments)
                        if isinstance(result, dict):
                            combined.update(result)
                    except Exception as exc:
                        errors.append(f"{tool}: {exc}")
                quality = combined.get("quality_score")
                combined["quality_score"] = quality if quality is not None else (
                    70 if combined and not errors else 0
                )
                fuse_mcp(data, combined if combined else None)
                mcp = data.setdefault("mcp", {})
                mcp["source_errors"] = errors
                if errors:
                    logger.warning(f"MCP partial/unavailable enrichment for {symbol}: {'; '.join(errors)}")

            # MCP enrichment with per-symbol timeout; failures never block a scan.
            tasks = [
                asyncio.wait_for(enrich_before_scan(symbol, data), timeout=3.0)
                for symbol, data in snapshots.items()
            ]
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for symbol, result in zip(snapshots.keys(), results):
                if isinstance(result, Exception):
                    logger.debug(f"MCP enrichment failed for {symbol}: {result}")
        shortlist = scan_universe(snapshots, self.state.btc_data(), audit_out=audit_rows)
        audit_by_symbol = {row["symbol"]: row for row in audit_rows}

        def mark(symbol: str, **values: Any) -> None:
            row = audit_by_symbol.get(symbol)
            if row is not None:
                row.update(values)

        candidates: list[dict[str, Any]] = []
        self.active_signals = await self._load_active_signals()
        news_results = await asyncio.gather(
            *(self.news.guard(item["symbol"]) for item in shortlist),
            return_exceptions=True,
        )
        for item, news in zip(shortlist, news_results):
            symbol, data = item["symbol"], item["data"]
            if isinstance(news, Exception):
                logger.warning(f"News guard failed for {symbol}: {news}")
                news = {"negative_news_detected": False, "macro_event_soon": bool(macro.get("macro_event_soon"))}
                mark(symbol, news_reason=f"News guard unavailable: {news}")
            self.state.apply_news(symbol, news)
            data["negative_news_detected"] = bool(news.get("negative_news_detected"))
            data["macro_event_soon"] = bool(news.get("macro_event_soon"))
            data["high_impact_news_soon"] = bool(news.get("high_impact_news_soon"))
            data["current_spread_pct"] = float(data.get("spread_pct", 0.0))
            if data["negative_news_detected"]:
                logger.info(f"{symbol}: hard rejected (negative news)")
                mark(symbol, news_status="REJECTED", news_reason="Negative news detected",
                     hard_safety_status="NEWS_BLOCKED",
                     final_status="REJECTED_NEWS", final_reason="Negative news detected",
                     final_reason_code="NEWS_NEGATIVE_HEADLINE")
                continue
            mark(symbol, news_status="PASSED")

            # ---- V3 Phase 4 - Early Momentum Detection (Engine A) ----
            momentum = detect_momentum(data)
            data["momentum_score"] = momentum.momentum_score
            data["momentum_direction"] = momentum.direction
            data["body_ratio"] = momentum.body_range_ratio
            mark(symbol, momentum_score=momentum.momentum_score,
                 momentum_direction=momentum.direction or "")
            if momentum.signals:
                mark(symbol, momentum_signals="; ".join(momentum.signals))
            if not momentum.passes_filters:
                logger.debug(f"{symbol}: momentum filter not passed "
                             f"(score={momentum.momentum_score:.1f})")

            # ---- V3 Phase 5 - Derivatives Intelligence (Engine B) ----
            derivatives = detect_derivatives_intelligence(data)
            data["derivatives_score"] = derivatives.derivatives_score
            data["oi_change_pct"] = derivatives.oi_change_pct
            data["funding_rate"] = derivatives.funding_rate
            data["long_short_ratio"] = derivatives.long_short_ratio
            mark(symbol, derivatives_score=derivatives.derivatives_score,
                 oi_change_pct=derivatives.oi_change_pct,
                 funding_rate=derivatives.funding_rate,
                 long_short_ratio=derivatives.long_short_ratio,
                 liquidation_5m_notional=float(data.get("liquidation_5m_notional", 0.0)),
                 liquidation_15m_notional=float(data.get("liquidation_15m_notional", 0.0)),
                 liquidation_cascade_score=float(data.get("liquidation_cascade_score", 0.0)),
                 liquidation_dominant_side=str(data.get("liquidation_dominant_side", "NONE")),
                 liquidation_clusters=data.get("liquidation_clusters", []))
            if derivatives.signals:
                mark(symbol, derivatives_signals="; ".join(derivatives.signals))
            if derivatives.price_oi_divergence:
                mark(symbol, price_oi_divergence=derivatives.price_oi_divergence)

            direction, strategy, _confidence = detect_strategy(data, market_regime=self.market_regime)
            mark(symbol, strategy_type=strategy or None, direction=direction or None)
            if not direction:
                mark(symbol, strategy_status="NO_SETUP", strategy_reason="No strategy setup matched",
                     final_status="REJECTED_STRATEGY", final_reason="No strategy setup matched",
                     final_reason_code="STRATEGY_NO_SETUP")
                continue
            mark(symbol, strategy_status="SETUP_FOUND", strategy_reason=f"{strategy} {direction}")

            params = calculate_trade_parameters(data, direction)
            rr = float(params.get("risk_reward", 0.0) or 0.0) if "error" not in params else 0.0
            mark(symbol, risk_reward=rr)
            if "error" in params or rr < C.MIN_RR:
                reason = str(params.get("error") or f"R:R {rr:.2f} below {C.MIN_RR:.2f}")
                mark(symbol, strategy_status="REJECTED_PARAMS", strategy_reason=reason,
                     trade_plan_status="REJECTED",
                     final_status="REJECTED_TRADE_PARAMS", final_reason=reason,
                     final_reason_code="TRADE_PARAMS_INVALID")
                continue
            probability = calculate_probability(data, direction, strategy)
            tqs = calculate_tqs(data, params, direction)
            mark(symbol, probability_pct=probability, tqs_value=tqs, tqs_threshold=C.TQS_THRESHOLD,
                 trade_plan_status="PASSED")
            if tqs < C.TQS_THRESHOLD:
                reason = f"TQS {tqs:.1f} below {C.TQS_THRESHOLD:.1f}"
                logger.debug(f"{symbol}: TQS {tqs} below {C.TQS_THRESHOLD}")
                mark(symbol, tqs_status="REJECTED", tqs_reason=reason,
                     final_status="REJECTED_TQS", final_reason=reason,
                     final_reason_code="TQS_TOO_LOW")
                continue
            mark(symbol, tqs_status="PASSED")

            risk, reason = evaluate_risk(data, params, self.account_data, self.active_signals)
            if risk is None:
                logger.debug(f"{symbol}: risk rejected - {reason}")
                reason = str(reason or "Risk manager rejected the setup")
                mark(symbol, risk_status="REJECTED", risk_reason=reason,
                     final_status="REJECTED_RISK", final_reason=reason,
                     final_reason_code="RISK_REJECTED")
                continue
            mark(symbol, risk_status="PASSED", risk_reason="",
                 final_status="CANDIDATE", final_reason="Passed all gates; awaiting ranking",
                 final_reason_code="CANDIDATE")

            candidates.append({
                "timestamp": iso_utc(),
                "symbol": symbol,
                "direction": direction,
                "strategy_type": strategy,
                "entry_zone": params["entry_zone"],
                "entry": params["entry"],
                "stop_loss": params["stop_loss"],
                "target_1": params["target_1"],
                "target_2": params["target_2"],
                "risk_reward": params["risk_reward"],
                "tqs_score": tqs,
                "probability_pct": probability,
                "position_size_usdt": risk["position_size_usdt"],
                "leverage": risk["leverage"],
                "reasoning": build_reasoning(data, direction, strategy),
                "status": "ACTIVE",
                "mos": item["mos"],
                "liquidity_score": data.get("liquidity_score", 0.0),
                "momentum_score": data.get("momentum_score", 0.0),
                "momentum_direction": data.get("momentum_direction", None),
                "derivatives_score": data.get("derivatives_score", 0.0),
                "negative_news_detected": False,
                "macro_event_soon": bool(news.get("macro_event_soon")),
            })

        ranked = rank_setups(candidates, top_n=settings.OUTPUT_TOP_N)
        ranked_all = ranked
        # ---- V3 Phase 1 - Protection checks before publishing ----
        kill_reason = self._check_protection_limits()
        if kill_reason:
            logger.warning(f"Signal publishing blocked: {kill_reason}")
            for row in audit_rows:
                if row.get("final_status") == "CANDIDATE":
                    row.update(final_status="CANDIDATE_NOT_PUBLISHED",
                               final_reason=f"Publishing blocked: {kill_reason}",
                               final_reason_code="PROTECTION_BLOCKED")
            ranked_all = []
        published: list[dict[str, Any]] = []
        for signal in ranked_all:
            key = (signal["symbol"], signal["direction"])
            last_seen = self._recent_signals.get(key)
            if last_seen and now_utc() - last_seen < timedelta(minutes=10):
                # avoid alert spam for an identical setup
                mark(signal["symbol"], final_status="SUPPRESSED_DUPLICATE",
                     final_reason="Duplicate setup suppressed for 10 minutes",
                     final_reason_code="DUPLICATE_SUPPRESSED")
                continue
            self._recent_signals[key] = now_utc()
            stored = await crud.create_signal(signal)
            signal["signal_id"] = stored.get("signal_id", "")
            await self._auto_journal(signal)
            formatted = format_signal_json(signal)
            self.latest_signals.append(formatted)
            published.append(formatted)
            mark(signal["symbol"], published=True, final_status="PUBLISHED",
                 final_reason="Published as a ranked signal", final_reason_code="PUBLISHED",
                 signal_id=signal.get("signal_id"))
            await api_main.broadcast_signal(formatted)
            await self.cache.publish_signal(formatted)
            await self.alerts.notify_signal(formatted)
            if (self._execution_ready and self.execution is not None
                    and settings.EXECUTION_AUTO_ENTRY):
                try:
                    execution_result = await self.execution.execute_signal(signal)
                    logger.info(
                        f"Auto-entry {signal.get('symbol')} {signal.get('direction')}: "
                        f"{execution_result.get('status')} "
                        f"({execution_result.get('reason', execution_result.get('intent_id', ''))})"
                    )
                except Exception as exc:  # noqa: BLE001 - execution must not break scans
                    logger.error(f"Auto-entry failed for {signal.get('symbol')}: {exc}")
        for row in audit_rows:
            if row.get("final_status") == "CANDIDATE":
                row.update(final_status="CANDIDATE_NOT_PUBLISHED",
                           final_reason=f"Ranked outside the top {settings.OUTPUT_TOP_N}",
                           final_reason_code="RANKED_BELOW_TOP_N")
        self.latest_signals = self.latest_signals[-50:]
        self._recent_signals = {key: seen for key, seen in self._recent_signals.items()
                                if now_utc() - seen < timedelta(minutes=30)}

        market_state = {
            "high_impact_news_soon": bool(macro.get("high_impact_news_soon")),
            "macro_event_soon": bool(macro.get("macro_event_soon")),
            "current_spread_pct": max((float(item["data"].get("spread_pct", 0.0)) for item in shortlist),
                                      default=0.0),
        }
        paused, reason = check_circuit_breakers(self.account_data, self.active_signals, market_state)
        await self.cache.set_circuit_breaker(paused, reason)
        self.last_scan_at = now_utc()
        await self.cache.set_last_scan(iso_utc(self.last_scan_at))
        await self.cache.set_active_signals(
            [str(signal.get("signal_id")) for signal in self.latest_signals
             if signal.get("signal_id") and signal.get("status") == "ACTIVE"]
        )
        # Task 1: persist the full per-symbol audit + funnel summary. Failures are
        # non-fatal; the scan itself has already completed by this point.
        scan_timestamp = iso_utc(self.last_scan_at)
        for row in audit_rows:
            # Make every row self-contained so it can be exported as CSV/JSONL.
            row["scan_id"] = scan_id
            row["timestamp"] = scan_timestamp
        summary = summarize_audit(
            audit_rows, scan_id=scan_id, timestamp=scan_timestamp,
            published=len(published),
        )
        # Always-on radar: best 5 ideas right now, then lock each idea for its
        # holding window so a scalp does not vanish after two scans.
        try:
            # Build the full ranked pool (not just the visible top 5) so locked
            # ideas that slipped out of the top 5 still get fresh context/price.
            fresh = build_opportunities(
                snapshots, audit_rows,
                limit=max(len(audit_rows), int(settings.OUTPUT_TOP_N)),
            )
            prices = {
                symbol: float(data.get("current_price") or 0.0)
                for symbol, data in snapshots.items()
                if data.get("current_price")
            }
            locked, tracker_state = lock_ideas(
                fresh, load_state(), at=self.last_scan_at or now_utc(), prices=prices
            )
            summary["opportunities"] = locked
            save_state(tracker_state)
        except Exception as exc:  # noqa: BLE001 - never block a scan on the radar
            logger.warning(f"Opportunity radar failed: {exc}")
            summary["opportunities"] = []

        # Keep latest_signals in sync with the board so the overview endpoint
        # shows locked ideas even when no new signals pass all gates
        # (quiet-market fallback keeps the board non-empty).
        board_ideas = summary.get("opportunities", [])
        existing_symbols = {str(s.get("symbol", "")).upper() for s in self.latest_signals}
        for idea in board_ideas:
            sym = str(idea.get("symbol", "")).upper()
            if sym not in existing_symbols:
                self.latest_signals.append(dict(idea))
                existing_symbols.add(sym)
        self.latest_signals = self.latest_signals[-50:]

        # Store board ideas as signals so /api/signals/active returns them
        # even when no new signals pass all gates (quiet-market fallback).
        for idea in board_ideas:
            if not idea.get("signal_id"):
                try:
                    stored = await crud.create_signal(idea)
                    idea["signal_id"] = stored.get("signal_id", "")
                except Exception:  # noqa: BLE001 - never block a scan on signal persistence
                    logger.debug(f"Could not persist board idea {idea.get('symbol')}")
        try:
            await crud.save_scan_audit(scan_id, self.last_scan_at, summary, audit_rows)
        except Exception as exc:  # noqa: BLE001 - audit persistence must not stop scans
            logger.warning(f"Could not persist scan audit: {exc}")

        # Cross-reference audit rows with the opportunity board so the dashboard
        # can mark rejected-but-on-board symbols (V3 Phase 1 audit consistency).
        board_symbols = {str(o.get("symbol", "")).upper() for o in summary.get("opportunities", [])}
        for row in audit_rows:
            row["on_board"] = row.get("symbol", "").upper() in board_symbols

        write_audit_snapshot({
            "scan_id": scan_id,
            "timestamp": scan_timestamp,
            "summary": summary,
            "rows": audit_rows,
        })
        logger.info(f"Scan complete: {len(shortlist)} shortlisted -> {len(ranked_all)} signals "
                    f"(circuit breaker: {'PAUSED' if paused else 'clear'})")
        return published

    # ------------------------------------------------------------------ #
    # V3 Phase 1 - Protection & Regime Detection
    # ------------------------------------------------------------------ #
    def _check_protection_limits(self) -> str | None:
        """Return a block reason if any protection limit is breached, else None."""
        if self.kill_switch_enabled:
            return "Kill switch is enabled"
        if self._execution_ready and self.execution is not None:
            guard = self.execution.guard
            if guard.kill_switch:
                return "Execution kill switch is enabled"
            if guard.is_locked():
                return f"Execution safety lock active: {guard.lock_reason}"
        if self.consecutive_losses >= settings.MAX_CONSECUTIVE_LOSSES:
            return (f"Consecutive loss limit reached ({self.consecutive_losses} "
                    f">= {settings.MAX_CONSECUTIVE_LOSSES})")
        if self.daily_drawdown_pct <= settings.MAX_DAILY_DRAWDOWN_PCT:
            return (f"Daily drawdown limit reached ({self.daily_drawdown_pct:.2f}% "
                    f"<= {settings.MAX_DAILY_DRAWDOWN_PCT}%)")
        if self.weekly_drawdown_pct <= settings.MAX_WEEKLY_DRAWDOWN_PCT:
            return (f"Weekly drawdown limit reached ({self.weekly_drawdown_pct:.2f}% "
                    f"<= {settings.MAX_WEEKLY_DRAWDOWN_PCT}%)")
        return None

    def _detect_market_regime(self, snapshots: dict[str, Any]) -> str:
        """Detect market regime from BTC/ETH and overall breadth.

        Returns one of: bull, bear, sideways, high_vol, low_vol.
        If BTC data is unavailable, returns 'neutral' so all strategies remain
        eligible (avoids accidentally filtering out valid setups).
        """
        btc = snapshots.get("BTCUSDT", {})
        eth = snapshots.get("ETHUSDT", {})

        # If no BTC data, stay neutral - all strategies remain eligible.
        if not btc or float(btc.get("current_price", 0.0)) <= 0:
            return "neutral"

        btc_change = abs(float(btc.get("price_change_1m_pct", 0.0)))
        btc_atr_pct = float(btc.get("atr_1m_pct", 0.0) or 0.0)

        # High volatility regime
        if btc_atr_pct >= 1.0 or btc_change >= 1.0:
            return "high_vol"
        # Low volatility regime
        if btc_atr_pct <= 0.2 and btc_change <= 0.1:
            return "low_vol"

        # Direction from BTC + ETH alignment
        btc_dir = float(btc.get("price_change_1m_pct", 0.0))
        eth_dir = float(eth.get("price_change_1m_pct", 0.0))
        aligned_bullish = btc_dir > 0.1 and eth_dir > 0.1
        aligned_bearish = btc_dir < -0.1 and eth_dir < -0.1

        if aligned_bullish:
            return "bull"
        if aligned_bearish:
            return "bear"
        return "sideways"

    async def scan_loop(self) -> None:
        while self.status == "RUNNING":
            try:
                # Scan timeout: 180 seconds max, then skip to the next cycle.
                await asyncio.wait_for(self.scan_once(), timeout=180.0)
            except asyncio.TimeoutError:
                logger.error("Scan timed out after 180s - skipping this cycle")
                await crud.log_system("orchestrator", "WARN", "Scan timeout")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception(f"Scan failed: {exc}")
                await crud.log_system("orchestrator", "ERROR", f"Scan failed: {exc}")
            now = now_utc()
            wait = max(1.0, settings.SCAN_INTERVAL_SECONDS - now.second - now.microsecond / 1_000_000)
            await asyncio.sleep(wait)

    # ------------------------------------------------------------------ #
    # Phase 8 - outcome tracking & feedback
    # ------------------------------------------------------------------ #
    async def track_outcomes(self) -> None:
        signals = await crud.list_signal_history(hours=24, limit=500)
        for signal in signals:
            if signal.get("status") != "ACTIVE":
                continue
            symbol = signal.get("symbol")
            snapshot = self.state.snapshots.get(symbol)
            if not snapshot:
                continue
            started = to_datetime(signal.get("timestamp"))
            candles = [c for c in snapshot.get("candles_1m", [])
                       if to_datetime(c.get("time")) >= started]
            if not candles:
                continue

            # Build trade plan from stored signal
            trade_plan = {
                "entry_zone": signal.get("entry_zone") or {},
                "stop_loss": float(signal.get("stop_loss") or 0.0),
                "target_1": float(signal.get("target_1") or 0.0),
                "target_2": float(signal.get("target_2") or 0.0),
                "risk_reward": float(signal.get("risk_reward") or 0.0),
            }
            entry_zone = signal.get("entry_zone") or {}
            entry_price = None
            try:
                entry_low = float(entry_zone.get("min", 0.0))
                entry_high = float(entry_zone.get("max", 0.0))
                if entry_low and entry_high:
                    entry_price = (entry_low + entry_high) / 2.0
            except (TypeError, ValueError):
                entry_price = None

            engine = PaperExecutionEngine(
                symbol_data=snapshot,
                trade_plan=trade_plan,
                direction=signal.get("direction", "LONG"),
                position_size_usdt=float(signal.get("position_size_usdt") or 0.0),
                entry_price=entry_price,
            )
            result = engine.evaluate_candles()

            if result.status == "CLOSED" and result.exit_price is not None:
                await crud.update_signal_status(
                    str(signal["signal_id"]), "CLOSED", result.exit_reason or "UNKNOWN"
                )
                if result.entry_price and result.exit_price:
                    await crud.close_journal_for_signal(
                        str(signal["signal_id"]),
                        result.exit_price,
                        result.pnl_pct,
                    )
                logger.info(
                    f"{symbol}: {result.exit_reason or result.status} "
                    f"(entry={result.entry_price}, exit={result.exit_price}, "
                    f"pnl={result.pnl_pct}%)"
                )
                # ---- V3 Phase 1 - Consecutive loss & drawdown tracking ----
                if result.exit_reason == "SL_HIT":
                    self.consecutive_losses += 1
                elif result.exit_reason in (
                    "T1_HIT", "T2_HIT", "BE_BREAK_EVEN", "TRAILING_STOP_HIT"
                ):
                    self.consecutive_losses = 0  # reset on win or break-even
                # Update drawdown from journal P&L
                try:
                    journal = await crud.list_journal(limit=500)
                    today = now_utc().date()
                    week_ago = today - timedelta(days=7)
                    daily_pnls = [float(j.get("actual_pnl_pct") or 0.0)
                                  for j in journal
                                  if j.get("actual_pnl_pct") is not None
                                  and to_datetime(j.get("created_at")).date() == today]
                    weekly_pnls = [float(t.get("actual_pnl_pct") or 0.0)
                                   for t in journal
                                   if t.get("actual_pnl_pct") is not None
                                   and to_datetime(t.get("created_at")).date() >= week_ago]
                    self.daily_drawdown_pct = round(sum(daily_pnls), 4) if daily_pnls else 0.0
                    self.weekly_drawdown_pct = round(sum(weekly_pnls), 4) if weekly_pnls else 0.0
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"Could not update drawdown metrics: {exc}")

    # ------------------------------------------------------------------ #
    # V3 Phase 1 - Performance Analysis
    # ------------------------------------------------------------------ #
    async def get_performance_report(self, days: int = 7) -> dict[str, Any]:
        """Build a verified performance report from paper trade journal."""
        signals = await crud.list_signal_history(hours=days * 24, limit=5000)
        trades = []
        for s in signals:
            if s.get("status") == "CLOSED" and s.get("net_pnl_usdt") is not None:
                trades.append({
                    "symbol": s.get("symbol"),
                    "direction": s.get("direction"),
                    "strategy_type": s.get("strategy_type"),
                    "entry_price": s.get("entry_zone", {}).get("min")
                                   if s.get("entry_zone") else None,
                    "exit_price": s.get("exit_price"),
                    "stop_loss": s.get("stop_loss"),
                    "target_1": s.get("target_1"),
                    "target_2": s.get("target_2"),
                    "risk_reward": s.get("risk_reward"),
                    "position_size_usdt": s.get("position_size_usdt"),
                    "status": s.get("status"),
                    "exit_reason": s.get("outcome"),
                    "pnl_pct": s.get("pnl_pct"),
                    "net_pnl_usdt": s.get("net_pnl_usdt"),
                    "duration_minutes": s.get("duration_minutes"),
                    "timestamp": s.get("timestamp"),
                })
        return analyze_trades(trades, days)

    # ------------------------------------------------------------------ #
    # V3 Phase 3 - Backtesting Engine
    # ------------------------------------------------------------------ #
    async def run_backtest(self, symbol: str, days: int = 7) -> dict[str, Any]:
        """Run backtest on historical candle data.

        Args:
            symbol: Trading symbol (e.g. BTCUSDT)
            days: Number of days of historical data to test

        Returns:
            Backtest result dictionary with trades and metrics
        """
        from engine.backtest_engine import run_backtest as run_backtest_engine

        # Fetch historical 1m candles from Binance
        limit = days * 24 * 60  # 1m candles for the period
        try:
            candles = await self.rest.klines(symbol, "1m", limit=limit)
        except Exception as exc:
            logger.warning(f"Failed to fetch klines for {symbol}: {exc}")
            return {"error": f"Failed to fetch candles: {exc}"}

        if len(candles) < 300:
            return {
                "symbol": symbol,
                "market_type": "futures",
                "error": f"Insufficient candle data: {len(candles)} candles (need 300+)"
            }

        from backtester.grid import run_walk_forward

        cost_kwargs = {
            "fee_per_side_pct": settings.BACKTEST_FEE_PER_SIDE_PCT,
            "slippage_pct": settings.BACKTEST_SLIPPAGE_PCT,
            "funding_rate_8h_pct": settings.BACKTEST_FUNDING_RATE_8H_PCT,
            "risk_per_trade_pct": settings.RISK_PER_TRADE_PCT,
            "starting_balance": self.account_data.get(
                "total_balance", settings.ACCOUNT_BALANCE_USDT
            ),
            "max_leverage": settings.MAX_LEVERAGE,
        }

        # Run backtest with realistic cost model (fees + slippage + funding).
        result = run_backtest(
            symbol=symbol,
            candles_1m=candles,
            account_balance_usdt=self.account_data.get("total_balance", settings.ACCOUNT_BALANCE_USDT),
            risk_per_trade_pct=settings.RISK_PER_TRADE_PCT,
            max_leverage=settings.MAX_LEVERAGE,
            taker_fee_pct=settings.BACKTEST_FEE_PER_SIDE_PCT / 100.0,
            slippage_pct=settings.BACKTEST_SLIPPAGE_PCT / 100.0,
            funding_rate=settings.BACKTEST_FUNDING_RATE_8H_PCT / 100.0,
        )
        payload = asdict(result)
        # Out-of-sample + regime gates prevent in-sample overfitting.
        try:
            walk = run_walk_forward(
                candles,
                split_ratio=settings.BACKTEST_OOS_SPLIT,
                **cost_kwargs,
            )
            payload["validation"] = {
                "qualified": walk["qualified"],
                "reasons": walk["reasons"],
                "in_sample": walk["in_sample"],
                "out_of_sample": walk["out_of_sample"],
                "regimes": walk["regimes"],
                "oos_split": settings.BACKTEST_OOS_SPLIT,
                "cost_model": {
                    "fee_per_side_pct": settings.BACKTEST_FEE_PER_SIDE_PCT,
                    "slippage_pct": settings.BACKTEST_SLIPPAGE_PCT,
                    "funding_rate_8h_pct": settings.BACKTEST_FUNDING_RATE_8H_PCT,
                },
            }
        except Exception as exc:  # noqa: BLE001 - validation failure must not hide results
            payload["validation"] = {"qualified": False, "reasons": [str(exc)]}
        return payload

    # ------------------------------------------------------------------ #
    # V3 Phase 1 - Trailing Stop & Break-Even Evaluation Helpers
    # ------------------------------------------------------------------ #
    def _evaluate_first_touch(
        self, direction: str, entry: float, sl: float, t1: float, t2: float,
        candles: list[dict[str, Any]]
    ) -> tuple[str | None, float | None]:
        """Original first-touch evaluation (SL fills first in same candle)."""
        for candle in candles:
            candle_high = float(candle["high"])
            candle_low = float(candle["low"])
            if direction == "LONG":
                if candle_low <= sl:
                    return "SL_HIT", sl
                if candle_high >= t2:
                    return "T2_HIT", t2
                if candle_high >= t1:
                    return "T1_HIT", t1
            else:
                if candle_high >= sl:
                    return "SL_HIT", sl
                if candle_low <= t2:
                    return "T2_HIT", t2
                if candle_low <= t1:
                    return "T1_HIT", t1
        return None, None

    def _evaluate_trailing_stop(
        self, direction: str, entry: float, sl: float, t1: float, t2: float,
        candles: list[dict[str, Any]]
    ) -> tuple[str | None, float | None]:
        """Evaluate with break-even on T1 and trailing stop.

        Walk candles in order. After T1 is hit, SL moves to entry (break-even)
        and then trails with price to lock profits. T2 can still be hit.
        """
        buffer_pct = settings.TRAILING_STOP_BUFFER_PCT / 100.0
        step_pct = settings.TRAILING_STOP_STEP_PCT / 100.0
        current_sl = sl
        t1_hit = False

        for candle in candles:
            candle_high = float(candle["high"])
            candle_low = float(candle["low"])

            if direction == "LONG":
                if not t1_hit:
                    if candle_low <= sl:
                        return "SL_HIT", sl
                    if candle_high >= t1:
                        if settings.BREAK_EVEN_ON_T1:
                            current_sl = entry
                        t1_hit = True
                        if candle_high >= t2:
                            return "T2_HIT", t2
                        if candle_low <= current_sl:
                            return "BE_BREAK_EVEN", current_sl
                else:
                    if candle_high >= t2:
                        return "T2_HIT", t2
                    if candle_low <= current_sl:
                        if current_sl <= entry * (1 + 1e-9):
                            return "BE_BREAK_EVEN", current_sl
                        return "TRAILING_STOP_HIT", current_sl
                    potential_sl = candle_low * (1 - buffer_pct)
                    min_step = current_sl * (1 + step_pct)
                    if potential_sl > current_sl and potential_sl >= entry and potential_sl >= min_step:
                        current_sl = potential_sl

            else:  # SHORT
                if not t1_hit:
                    if candle_high >= sl:
                        return "SL_HIT", sl
                    if candle_low <= t1:
                        if settings.BREAK_EVEN_ON_T1:
                            current_sl = entry
                        t1_hit = True
                        if candle_low <= t2:
                            return "T2_HIT", t2
                        if candle_high >= current_sl:
                            return "BE_BREAK_EVEN", current_sl
                else:
                    if candle_low <= t2:
                        return "T2_HIT", t2
                    if candle_high >= current_sl:
                        if current_sl >= entry * (1 - 1e-9):
                            return "BE_BREAK_EVEN", current_sl
                        return "TRAILING_STOP_HIT", current_sl
                    potential_sl = candle_high * (1 + buffer_pct)
                    min_step = current_sl * (1 - step_pct)
                    if potential_sl < current_sl and potential_sl <= entry and potential_sl <= min_step:
                        current_sl = potential_sl

        return None, None

    async def outcome_loop(self) -> None:
        while self.status == "RUNNING":
            await asyncio.sleep(15 * 60)
            try:
                await self.track_outcomes()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(f"Outcome tracking failed: {exc}")

    async def daily_summary_loop(self) -> None:
        while self.status == "RUNNING":
            await asyncio.sleep(24 * 60 * 60)
            try:
                stats = await crud.performance_metrics(days=1)
                await self.alerts.send_email_summary(stats)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"Daily summary failed: {exc}")

    async def weekly_calibration_loop(self) -> None:
        """Produce an advisory calibration report every seven days (Phase 8)."""
        while self.status == "RUNNING":
            await asyncio.sleep(7 * 24 * 60 * 60)
            try:
                signals = await crud.list_signal_history(hours=7 * 24, limit=5000)
                journal = await crud.list_journal(limit=5000)
                report = build_calibration_report(signals, journal, days=7)
                await self.cache.set_calibration(report)
                await crud.log_system("calibration", "INFO", json.dumps(report, default=str))
                await self.alerts.send_email_summary(
                    report, subject=f"{settings.APP_NAME} - Weekly Calibration"
                )
                logger.info(
                    f"Weekly calibration: {report['decided_trades']} decided trades, "
                    f"win rate {report['win_rate_pct']}%"
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"Weekly calibration failed: {exc}")

    async def run_loops(self) -> None:
        """Run the background loops (call ``initialize`` first)."""
        self._tasks = [
            asyncio.create_task(self.scan_loop(), name="scanner"),
            asyncio.create_task(self.outcome_loop(), name="outcomes"),
            asyncio.create_task(self.daily_summary_loop(), name="daily-summary"),
            asyncio.create_task(self.weekly_calibration_loop(), name="weekly-calibration"),
        ]
        await asyncio.gather(*self._tasks)

    async def run_forever(self) -> None:
        await self.initialize()
        await self.run_loops()

    # ------------------------------------------------------------------ #
    # V3 Phase 1 - Kill Switch Control
    # ------------------------------------------------------------------ #
    def get_kill_switch_status(self) -> dict[str, Any]:
        """Return current kill switch state and protection metrics."""
        execution_status: dict[str, Any] = {"enabled": False}
        if self.execution is not None:
            execution_status = self.execution.status()
            guard = self.execution.guard
            if guard.kill_switch:
                self.kill_switch_enabled = True
        block_reason = self._check_protection_limits() or ""
        return {
            "kill_switch_enabled": self.kill_switch_enabled,
            "consecutive_losses": self.consecutive_losses,
            "max_consecutive_losses": settings.MAX_CONSECUTIVE_LOSSES,
            "daily_drawdown_pct": self.daily_drawdown_pct,
            "max_daily_drawdown_pct": settings.MAX_DAILY_DRAWDOWN_PCT,
            "weekly_drawdown_pct": self.weekly_drawdown_pct,
            "max_weekly_drawdown_pct": settings.MAX_WEEKLY_DRAWDOWN_PCT,
            "market_regime": self.market_regime,
            "protection_blocked": bool(block_reason),
            "block_reason": block_reason,
            "execution": execution_status,
        }

    async def set_kill_switch(self, enabled: bool) -> dict[str, Any]:
        """Enable or disable the kill switch at runtime.

        When live/testnet execution is active, enabling the kill switch cancels
        every open order, flattens positions and activates the persistent 24h
        safety lock.  Disabling it clears only the switch flag; the 24h lock
        remains in force until it expires (or an operator clears it directly).
        """
        self.kill_switch_enabled = bool(enabled)
        execution_result: dict[str, Any] | None = None
        if self.execution is not None and self.execution.enabled:
            if enabled:
                execution_result = await self.execution.trigger_kill_switch(
                    "Manual kill switch via API"
                )
            else:
                self.execution.clear_kill_switch()
                execution_result = {
                    "status": "CLEARED_FLAG_ONLY",
                    "locked": self.execution.guard.is_locked(),
                    "locked_until": self.execution.guard.locked_until_iso(),
                }
        return {
            "kill_switch_enabled": self.kill_switch_enabled,
            "message": f"Kill switch {'enabled' if enabled else 'disabled'}",
            "execution": execution_result,
        }

    async def shutdown(self) -> None:
        self.status = "STOPPED"
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        if self.execution is not None:
            try:
                await self.execution.stop()
            except Exception as exc:  # noqa: BLE001 - shutdown must continue
                logger.warning(f"Execution shutdown failed: {exc}")
        if self.ws:
            await self.ws.stop()
        await asyncio.gather(self.rest.close(), self.news.close(), self.alerts.close(), self.cache.close())
        logger.info("Agent shut down cleanly")


async def _main(once: bool, no_ws: bool, with_api: bool) -> None:
    from config.settings import validate_startup_config

    config_errors = validate_startup_config(settings)
    if config_errors:
        raise RuntimeError("Startup configuration validation failed: " + "; ".join(config_errors))

    # A single scan works from the REST seed; opening 300+ streams just to exit is wasteful.
    agent = TradingAgent(no_ws=no_ws or once)
    server = None
    server_task: asyncio.Task[Any] | None = None
    try:
        if once:
            await agent.initialize()
            await agent.scan_once()
        elif with_api:
            # Single-process mode: the dashboard reads the live MarketState directly,
            # so no Redis is needed. Ideal for local development without Docker.
            await agent.initialize()
            import uvicorn

            config = uvicorn.Config(
                api_main.app, host=settings.API_HOST, port=settings.API_PORT,
                log_level=settings.LOG_LEVEL.lower(),
            )
            server = uvicorn.Server(config)
            server_task = asyncio.create_task(server.serve(), name="api")
            for _ in range(100):
                if server.started:
                    break
                await asyncio.sleep(0.1)
            logger.info(
                f"Dashboard API ready on http://{settings.API_HOST}:{settings.API_PORT} "
                "(in-process runtime, Redis optional)"
            )
            await agent.run_loops()
        else:
            await agent.run_forever()
    finally:
        if server is not None:
            server.should_exit = True
        if server_task is not None:
            await asyncio.gather(server_task, return_exceptions=True)
        await agent.shutdown()


def main() -> None:
    parser = argparse.ArgumentParser(description="Crypto Scalping AI Agent (manual execution)")
    parser.add_argument("--once", action="store_true", help="seed state, run one scan, then exit")
    parser.add_argument("--no-ws", action="store_true", help="disable WebSocket ingestion")
    parser.add_argument("--with-api", action="store_true",
                        help="also serve the dashboard API on API_HOST:API_PORT (no Redis needed)")
    args = parser.parse_args()
    try:
        asyncio.run(_main(args.once, args.no_ws, args.with_api))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
