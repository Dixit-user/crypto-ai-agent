"""Print why the first N symbols pass/fail the liquidity filter (live Binance)."""
from __future__ import annotations

import asyncio

from data.binance_rest import BinanceREST
from data.data_sync import MarketState
from filters.liquidity import check_liquidity


async def main() -> None:
    rest = BinanceREST()
    info = await rest.exchange_info()
    symbols = list(info)[:10]
    states = await rest.seed_universe(symbols)
    for symbol, state in states.items():
        market = MarketState()
        market.seed_symbol(symbol, state)
        snapshot = market.snapshots[symbol]
        verdict = check_liquidity(snapshot)
        print(
            symbol,
            verdict if isinstance(verdict[1], str) else f"PASS score={verdict[1]:.1f}",
            "vol=", round(float(snapshot.get("quote_volume_24h", 0.0))),
            "bid=", snapshot.get("best_bid"),
            "ask=", snapshot.get("best_ask"),
            "levels=", len(snapshot.get("order_book", {}).get("bids", [])),
        )
    await rest.close()


if __name__ == "__main__":
    asyncio.run(main())
