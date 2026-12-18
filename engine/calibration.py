"""Phase 8 - weekly calibration report.

The report deliberately stays advisory: it summarises realised outcomes and
suggests threshold changes, but never mutates live thresholds on its own.
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Sequence

from config import constants as C
from utils.helpers import iso_utc

WIN_OUTCOMES = {"T1_HIT", "T2_HIT"}
LOSS_OUTCOMES = {"SL_HIT"}
CLOSED_OUTCOMES = WIN_OUTCOMES | LOSS_OUTCOMES


def _rate(count: int, total: int) -> float:
    return round(count / total * 100.0, 2) if total else 0.0


def build_calibration_report(signals: Sequence[dict[str, Any]],
                             journal_entries: Sequence[dict[str, Any]] | None = None,
                             days: int = 7) -> dict[str, Any]:
    """Summarise the last ``days`` of signals and return advisory overrides."""
    closed = [signal for signal in signals if signal.get("outcome") in CLOSED_OUTCOMES]
    outcomes = Counter(str(signal.get("outcome") or "UNKNOWN") for signal in closed)
    decided = [signal for signal in closed if signal.get("outcome") in CLOSED_OUTCOMES]
    wins = [signal for signal in decided if signal.get("outcome") in WIN_OUTCOMES]
    losses = [signal for signal in decided if signal.get("outcome") in LOSS_OUTCOMES]
    expired = outcomes.get("EXPIRED", 0)

    by_strategy: dict[str, dict[str, Any]] = {}
    for strategy in sorted({str(signal.get("strategy_type") or "Unknown") for signal in decided}):
        subset = [signal for signal in decided if (signal.get("strategy_type") or "Unknown") == strategy]
        subset_wins = [signal for signal in subset if signal.get("outcome") in WIN_OUTCOMES]
        by_strategy[strategy] = {
            "trades": len(subset),
            "wins": len(subset_wins),
            "win_rate_pct": _rate(len(subset_wins), len(subset)),
        }

    journal = list(journal_entries or [])
    pnls = [float(item.get("actual_pnl_pct") or 0.0) for item in journal
            if item.get("actual_pnl_pct") is not None]
    gross_profit = sum(pnl for pnl in pnls if pnl > 0)
    gross_loss = abs(sum(pnl for pnl in pnls if pnl < 0))
    profit_factor = round(gross_profit / gross_loss, 2) if gross_loss else (round(gross_profit, 2) if gross_profit else 0.0)

    win_rate = _rate(len(wins), len(decided))
    recommendations: list[str] = []
    suggested: dict[str, float] = {}

    if len(decided) < 20:
        recommendations.append(
            f"Only {len(decided)} decided trades in the window; keep current thresholds until 20+."
        )
    else:
        if win_rate < 45.0:
            suggested["MOS_THRESHOLD"] = min(C.MOS_THRESHOLD + 5, 90.0)
            suggested["TQS_THRESHOLD"] = min(C.TQS_THRESHOLD + 5, 90.0)
            recommendations.append(
                f"Win rate {win_rate:.1f}% is below 45%; raise MOS/TQS by 5 and re-test for a week."
            )
        elif win_rate > 60.0:
            recommendations.append(
                f"Win rate {win_rate:.1f}% is healthy; hold thresholds and collect a larger sample."
            )
        if expired / max(len(decided) + expired, 1) > 0.30:
            recommendations.append(
                "More than 30% of setups expired; targets may be too far for the 5-15 minute horizon."
            )
        if losses and len(losses) / len(decided) > 0.55:
            recommendations.append(
                "Stop-outs dominate; widen the ATR stop buffer or require a stronger structure score."
            )
        weak = [name for name, stats in by_strategy.items()
                if stats["trades"] >= 10 and stats["win_rate_pct"] < 35.0]
        if weak:
            recommendations.append(
                f"Pause or recalibrate weak strategy legs: {', '.join(weak)}."
            )
        if profit_factor and profit_factor < 1.0:
            recommendations.append(
                "Profit factor is below 1.0; reduce risk per trade until the edge is restored."
            )

    if not recommendations:
        recommendations.append("No closed trades yet; keep the current configuration.")

    return {
        "generated_at": iso_utc(),
        "period_days": days,
        "signals_generated": len(signals),
        "decided_trades": len(decided),
        "wins": len(wins),
        "losses": len(losses),
        "expired": expired,
        "win_rate_pct": win_rate,
        "profit_factor": profit_factor,
        "total_pnl_pct": round(sum(pnls), 3),
        "journal_entries": len(journal),
        "outcomes": dict(outcomes),
        "by_strategy": by_strategy,
        "suggested_thresholds": suggested,
        "recommendations": recommendations,
    }


__all__ = ["build_calibration_report"]
