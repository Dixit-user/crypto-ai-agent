"""Dashboard payload formatting - the exact signal JSON contract."""
from __future__ import annotations

from typing import Any

from utils.helpers import iso_utc, to_datetime


def _timestamp(value: Any) -> str:
    try:
        return iso_utc(to_datetime(value))
    except (TypeError, ValueError):
        return str(value)


def format_signal_json(signal: dict[str, Any]) -> dict[str, Any]:
    """Shape a stored signal into the documented output structure."""
    entry = signal.get("entry_zone", {})
    rr = signal.get("risk_reward", 0.0)
    return {
        "signal_id": str(signal.get("signal_id", "")),
        "timestamp": _timestamp(signal.get("timestamp", iso_utc())),
        "symbol": signal.get("symbol"),
        "direction": signal.get("direction"),
        "strategy_type": signal.get("strategy_type"),
        "entry_zone": {
            "min": float(entry.get("min", signal.get("entry_zone_min", 0.0))),
            "max": float(entry.get("max", signal.get("entry_zone_max", 0.0))),
        },
        "stop_loss": float(signal.get("stop_loss", 0.0)),
        "target_1": float(signal.get("target_1", 0.0)),
        "target_2": float(signal.get("target_2", 0.0)),
        "risk_reward": f"1:{float(rr):.2f}",
        "tqs_score": int(signal.get("tqs_score", 0)),
        "probability_pct": int(signal.get("probability_pct", 0)),
        "position_size_usdt": float(signal.get("position_size_usdt", 0.0) or 0.0),
        "leverage": float(signal.get("leverage", 0.0) or 0.0),
        "reasoning": signal.get("reasoning", ""),
        "status": signal.get("status", "ACTIVE"),
        "mos": signal.get("mos"),
    }


def build_dashboard_payload(signals: list[dict[str, Any]], overview: dict[str, Any]) -> dict[str, Any]:
    return {
        "generated_at": iso_utc(),
        "overview": overview,
        "signals": [format_signal_json(signal) for signal in signals],
    }


__all__ = ["format_signal_json", "build_dashboard_payload"]
