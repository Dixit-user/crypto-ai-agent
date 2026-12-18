"""Offline/online parameter backtester for Binance USDT-M futures.

Example:
  python scripts/backtester.py --symbol ETHUSDT --days 90
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import itertools
import json
import time
from pathlib import Path
from typing import Iterable
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import aiohttp

from analysis.indicators import adx, ema, macd, rsi
from utils.helpers import aggregate_candles


BASE_URL = "https://fapi.binance.com"


async def fetch_klines(symbol: str, days: int, interval: str = "1m") -> list[dict]:
    limit = 1500
    end = int(time.time() * 1000)
    start = end - days * 24 * 60 * 60 * 1000
    candles: list[dict] = []
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
        while start < end:
            params = {
                "symbol": symbol,
                "interval": interval,
                "startTime": start,
                "endTime": end,
                "limit": limit,
            }
            async with session.get(f"{BASE_URL}/fapi/v1/klines", params=params) as response:
                response.raise_for_status()
                rows = await response.json()
            if not rows:
                break
            batch = [
                {
                    "time": int(row[0]),
                    "open": float(row[1]),
                    "high": float(row[2]),
                    "low": float(row[3]),
                    "close": float(row[4]),
                    "volume": float(row[5]),
                }
                for row in rows
            ]
            candles.extend(batch)
            next_start = int(rows[-1][0]) + (
                60_000 if interval == "1m" else 300_000
            )
            if next_start <= start:
                break
            start = next_start
            await asyncio.sleep(0.05)
    unique = {int(c["time"]): c for c in candles}
    return [unique[key] for key in sorted(unique)]


def atr(candles: list[dict], period: int = 14) -> float:
    if len(candles) < period + 1:
        return 0.0
    trs = []
    for previous, current in zip(candles, candles[1:]):
        trs.append(max(
            float(current["high"]) - float(current["low"]),
            abs(float(current["high"]) - float(previous["close"])),
            abs(float(current["low"]) - float(previous["close"])),
        ))
    recent = trs[-period:]
    return sum(recent) / len(recent)


def nearest_levels(candles: list[dict], price: float) -> tuple[float, float]:
    window = candles[-240:]
    resistance = min(
        (float(c["high"]) for c in window if float(c["high"]) > price),
        default=0.0,
    )
    support = max(
        (float(c["low"]) for c in window if float(c["low"]) < price),
        default=0.0,
    )
    return support, resistance


def simulate(
    candles: list[dict],
    *,
    rsi_long_low: float,
    rsi_long_high: float,
    rsi_short_low: float,
    rsi_short_high: float,
    atr_multiplier: float,
) -> dict:
    balance = 10_000.0
    peak = balance
    max_drawdown = 0.0
    trades: list[dict] = []

    for index in range(260, len(candles) - 1):
        history = candles[max(0, index - 260):index + 1]
        closes = [float(c["close"]) for c in history]
        price = closes[-1]
        rsi_value = rsi(history, 14)
        macd_line, macd_signal, macd_hist = macd(closes)
        trend = ema(closes, 9) - ema(closes, 21)
        adx_value, plus_di, minus_di = adx(history, 14)
        atr_15m = atr(aggregate_candles(history, 15), 14)
        if atr_15m <= 0:
            continue

        if trend > 0 and rsi_long_low <= rsi_value <= rsi_long_high and macd_hist > 0:
            direction = "LONG"
            stop = price - atr_multiplier * atr_15m
        elif trend < 0 and rsi_short_low <= rsi_value <= rsi_short_high and macd_hist < 0:
            direction = "SHORT"
            stop = price + atr_multiplier * atr_15m
        else:
            continue

        support, resistance = nearest_levels(history, price)
        target = resistance if direction == "LONG" else support
        risk = abs(price - stop)
        reward = abs(target - price) if target > 0 else 0.0
        if risk <= 0 or reward / risk < 2.0:
            continue

        next_candle = candles[index + 1]
        entry = float(next_candle["open"])
        position_size = balance * 0.01 / max(abs(entry - stop), 0.000001)
        exit_price = 0.0
        outcome = "LOSS"
        holding = 0
        for future in candles[index + 1:index + 721]:
            holding += 1
            high = float(future["high"])
            low = float(future["low"])
            if direction == "LONG":
                if low <= stop:
                    exit_price = stop
                    break
                if high >= target:
                    exit_price = target
                    outcome = "WIN"
                    break
            else:
                if high >= stop:
                    exit_price = stop
                    break
                if low <= target:
                    exit_price = target
                    outcome = "WIN"
                    break
        if exit_price <= 0:
            continue
        pnl = (
            (exit_price - entry) * position_size
            if direction == "LONG"
            else (entry - exit_price) * position_size
        )
        pnl -= abs(position_size * entry) * 0.001
        balance += pnl
        peak = max(peak, balance)
        max_drawdown = max(max_drawdown, (peak - balance) / peak * 100.0)
        trades.append({
            "direction": direction,
            "outcome": outcome,
            "pnl": pnl,
            "r_multiple": pnl / max(balance * 0.01, 0.000001),
            "holding_minutes": holding,
        })

    wins = sum(trade["outcome"] == "WIN" for trade in trades)
    losses = len(trades) - wins
    gross_profit = sum(trade["pnl"] for trade in trades if trade["pnl"] > 0)
    gross_loss = -sum(trade["pnl"] for trade in trades if trade["pnl"] < 0)
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else (999.0 if gross_profit > 0 else 0.0)
    return {
        "total_trades": len(trades),
        "wins": wins,
        "losses": losses,
        "win_rate_pct": round(wins / len(trades) * 100.0, 2) if trades else 0.0,
        "profit_factor": round(profit_factor, 3),
        "max_drawdown_pct": round(max_drawdown, 2),
        "ending_balance": round(balance, 2),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", default="ETHUSDT")
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--output", default="reports/backtest_grid.json")
    args = parser.parse_args()

    candles = asyncio.run(fetch_klines(args.symbol, args.days, "1m"))
    if len(candles) < 300:
        raise SystemExit("Not enough 1-minute candles fetched")

    results = []
    rsi_zones = (
        (40.0, 50.0, 50.0, 60.0),
        (42.0, 52.0, 48.0, 58.0),
        (38.0, 48.0, 52.0, 62.0),
    )
    for rsi_long_low, rsi_long_high, rsi_short_low, rsi_short_high in rsi_zones:
        for atr_multiplier in (1.25, 1.5, 1.75):
            metrics = simulate(
                candles,
                rsi_long_low=rsi_long_low,
                rsi_long_high=rsi_long_high,
                rsi_short_low=rsi_short_low,
                rsi_short_high=rsi_short_high,
                atr_multiplier=atr_multiplier,
            )
            results.append({
                "rsi_long_low": rsi_long_low,
                "rsi_long_high": rsi_long_high,
                "rsi_short_low": rsi_short_low,
                "rsi_short_high": rsi_short_high,
                "atr_multiplier": atr_multiplier,
                **metrics,
            })
    results.sort(
        key=lambda row: (
            row["profit_factor"] >= 1.5,
            row["win_rate_pct"] >= 55.0,
            row["profit_factor"],
            row["win_rate_pct"],
        ),
        reverse=True,
    )
    output = {
        "symbol": args.symbol,
        "days": args.days,
        "candles": len(candles),
        "generated_at": int(time.time()),
        "best": results[0],
        "qualified": [
            row for row in results
            if row["profit_factor"] > 1.5 and row["win_rate_pct"] > 55.0
        ],
        "results": results,
    }
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(output, indent=2), encoding="utf-8")
    with path.with_suffix(".csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(results[0].keys()))
        writer.writeheader()
        writer.writerows(results)
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
