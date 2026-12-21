"""Command line entry point: python -m backtester --symbols ETHUSDT BTCUSDT."""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import time
from pathlib import Path

from backtester.apply import apply_candidate
from backtester.binance import fetch_klines
from backtester.grid import run_grid
from backtester.validate import qualify


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbols", nargs="+", default=["ETHUSDT", "BTCUSDT"])
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--apply", action="store_true", help="Apply only if the best candidate qualifies")
    parser.add_argument("--output", default="reports/backtester/results.json")
    args = parser.parse_args()

    if args.days < 30 or args.days > 90:
        raise SystemExit("--days must be between 30 and 90")

    symbol_results: list[dict] = []
    qualified_candidates: list[dict] = []

    for symbol in args.symbols:
        candles = asyncio.run(fetch_klines(symbol, args.days, "1m"))
        if len(candles) < 300:
            symbol_results.append({
                "symbol": symbol,
                "candles": len(candles),
                "error": "Not enough 1-minute candles",
            })
            continue
        results = run_grid(candles)
        best = results[0]
        qualified, reasons = qualify(best)
        row = {
            "symbol": symbol,
            "candles": len(candles),
            "best": best,
            "qualified": qualified,
            "reasons": reasons,
            "results": results,
        }
        symbol_results.append(row)
        if qualified:
            qualified_candidates.append({**best, "symbol": symbol})

    output = {
        "generated_at": int(time.time()),
        "days": args.days,
        "symbols": symbol_results,
        "qualified_candidates": qualified_candidates,
    }

    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(output, indent=2), encoding="utf-8")

    csv_path = path.with_suffix(".csv")
    fieldnames = [
        "symbol", "min_rvol", "atr_1m_max_pct", "atr_stop_multiplier",
        "total_trades", "win_rate_pct", "profit_factor", "max_drawdown_pct",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in symbol_results:
            if "best" in row:
                writer.writerow({"symbol": row["symbol"], **row["best"]})

    applied: list[str] = []
    if args.apply:
        if qualified_candidates:
            qualified_candidates.sort(
                key=lambda row: (
                    float(row["profit_factor"]),
                    float(row["win_rate_pct"]),
                    -float(row["max_drawdown_pct"]),
                ),
                reverse=True,
            )
            applied = apply_candidate(qualified_candidates[0])
            output["applied"] = applied
            output["applied_candidate"] = qualified_candidates[0]
            path.write_text(json.dumps(output, indent=2), encoding="utf-8")
        else:
            output["applied"] = []
            output["application_reason"] = "No candidate passed the qualification gate"
            path.write_text(json.dumps(output, indent=2), encoding="utf-8")

    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
