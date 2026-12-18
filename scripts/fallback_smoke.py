"""Exercise the REST fallback that keeps candles/taker flow fresh without kline WS."""
from __future__ import annotations

import asyncio
import os
import time

os.environ.setdefault("MAX_SYMBOLS", "10")
os.environ.setdefault("NEWS_CHECK_ENABLED", "false")

from main import TradingAgent  # noqa: E402


async def main() -> None:
    agent = TradingAgent(no_ws=True)
    await agent.initialize()
    agent._last_rest_refresh = 0.0  # force the fallback on this pass
    started = time.monotonic()
    await agent._ensure_fresh_market_data()
    print(f"fallback took {time.monotonic() - started:.1f}s")
    for symbol, snapshot in agent.state.snapshots.items():
        candles = snapshot.get("candles_1m") or []
        print(
            symbol,
            "price=", snapshot.get("current_price"),
            "candles=", len(candles),
            "last=", time.strftime("%H:%M", time.gmtime(candles[-1]["time"] / 1000)) if candles else "-",
            "taker=", round(float(snapshot.get("taker_ratio", 0.0)), 3),
            "cvd_slope=", round(float(snapshot.get("cvd_slope", 0.0)), 3),
            "spread=", round(float(snapshot.get("spread_pct", 0.0)), 4),
            "depth=", len((snapshot.get("order_book") or {}).get("bids", [])),
        )
    signals = await agent.scan_once()
    print("signals:", len(signals))
    await agent.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
