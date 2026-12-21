"""Binance historical 1-minute futures data loader."""
from __future__ import annotations

import asyncio
import time
from typing import Any

import aiohttp


BASE_URL = "https://fapi.binance.com"


async def fetch_klines(
    symbol: str,
    days: int,
    interval: str = "1m",
) -> list[dict[str, Any]]:
    if days < 30 or days > 90:
        raise ValueError("Backtest window must be between 30 and 90 days")

    limit = 1500
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - days * 24 * 60 * 60 * 1000
    candles: list[dict[str, Any]] = []

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
        while start_ms < end_ms:
            params = {
                "symbol": symbol,
                "interval": interval,
                "startTime": start_ms,
                "endTime": end_ms,
                "limit": limit,
            }
            async with session.get(f"{BASE_URL}/fapi/v1/klines", params=params) as response:
                response.raise_for_status()
                rows = await response.json()
            if not rows:
                break

            for row in rows:
                candles.append({
                    "time": int(row[0]),
                    "open": float(row[1]),
                    "high": float(row[2]),
                    "low": float(row[3]),
                    "close": float(row[4]),
                    "volume": float(row[5]),
                    "quote_volume": float(row[7]),
                    "trades_count": int(row[8]),
                })

            step_ms = 60_000 if interval == "1m" else 300_000
            next_start = int(rows[-1][0]) + step_ms
            if next_start <= start_ms:
                break
            start_ms = next_start
            await asyncio.sleep(0.05)

    unique = {int(candle["time"]): candle for candle in candles}
    return [unique[key] for key in sorted(unique)]
