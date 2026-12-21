"""Phase 2 orchestrator: four filters + MOS aggregation + shortlisting.

Task 1 (audit): this module produces a per-symbol audit row for every symbol
in the universe. The decision order is unchanged (liquidity -> volatility ->
derivatives -> structure -> MOS) and the audit only observes the outcome; the
liquidity floor itself is environment-tunable (see ``config.settings``).
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from analysis.indicators import atr
from config import constants as C
from config.settings import settings
from data.types import SymbolData
from filters.derivatives import check_derivatives
from filters.liquidity import check_liquidity
from filters.market_structure import check_market_structure
from filters.volatility import check_volatility
from utils.helpers import age_ms, iso_utc, pct_change, safe_div
from utils.logger import logger

_ROOT = Path(__file__).resolve().parent.parent

# Legacy scanner report (consumed by /api/market/scanner and ScannerPanel).
# Kept for backwards compatibility while the richer Task 1 audit lives in
# ``scan_audits`` / /api/audit.
REPORT_PATH = _ROOT / "reports" / "scan_report.json"
AUDIT_PATH = _ROOT / "reports" / "scan_audit_latest.json"

_last_report: dict[str, Any] = {}

_PASSED_STATUSES = {"PASSED_SCANNER", "SHORTLISTED", "PASSED_SCANNER_NOT_IN_TOP_N"}


def thresholds_snapshot() -> dict[str, Any]:
    """Thresholds in force for this scan (informational; no tuning happens here)."""
    def limit(name: str, fallback: float) -> float:
        return float(getattr(settings, name, fallback))

    return {
        "min_quote_volume_24h": limit("MIN_QUOTE_VOLUME_24H", C.MIN_QUOTE_VOLUME_24H),
        "max_spread_pct": limit("MAX_SPREAD_PCT", C.MAX_SPREAD_PCT),
        "min_depth_usdt": limit("MIN_ORDER_BOOK_DEPTH_USDT", C.MIN_ORDER_BOOK_DEPTH_USDT),
        "depth_band_pct": limit("DEPTH_BAND_PCT", C.DEPTH_BAND_PCT),
        "min_rvol": C.MIN_RVOL,
        "atr_1m_pct": [C.ATR_1M_MIN_PCT, C.ATR_1M_MAX_PCT],
        "atr_3m_pct": [C.ATR_3M_MIN_PCT, C.ATR_3M_MAX_PCT],
        "price_change_1m_pct": [C.PRICE_CHANGE_MIN_PCT, C.PRICE_CHANGE_MAX_PCT],
        "min_oi_change_pct": C.MIN_OI_CHANGE_PCT,
        "max_funding_rate": C.MAX_FUNDING_RATE,
        "min_sr_distance_pct": C.MIN_SR_DISTANCE_PCT,
        "btc_max_1m_change_pct": C.BTC_MAX_1M_CHANGE_PCT,
        "mos_threshold": C.MOS_THRESHOLD,
        "shortlist_max": C.SHORTLIST_MAX,
        "tqs_threshold": C.TQS_THRESHOLD,
        "watch_strong_confidence": int(getattr(settings, "WATCH_STRONG_CONFIDENCE", C.WATCH_STRONG_CONFIDENCE)),
        "min_rr": C.MIN_RR,
    }


def _legacy_row(row: dict[str, Any]) -> dict[str, Any]:
    status = str(row.get("final_status", ""))
    stages = row.get("stages") or {}
    base = {
        "symbol": row.get("symbol"),
        "quote_volume_24h": row.get("quote_volume_24h"),
        "mos": row.get("mos"),
        "reason": row.get("final_reason") or status,
    }
    if status == "REJECTED_LIQUIDITY":
        return {**base, "status": "REJECTED", "stage": "liquidity"}
    if status == "SHORTLISTED":
        return {**base, "status": "PASSED", "stage": "shortlist",
                "reason": "Passed all filters and entered the shortlist"}
    if status == "PASSED_SCANNER":
        return {**base, "status": "PASSED", "stage": "shortlist",
                "reason": "Passed all filters"}
    if status == "PASSED_SCANNER_NOT_IN_TOP_N":
        return {**base, "status": "WATCHING", "stage": "shortlist",
                "reason": "Passed filters but outside the shortlist limit"}
    stage = status.removeprefix("REJECTED_").lower() if status.startswith("REJECTED_") else "unknown"
    return {**base, "status": "WATCHING", "stage": stage}


def _write_legacy_report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    global _last_report
    ordered = sorted(
        (_legacy_row(row) for row in rows),
        key=lambda item: (
            {"PASSED": 0, "WATCHING": 1, "REJECTED": 2}.get(str(item.get("status")), 3),
            -float(item.get("mos") or 0.0),
            -float(item.get("quote_volume_24h") or 0.0),
        ),
    )
    report = {
        "scanned": len(rows),
        "liquid": sum(1 for row in rows if (row.get("stages") or {}).get("liquidity", {}).get("pass")),
        "passed": sum(1 for row in rows if row.get("final_status") in _PASSED_STATUSES),
        "generated_at": iso_utc(),
        "thresholds": thresholds_snapshot(),
        "rows": ordered,
    }
    _last_report = report
    try:
        path = Path(REPORT_PATH)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    except (OSError, TypeError, ValueError) as exc:
        logger.debug(f"Could not write scanner report: {exc}")
    return report


def get_last_report() -> dict[str, Any]:
    """Return the latest scanner report (memory first, then the shared file)."""
    if _last_report:
        return _last_report
    try:
        path = Path(REPORT_PATH)
        if path.exists():
            payload = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                return payload
    except (OSError, ValueError) as exc:
        logger.debug(f"Could not read scanner report: {exc}")
    return {}


def write_audit_snapshot(payload: dict[str, Any]) -> None:
    """Mirror the latest full audit to disk for split-process dashboard use."""
    try:
        path = Path(AUDIT_PATH)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, default=str), encoding="utf-8")
    except (OSError, TypeError, ValueError) as exc:
        logger.debug(f"Could not write scan audit snapshot: {exc}")


def read_audit_snapshot() -> dict[str, Any] | None:
    try:
        path = Path(AUDIT_PATH)
        if path.exists():
            payload = json.loads(path.read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else None
    except (OSError, ValueError) as exc:
        logger.debug(f"Could not read scan audit snapshot: {exc}")
    return None


def summarize_audit(rows: list[dict[str, Any]], *, scan_id: str = "",
                    timestamp: str = "", published: int = 0) -> dict[str, Any]:
    """Build the scan-level funnel summary stored next to the audit rows."""
    stages = ("liquidity", "volatility", "derivatives", "structure")

    def passed(row: dict[str, Any], stage: str) -> bool:
        return bool((row.get("stages") or {}).get(stage, {}).get("pass"))

    # Independent pass count per gate (useful for identifying near-misses: many symbols
    # may pass derivatives even when they never reach that stage).
    stage_pass = {stage: sum(1 for row in rows if passed(row, stage)) for stage in stages}

    # Sequential funnel: a symbol only counts at a stage when it passed every
    # earlier gate too, so the drop-off tells the real selection story.
    funnel = {"universe": len(rows)}
    for index, stage in enumerate(stages):
        earlier = stages[: index + 1]
        funnel[stage] = sum(
            1 for row in rows if all(passed(row, name) for name in earlier)
        )
    funnel["mos"] = sum(
        1 for row in rows if (row.get("stages") or {}).get("mos", {}).get("pass")
    )
    funnel["shortlisted"] = sum(
        1 for row in rows
        if row.get("final_status") in ("SHORTLISTED", "PUBLISHED", "CANDIDATE",
                                       "CANDIDATE_NOT_PUBLISHED", "SUPPRESSED_DUPLICATE")
    )
    funnel["published"] = sum(1 for row in rows if row.get("published"))
    status_counts = Counter(str(row.get("final_status")) for row in rows)
    reject_reasons = Counter(
        str(row.get("final_reason_code") or row.get("final_status"))
        for row in rows if not row.get("published")
    )
    return {
        "scan_id": scan_id,
        "timestamp": timestamp,
        "universe": len(rows),
        "funnel": funnel,
        "stage_pass": stage_pass,
        "oi_gate_bypassed": sum(
            1 for row in rows
            if (row.get("stages") or {}).get("derivatives", {}).get("bypassed")
        ),
        "published": published,
        "status_counts": dict(status_counts.most_common()),
        "top_reject_reasons": [
            {"code": code, "count": count}
            for code, count in reject_reasons.most_common(12)
        ],
        "thresholds": thresholds_snapshot(),
        "notes": "Observation only - no thresholds were changed by this scan.",
    }


def _score(result: tuple[bool, Any]) -> float | None:
    return float(result[1]) if result[0] and isinstance(result[1], (int, float)) else None


def _reason(result: tuple[bool, Any]) -> str:
    return "" if result[0] else str(result[1])


def _reason_code(stage: str, reason: str) -> str:
    if not reason:
        return f"{stage.upper()}_PASS"
    text = reason.lower()
    mapping = {
        "liquidity": [
            ("volume too low", "LIQUIDITY_VOLUME_TOO_LOW"),
            ("spread too wide", "LIQUIDITY_SPREAD_TOO_WIDE"),
            ("insufficient depth", "LIQUIDITY_DEPTH_TOO_LOW"),
            ("missing best bid/ask", "LIQUIDITY_BOOK_MISSING"),
            ("zero volume candle", "LIQUIDITY_ZERO_VOLUME_CANDLE"),
        ],
        "volatility": [
            ("insufficient 1m candle", "VOLATILITY_INSUFFICIENT_CANDLES"),
            ("1m atr out of range", "VOLATILITY_ATR_1M_OUT_OF_RANGE"),
            ("3m atr out of range", "VOLATILITY_ATR_3M_OUT_OF_RANGE"),
            ("rvol too low", "VOLATILITY_RVOL_TOO_LOW"),
            ("1m price change out of range", "VOLATILITY_1M_MOVE_OUT_OF_RANGE"),
        ],
        "derivatives": [
            ("oi data unavailable", "DERIVATIVES_OI_UNAVAILABLE"),
            ("oi change too low", "DERIVATIVES_OI_CHANGE_TOO_LOW"),
            ("funding rate extreme", "DERIVATIVES_FUNDING_EXTREME"),
        ],
        "structure": [
            ("btc too volatile", "STRUCTURE_BTC_VOLATILE"),
            ("too close to s/r", "STRUCTURE_TOO_CLOSE_TO_SR"),
        ],
    }
    for needle, code in mapping.get(stage, []):
        if needle in text:
            return code
    return f"{stage.upper()}_REJECTED"


def _num(value: Any) -> float | None:
    try:
        if value is None:
            return None
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number


def _gap_count(candles: list[dict[str, Any]]) -> int:
    """Missing 1m candles in the series - a cheap data-quality signal."""
    times: list[int] = []
    for candle in candles:
        try:
            times.append(int(candle.get("time")))
        except (TypeError, ValueError):
            continue
    gaps = 0
    for previous, current in zip(times, times[1:]):
        step = current - previous
        if step > 90_000:  # more than 1.5 minutes = at least one missing candle
            gaps += max(1, round(step / 60_000) - 1)
    return gaps


def _snapshot_metrics(data: SymbolData) -> dict[str, Any]:
    candles = data.get("candles_1m") or []
    last = candles[-1] if candles else {}
    prev = candles[-2] if len(candles) > 1 else {}
    last_close = _num(last.get("close"))
    prev_close = _num(prev.get("close"))
    current = _num(data.get("current_price")) or last_close
    ret_1m = _num(data.get("price_change_1m_pct"))
    if ret_1m is None and current is not None and prev_close:
        ret_1m = pct_change(current, prev_close)
    ret_5m = None
    if len(candles) >= 6 and _num(candles[-6].get("close")):
        base = float(candles[-6]["close"])
        ref = current if current is not None else last_close
        if ref is not None and base:
            ret_5m = pct_change(ref, base)
    ret_15m = None
    if len(candles) >= 16 and _num(candles[-16].get("close")):
        base = float(candles[-16]["close"])
        ref = current if current is not None else last_close
        if ref is not None and base:
            ret_15m = pct_change(ref, base)
    bids = data.get("bids") or (data.get("order_book") or {}).get("bids", [])
    asks = data.get("asks") or (data.get("order_book") or {}).get("asks", [])
    bid_depth = sum(float(level.get("price", 0)) * float(level.get("qty", 0)) for level in bids[:5]) if bids else None
    ask_depth = sum(float(level.get("price", 0)) * float(level.get("qty", 0)) for level in asks[:5]) if asks else None

    best_bid = _num(data.get("best_bid"))
    best_ask = _num(data.get("best_ask"))
    # 0.0 is the "not computed yet" default in empty_symbol_data, so treat it as
    # missing when deriving the audit metrics below.
    spread_pct = _num(data.get("spread_pct")) or None
    if spread_pct is None and best_bid and best_ask:
        spread_pct = (best_ask - best_bid) / best_ask * 100.0

    band_depth = None
    effective_depth = None
    if bid_depth is not None and ask_depth is not None:
        top5 = min(bid_depth, ask_depth)
        effective_depth = top5
        if bids and asks and best_bid and best_ask:
            mid = (best_bid + best_ask) / 2.0
            band = float(getattr(settings, "DEPTH_BAND_PCT", C.DEPTH_BAND_PCT)) / 100.0
            band_bid = sum(
                float(level.get("price", 0)) * float(level.get("qty", 0))
                for level in bids if float(level.get("price", 0)) >= mid * (1.0 - band)
            )
            band_ask = sum(
                float(level.get("price", 0)) * float(level.get("qty", 0))
                for level in asks if float(level.get("price", 0)) <= mid * (1.0 + band)
            )
            band_depth = min(band_bid, band_ask)
            effective_depth = max(top5, band_depth)

    # Filters return early on the first failed gate, so recompute the measured
    # features here: every audit row should show *what* was measured, not just
    # the reason string.
    atr_1m = _num(data.get("atr_1m")) or None
    if atr_1m is None and candles:
        atr_1m = _num(atr(candles, C.ATR_PERIOD)) or None
    atr_1m_pct = _num(data.get("atr_1m_pct")) or None
    if atr_1m_pct is None and atr_1m and current:
        atr_1m_pct = atr_1m / current * 100.0

    candles_3m = data.get("candles_3m") or []
    atr_3m_pct = _num(data.get("atr_3m_pct")) or None
    if atr_3m_pct is None and candles_3m and current:
        atr_3m = _num(data.get("atr_3m")) or _num(atr(candles_3m, C.ATR_PERIOD))
        if atr_3m:
            atr_3m_pct = atr_3m / current * 100.0

    rvol = _num(data.get("rvol")) or None
    if rvol is None and candles:
        lookback = candles[-C.RVOL_LOOKBACK:] if len(candles) >= C.RVOL_LOOKBACK else candles
        avg_volume = sum(float(c.get("volume", 0.0)) for c in lookback) / max(len(lookback), 1)
        if avg_volume:
            rvol = float(candles[-1].get("volume", 0.0)) / avg_volume

    return {
        "symbol": data.get("symbol"),
        "last_price": current,
        "quote_volume_24h": _num(data.get("quote_volume_24h")),
        "return_1m_pct": ret_1m,
        "return_5m_pct": ret_5m,
        "return_15m_pct": ret_15m,
        "rvol": rvol,
        "atr_1m_pct": atr_1m_pct,
        "atr_3m_pct": atr_3m_pct,
        "spread_pct": spread_pct,
        "best_bid": best_bid,
        "best_ask": best_ask,
        "bid_depth_usdt": bid_depth,
        "ask_depth_usdt": ask_depth,
        "band_depth_usdt": band_depth,
        "effective_depth_usdt": effective_depth,
        "oi_change_pct": _num(data.get("oi_change_pct")),
        "funding_rate": _num(data.get("funding_rate")),
        "candle_count": len(candles),
        "candle_gap_count": _gap_count(candles),
        "data_age_ms": age_ms(data),
    }


def evaluate_symbol(symbol_data: SymbolData, btc_data: SymbolData | None = None) -> dict[str, Any]:
    """Evaluate all scanner stages for one symbol and return an audit row.

    All four filters are evaluated for observability. Final pass/fail follows the
    original order (liquidity -> volatility -> derivatives -> structure -> MOS).
    """
    liquidity = check_liquidity(symbol_data)
    volatility = check_volatility(symbol_data)
    derivatives = check_derivatives(symbol_data)
    structure = check_market_structure(symbol_data, btc_data)

    stages = {
        "liquidity": {
            "pass": bool(liquidity[0]),
            "score": _score(liquidity),
            "reason": _reason(liquidity),
            "code": _reason_code("liquidity", _reason(liquidity)),
        },
        "volatility": {
            "pass": bool(volatility[0]),
            "score": _score(volatility),
            "reason": _reason(volatility),
            "code": _reason_code("volatility", _reason(volatility)),
        },
        "derivatives": {
            "pass": bool(derivatives[0]),
            "score": _score(derivatives),
            "reason": _reason(derivatives),
            "code": _reason_code("derivatives", _reason(derivatives)),
        },
        "structure": {
            "pass": bool(structure[0]),
            "score": _score(structure),
            "reason": _reason(structure),
            "code": _reason_code("structure", _reason(structure)),
        },
    }

    # Without OI history the derivatives gate returns a pass so the pipeline can
    # run. Keep that visible in the audit instead of reporting it as a clean win.
    if stages["derivatives"]["pass"] and symbol_data.get("oi_available") is False:
        stages["derivatives"]["bypassed"] = True
        stages["derivatives"]["note"] = (
            "OI history unavailable - gate skipped because REQUIRE_OI_DATA=false"
        )

    final_status = "PASSED_SCANNER"
    final_reason = "All scanner filters passed"
    final_reason_code = "SCANNER_PASSED"
    mos_value: float | None = None

    # Preserve original decision order.
    for stage_name in ("liquidity", "volatility", "derivatives", "structure"):
        stage = stages[stage_name]
        if not stage["pass"]:
            final_status = f"REJECTED_{stage_name.upper()}"
            final_reason = stage["reason"] or final_status
            final_reason_code = str(stage["code"])
            break
    else:
        mos_value = (
            float(stages["liquidity"]["score"] or 0.0) * C.MOS_WEIGHTS["liquidity"]
            + float(stages["volatility"]["score"] or 0.0) * C.MOS_WEIGHTS["volatility"]
            + float(stages["derivatives"]["score"] or 0.0) * C.MOS_WEIGHTS["derivatives"]
            + float(stages["structure"]["score"] or 0.0) * C.MOS_WEIGHTS["structure"]
        )
        mcp = symbol_data.get("mcp") or {}
        if int(mcp.get("quality_score", 0) or 0) >= settings.MCP_MIN_QUALITY_SCORE:
            sentiment = float(mcp.get("sentiment_score", 0.0) or 0.0)
            whale = float(mcp.get("whale_score", 0.0) or 0.0)
            mcp_adjustment = (
                sentiment * settings.MCP_SENTIMENT_WEIGHT
                + whale * settings.MCP_WHALE_WEIGHT
            )
            mcp_adjustment = max(-10.0, min(10.0, mcp_adjustment))
            mos_value = max(0.0, min(100.0, mos_value + mcp_adjustment))
            symbol_data["mcp_mos_adjustment"] = round(mcp_adjustment, 2)
        else:
            symbol_data["mcp_mos_adjustment"] = 0.0
        symbol_data["mos"] = mos_value
        symbol_data["filter_passed"] = True
        if mos_value < C.MOS_THRESHOLD:
            final_status = "REJECTED_MOS"
            final_reason = f"MOS too low: {mos_value:.1f} < {C.MOS_THRESHOLD:.1f}"
            final_reason_code = "MOS_TOO_LOW"

    stages["mos"] = {
        "pass": final_status in ("PASSED_SCANNER",),
        "value": mos_value,
        "threshold": C.MOS_THRESHOLD,
        "reason": "" if final_status == "PASSED_SCANNER" else (final_reason if final_status == "REJECTED_MOS" else "Not evaluated (earlier filter failed)"),
        "code": "MOS_PASS" if final_status == "PASSED_SCANNER" else ("MOS_TOO_LOW" if final_status == "REJECTED_MOS" else "MOS_NOT_EVALUATED"),
    }

    row = {
        **_snapshot_metrics(symbol_data),
        "stages": stages,
        "final_status": final_status,
        "final_reason": final_reason,
        "final_reason_code": final_reason_code,
        "contract_status": str(symbol_data.get("contract_status") or "TRADING"),
        "hard_safety_status": (
            "BTC_VOLATILE"
            if stages["structure"].get("code") == "STRUCTURE_BTC_VOLATILE"
            else "CLEAR"
        ),
        "mos": mos_value,
        "setup_score": mos_value,
        "strategy_status": "NOT_EVALUATED",
        "strategy_reason": "Not shortlisted by scanner",
        "strategy_type": None,
        "direction": None,
        "trade_plan_status": "NOT_EVALUATED",
        "news_status": "NOT_EVALUATED",
        "news_reason": "",
        "tqs_status": "NOT_EVALUATED",
        "tqs_value": None,
        "tqs_reason": "",
        "risk_status": "NOT_EVALUATED",
        "risk_reason": "",
        "published": False,
    }
    return row


def calculate_mos(symbol_data: SymbolData, btc_data: SymbolData | None = None) -> tuple[float | None, str]:
    """Backward-compatible wrapper used by existing code/tests."""
    row = evaluate_symbol(symbol_data, btc_data)
    if row["final_status"] == "PASSED_SCANNER":
        return float(row["mos"]), "All filters passed"
    # Preserve old reason style for compatibility.
    status = row["final_status"]
    reason = row["final_reason"]
    if status == "REJECTED_LIQUIDITY":
        return None, f"Liquidity filter failed: {reason}"
    if status == "REJECTED_VOLATILITY":
        return None, f"Volatility filter failed: {reason}"
    if status == "REJECTED_DERIVATIVES":
        return None, f"Derivatives filter failed: {reason}"
    if status == "REJECTED_STRUCTURE":
        return None, f"Market structure filter failed: {reason}"
    if status == "REJECTED_MOS":
        return None, reason
    return None, reason


def scan_universe(snapshots: dict[str, SymbolData], btc_data: SymbolData | None = None,
                  audit_out: list[dict[str, Any]] | None = None,
                  market_type: str = "FUTURES") -> list[dict[str, Any]]:
    """Run every symbol through the four filters and return the shortlist.

    When ``audit_out`` is provided, it is filled with one audit row per symbol
    (including rejects). This is the Task 1 scan-audit surface.
    """
    shortlist: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    eligible_snapshots = [
        data for symbol, data in snapshots.items()
        if data.get("market_type", "FUTURES") == market_type
    ]
    volumes = sorted(
        float(data.get("quote_volume_24h", 0.0) or 0.0)
        for data in eligible_snapshots
    )
    for data in eligible_snapshots:
        volume = float(data.get("quote_volume_24h", 0.0) or 0.0)
        rank_below = sum(1 for candidate in volumes if candidate < volume)
        rank_equal = sum(1 for candidate in volumes if candidate == volume)
        rank = rank_below + (rank_equal - 1) * 0.5
        percentile = (
            1.0 if len(volumes) <= 1
            else rank / (len(volumes) - 1)
        )
        data["volume_percentile"] = float(percentile)
        data["volume_rank"] = int(rank_below + 1)
    stats = {"total": len(snapshots), "liquidity": 0, "volatility": 0, "derivatives": 0, "structure": 0, "mos": 0}
    reasons: dict[str, Counter[str]] = {
        "liquidity": Counter(), "volatility": Counter(),
        "derivatives": Counter(), "structure": Counter(), "mos": Counter(),
    }
    for symbol, data in snapshots.items():
        if data.get("market_type", "FUTURES") != market_type:
            continue
        source = btc_data if (symbol == "BTCUSDT" and btc_data is not None) else data
        row = evaluate_symbol(source, btc_data)
        row["symbol"] = symbol
        rows.append(row)
        status = row["final_status"]
        if status == "PASSED_SCANNER":
            shortlist.append({"symbol": symbol, "mos": float(row["mos"] or 0.0), "data": source, "reason": "All filters passed"})
            continue
        stage = status.removeprefix("REJECTED_").lower()
        if stage in stats:
            stats[stage] += 1
            detail = row["final_reason"] or status
            reasons[stage][detail.split(":", 1)[0]] += 1

    shortlist.sort(key=lambda item: item["mos"], reverse=True)
    limit = min(len(shortlist), C.SHORTLIST_MAX)
    result = shortlist[:limit]
    selected = {item["symbol"] for item in result}
    for row in rows:
        if row["symbol"] in selected:
            row["final_status"] = "SHORTLISTED"
            row["final_reason"] = "Passed scanner; awaiting strategy/risk evaluation"
            row["final_reason_code"] = "SHORTLISTED"
            row["strategy_status"] = "PENDING"
            row["strategy_reason"] = "Passed scanner; awaiting strategy/risk evaluation"
        elif row["final_status"] == "PASSED_SCANNER":
            row["final_status"] = "PASSED_SCANNER_NOT_IN_TOP_N"
            row["final_reason"] = "Passed scanner but outside shortlist limit"
            row["final_reason_code"] = "SCANNER_PASSED_NOT_IN_TOP_N"
            row["strategy_status"] = "NOT_EVALUATED"
            row["strategy_reason"] = "Passed scanner but outside shortlist limit"

    # Rank by opportunity (MOS desc, then volume) for visibility.
    def _rank_key(r: dict[str, Any]) -> tuple:
        mos = r.get("mos")
        return (1 if mos is not None else 0, float(mos or 0.0), float(r.get("quote_volume_24h") or 0.0))
    ranked = sorted(rows, key=_rank_key, reverse=True)
    for index, row in enumerate(ranked, start=1):
        row["market_rank"] = index
    by_symbol = {row["symbol"]: row for row in rows}
    ordered_rows = [by_symbol[item["symbol"]] for item in ranked]

    if audit_out is not None:
        audit_out.extend(ordered_rows)

    _write_legacy_report(rows)

    logger.info(
        f"Universe scan: {stats['total']} symbols -> {len(result)} shortlisted "
        f"(liquidity rejects={stats['liquidity']}, volatility={stats['volatility']}, "
        f"derivatives={stats['derivatives']}, structure={stats['structure']}, mos={stats['mos']})"
    )
    for stage, counter in reasons.items():
        if counter:
            breakdown = ", ".join(f"{cause} x{count}" for cause, count in counter.most_common(3))
            logger.info(f"  {stage} rejects: {breakdown}")
    return result


__all__ = [
    "calculate_mos", "scan_universe", "evaluate_symbol", "get_last_report",
    "summarize_audit", "write_audit_snapshot", "read_audit_snapshot",
    "thresholds_snapshot", "REPORT_PATH", "AUDIT_PATH",
]
