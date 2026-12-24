"""Binance USDT-M Futures WebSocket ingestion (24/7 background task)."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

import websockets

from config import constants as C
from config.settings import settings
from utils.logger import logger

StreamHandler = Callable[[str, dict[str, Any], str], Awaitable[None]]
SYMBOLS_PER_CONNECTION = 30


class BinanceWebSocketManager:
    """Stable Binance Futures WebSocket ingestion with auto-reconnect."""

    def __init__(self, symbols: list[str], on_kline: StreamHandler, on_agg_trade: StreamHandler,
                 on_depth: StreamHandler, on_mark_price: StreamHandler,
                 on_ticker_arr: StreamHandler | None = None,
                 on_force_order: StreamHandler | None = None,
                 config: Any = settings,
                 alerts: Any | None = None) -> None:
        self.symbols = [symbol.lower() for symbol in symbols]
        self.on_kline = on_kline
        self.on_agg_trade = on_agg_trade
        self.on_depth = on_depth
        self.on_mark_price = on_mark_price
        self.on_ticker_arr = on_ticker_arr
        self.on_force_order = on_force_order
        self.config = config
        self.alerts = alerts
        self.base_url = ("wss://stream.binancefuture.com" if config.BINANCE_TESTNET
                         else "wss://fstream.binance.com")
        self.running = False
        self._tasks: list[asyncio.Task[Any]] = []
        self._connection_errors = 0
        self._max_errors = 50
        self.hosts = (
            (self.base_url,)
            if config.BINANCE_TESTNET
            else (
                "wss://fstream.binance.com",
                "wss://stream.binancefuture.com",
            )
        )

    def _stream_names(self, symbols: list[str]) -> list[str]:
        names: list[str] = []
        for symbol in symbols:
            for template in C.STREAM_TEMPLATES.values():
                if "{symbol}" in template:
                    names.append(template.format(symbol=symbol))
        for template in C.STREAM_TEMPLATES.values():
            if "{symbol}" not in template:
                if template not in names:
                    names.append(template)
        return names

    async def start(self) -> None:
        if self.running:
            return
        self.running = True
        chunks = [self.symbols[i:i + SYMBOLS_PER_CONNECTION]
                  for i in range(0, len(self.symbols), SYMBOLS_PER_CONNECTION)]
        if not chunks:
            logger.warning("No symbols supplied to WebSocket manager")
            return
        logger.info(f"Starting {len(chunks)} WebSocket connection(s) for {len(self.symbols)} symbols")
        self._tasks = [asyncio.create_task(self._connection_loop(chunk), name=f"ws-{index}")
                       for index, chunk in enumerate(chunks)]

    async def stop(self) -> None:
        self.running = False
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        logger.info("WebSocket manager stopped")

    async def _connection_loop(self, symbols: list[str]) -> None:
        bars = self._stream_names(symbols)
        backoff = 1
        max_backoff = 60
        host_index = 0

        while self.running:
            host = self.hosts[host_index]
            url = f"{host}/stream?streams={'/'.join(bars)}"
            try:
                async with websockets.connect(
                    url,
                    ping_interval=20,
                    ping_timeout=60,
                    close_timeout=10,
                    open_timeout=30,
                    max_size=2**22,
                ) as socket:
                    logger.info(f"WebSocket connected via {host} ({len(bars)} streams)")
                    backoff = 1
                    self._connection_errors = 0
                    await self._consume(socket)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._connection_errors += 1
                logger.warning(f"WebSocket disconnected ({exc}); reconnecting in {backoff}s")
                if self.alerts is not None:
                    try:
                        await self.alerts.notify_websocket_disconnect(
                            host, exc, self._connection_errors
                        )
                    except Exception as alert_exc:  # noqa: BLE001 - alerting must not stop WS recovery
                        logger.debug(f"WebSocket disconnect alert failed: {alert_exc}")
                host_index = (host_index + 1) % len(self.hosts)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, max_backoff)

    async def _consume(self, socket: Any) -> None:
        async for raw in socket:
            if not self.running:
                break
            try:
                message = json.loads(raw)
                stream = message.get("stream", "")
                data = message.get("data", message)
                symbol = stream.split("@")[0].upper()
                if "@kline_" in stream:
                    interval = stream.split("@kline_")[1]
                    await self.on_kline(symbol, data, interval)
                elif "@aggTrade" in stream:
                    await self.on_agg_trade(symbol, data)
                elif "@depth20" in stream:
                    await self.on_depth(symbol, data)
                elif "@markPrice" in stream:
                    await self.on_mark_price(symbol, data)
                elif stream == "!ticker@arr" and self.on_ticker_arr:
                    await self.on_ticker_arr("!ticker@arr", data, "ticker_arr")
                elif stream == "!forceOrder@arr" and self.on_force_order:
                    await self.on_force_order("!forceOrder@arr", data, "force_order")
            except Exception as exc:
                logger.debug(f"Bad WebSocket message: {exc}")


__all__ = ["BinanceWebSocketManager"]