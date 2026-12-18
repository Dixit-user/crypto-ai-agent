"""Connect to Binance for a few seconds and report stream message counts."""
from __future__ import annotations

import asyncio

from data.binance_ws import BinanceWebSocketManager

COUNTS = {"kline": 0, "agg_trade": 0, "depth": 0, "mark_price": 0}


async def _kline(symbol, payload):
    COUNTS["kline"] += 1


async def _agg_trade(symbol, payload):
    COUNTS["agg_trade"] += 1


async def _depth(symbol, payload):
    COUNTS["depth"] += 1


async def _mark_price(symbol, payload):
    COUNTS["mark_price"] += 1


async def main() -> None:
    manager = BinanceWebSocketManager(
        ["BTCUSDT"], _kline, _agg_trade, _depth, _mark_price
    )
    await manager.start()
    await asyncio.sleep(8)
    await manager.stop()
    print(COUNTS)


if __name__ == "__main__":
    asyncio.run(main())
