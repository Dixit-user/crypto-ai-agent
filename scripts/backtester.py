"""Compatibility wrapper for the unified backtester.

Prefer ``python -m backtester --symbols BTCUSDT ETHUSDT --days 90``.  The old
``--symbol`` flag is still accepted and translated.  All simulation, realistic
cost deductions (fees, slippage, funding), out-of-sample/regime validation and
qualification gates live in the ``backtester`` package.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backtester.__main__ import main as backtester_main  # noqa: E402


def main() -> None:
    args: list[str] = []
    iterator = iter(sys.argv[1:])
    for arg in iterator:
        if arg == "--symbol":
            args.append("--symbols")
            try:
                args.append(next(iterator))
            except StopIteration:
                pass
        else:
            args.append(arg)
    original = sys.argv
    sys.argv = [original[0], *args]
    try:
        backtester_main()
    finally:
        sys.argv = original


if __name__ == "__main__":
    main()
