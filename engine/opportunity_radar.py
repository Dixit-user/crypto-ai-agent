"""Always-on opportunity radar.

The scanner's hard gates (MOS, TQS, RVOL, ...) are intentionally strict: they
decide what becomes an *alert*.  That is not the same as "is there anything
worth watching right now", so the dashboard used to stay empty for hours.

This module turns every symbol that clears the hard liquidity / data-quality
minimum into a ranked, human-readable trade idea:

* direction from multi-timeframe momentum (1m / 5m / 15m) + EMA/VWAP/trend,
* a volatility-based plan (entry, stop, two targets) with a horizon label,
* a 0-100 confidence score, and
* a clear READY vs WATCH tag (READY = published as an active alert).

It never places orders and never loosens the alert gates; it only explains what
the strict gates are currently rejecting.
"""
from __future__ import annotations

from typing import Any

from analysis.candle_patterns import detect_pattern, detect_pending_pattern
from analysis.indicators import atr as atr_value
from analysis.indicators import nearest_sr_distance
from config import constants as C
from config.settings import settings
from data.types import SymbolData
from engine.prediction import calculate_trade_parameters
from utils.helpers import aggregate_candles, clamp, pct_change, safe_div

_TARGET_RR = (C.TARGET_1_RR, C.TARGET_2_RR)


def _num(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _scaled(value: float, reference: float) -> float:
    """Signed, saturating momentum term in [-1, 1]."""
    if not reference:
        return 0.0
    return clamp(value / reference, -1.0, 1.0)


def _returns(data: SymbolData, row: dict[str, Any]) -> tuple[float, float, float]:
    """1m / 5m / 15m returns in percent, preferring the scanner snapshot."""
    r1 = _num(row.get("return_1m_pct"))
    r5 = _num(row.get("return_5m_pct"))
    r15 = _num(row.get("return_15m_pct"))
    candles = data.get("candles_1m") or []
    price = _num(data.get("current_price")) or _num(row.get("last_price")) or 0.0
    if not candles or not price:
        return r1 or 0.0, r5 or 0.0, r15 or 0.0

    def change(bars: int) -> float:
        if len(candles) <= bars:
            return 0.0
        base = _num(candles[-bars - 1].get("close"))
        return pct_change(price, base) if base else 0.0

    return (
        r1 if r1 is not None else change(1),
        r5 if r5 is not None else change(5),
        r15 if r15 is not None else change(15),
    )


def _direction(data: SymbolData, row: dict[str, Any]) -> tuple[str | None, float]:
    """Return (LONG/SHORT/None, signed strength)."""
    price = _num(data.get("current_price")) or _num(row.get("last_price")) or 0.0
    if not price:
        return None, 0.0
    r1, r5, r15 = _returns(data, row)
    ema_21 = _num(data.get("ema_21"))
    vwap = _num(data.get("vwap"))
    rsi_value = _num(data.get("rsi"))
    macd_hist = _num(data.get("macd_hist"))
    mtf = data.get("mtf_alignment") or {}
    mtf_alignment = str(mtf.get("alignment") or "mixed")

    score = 0.0
    if ema_21:
        score += 0.9 if price > ema_21 else -0.9
    if vwap:
        score += 0.4 if price > vwap else -0.4
    trend = str(data.get("trend") or "")
    if trend == "bullish":
        score += 0.5
    elif trend == "bearish":
        score -= 0.5
    score += _scaled(r1, 0.5) * 0.8
    score += _scaled(r5, 0.8) * 1.0
    score += _scaled(r15, 1.2) * 0.6
    if mtf_alignment == "bullish":
        score += 0.8
    elif mtf_alignment == "bearish":
        score -= 0.8
    if rsi_value is not None:
        score += 0.35 if rsi_value >= 52.0 else -0.35 if rsi_value <= 48.0 else 0.0
    if macd_hist is not None:
        score += 0.35 if macd_hist > 0 else -0.35 if macd_hist < 0 else 0.0

    if score >= 0.35:
        return "LONG", score
    if score <= -0.35:
        return "SHORT", score
    return None, score


def _horizon(atr_pct: float, rvol: float, r1: float, r5: float, r15: float) -> tuple[str, str]:
    """Classify the idea as a quick scalp or a longer intraday swing."""
    if abs(r15) >= 0.35 and abs(r15) > abs(r5):
        return "INTRADAY", "1 – 4 hours"
    if abs(r5) >= 0.45 and abs(r15) >= 0.25:
        return "INTRADAY", "45 min – 2 hours"
    if atr_pct >= 0.10 or rvol >= 1.0 or abs(r1) >= 0.10:
        return "SCALP", "3 – 15 minutes"
    return "SCALP", "5 – 20 minutes"


def _confidence(data: SymbolData, row: dict[str, Any], direction: str, strength: float,
                rvol: float, spread: float, volume: float) -> int:
    score = 45.0
    score += min(16.0, max(0.0, rvol) * 6.0)
    score += min(12.0, abs(strength) * 7.0)
    if volume >= 100_000_000:
        score += 7.0
    elif volume >= 25_000_000:
        score += 4.0
    elif volume >= 10_000_000:
        score += 2.0
    if 0 < spread <= 0.01:
        score += 5.0
    elif spread > 0.03:
        score -= 6.0
    mos = _num(row.get("mos"))
    if mos is not None:
        score += 8.0 if mos >= C.MOS_THRESHOLD else max(0.0, (mos - 40.0) / 10.0)
    tqs = _num(row.get("tqs_value"))
    if tqs is not None and tqs >= C.TQS_THRESHOLD:
        score += 5.0
    price = _num(data.get("current_price")) or 0.0
    vwap = _num(data.get("vwap"))
    if vwap and ((direction == "LONG" and price > vwap) or (direction == "SHORT" and price < vwap)):
        score += 4.0
    if row.get("hard_safety_status") not in (None, "CLEAR"):
        score -= 10.0
    mtf = data.get("mtf_alignment") or {}
    mtf_alignment = str(mtf.get("alignment") or "mixed")
    if mtf_alignment == ("bullish" if direction == "LONG" else "bearish"):
        score += 8.0
    elif mtf_alignment != "mixed":
        score -= 8.0
    adx_value = _num(data.get("adx"))
    if adx_value is not None and adx_value >= 20.0:
        score += 4.0
    bb_width = _num(data.get("bb_width_pct"))
    if bb_width is not None and bb_width > 0.5:
        score += 3.0
    regime = data.get("market_regime") or {}
    if regime.get("regime") == "trending":
        score += 5.0
    elif regime.get("regime") == "ranging":
        score -= 3.0
    profile = data.get("volume_profile") or {}
    price = _num(data.get("current_price")) or 0.0
    poc = _num(profile.get("poc"))
    vah = _num(profile.get("value_area_high"))
    val = _num(profile.get("value_area_low"))
    if price and poc:
        if direction == "LONG" and val <= price <= vah:
            score += 3.0
        elif direction == "SHORT" and val <= price <= vah:
            score += 3.0
    cascade = _num(data.get("liquidation_cascade_score")) or 0.0
    dominant = str(data.get("liquidation_dominant_side") or "NONE")
    if cascade >= 60.0:
        # Strong liquidation concentration can create a continuation or squeeze;
        # only reward alignment between the liquidated side and trade direction.
        if direction == "LONG" and dominant == "SHORT":
            score += 7.0
        elif direction == "SHORT" and dominant == "LONG":
            score += 7.0
        else:
            score -= 5.0
    elif cascade >= 30.0:
        score += 2.0
    return int(clamp(round(score), 25, 95))


def _fallback_plan(entry: float, direction: str, atr_1m: float) -> dict[str, Any]:
    atr_1m = atr_1m or entry * 0.003
    sign = 1.0 if direction == "LONG" else -1.0
    stop = entry - sign * atr_1m * 1.5
    risk = abs(entry - stop)
    return {
        "entry_zone": {"min": entry - sign * atr_1m * 0.1, "max": entry + sign * atr_1m * 0.1},
        "entry": entry,
        "stop_loss": stop,
        "target_1": entry + sign * risk * _TARGET_RR[0],
        "target_2": entry + sign * risk * _TARGET_RR[1],
        "risk_reward": _TARGET_RR[0],
    }


def _chart_interval(horizon: str, holding: str) -> str:
    """Chart timeframe that matches the idea's entry setup.

    Scalps are read on 3m, intraday ideas on 15m, so the chart shows exactly the
    candles the pattern was confirmed on.  1h/4h stay available as context.
    """
    return "3m" if horizon == "SCALP" else "15m"


def _candles_for(data: SymbolData, interval: str) -> list[dict[str, Any]]:
    """Return candles for a timeframe, aggregating from the freshest 1m data.

    Always rebuild from 1m instead of trusting ``candles_3m`` (which is only
    recomputed when a 1m candle closes) so patterns are read from exactly the
    same buckets the chart shows, with no multi-minute lag.
    """
    base = data.get("candles_1m") or []
    minutes = {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "1h": 60, "4h": 240}.get(interval, 1)
    if base:
        return aggregate_candles(base, minutes) if minutes > 1 else list(base)
    # No 1m history: fall back to whatever the snapshot already holds.
    return list(data.get(f"candles_{interval}") or [])


def _pattern_stop(plan: dict[str, Any], entry: float, direction: str,
                  pattern: dict[str, Any] | None) -> dict[str, Any]:
    """Tighten the stop to the pattern invalidation when it is sensible."""
    if not pattern or pattern.get("direction") != direction:
        return plan
    invalidation = _num(pattern.get("invalidation"))
    base_stop = _num(plan.get("stop_loss"))
    if not invalidation or not base_stop:
        return plan
    base_risk = abs(entry - base_stop)
    pattern_risk = abs(entry - invalidation)
    if base_risk <= 0 or pattern_risk <= 0:
        return plan
    if 0.4 * base_risk <= pattern_risk <= 2.0 * base_risk:
        plan = dict(plan)
        plan["stop_loss"] = invalidation
    return plan


def _enforce_targets(plan: dict[str, Any], direction: str) -> dict[str, Any]:
    """Preserve the structure TP; ensure a 3R extension is available."""
    entry = _num(plan.get("entry"))
    stop = _num(plan.get("stop_loss"))
    if not entry or not stop:
        return plan
    risk = abs(entry - stop)
    if risk <= 0:
        return plan
    sign = 1.0 if direction == "LONG" else -1.0
    plan = dict(plan)
    target_1 = _num(plan.get("target_1"))
    if target_1 is not None and target_1 > 0:
        structure_rr = abs(target_1 - entry) / risk
        if structure_rr < C.MIN_RR:
            plan["trade_plan_status"] = "REJECTED"
            plan["risk_reward"] = float(structure_rr)
            return plan
    else:
        plan["trade_plan_status"] = "REJECTED"
        return plan
    plan["target_2"] = entry + sign * risk * C.TARGET_2_RR
    plan["risk_reward"] = float(structure_rr)
    return plan


def _late_entry(data: SymbolData, entry: float, atr_pct: float,
                r15: float) -> tuple[bool, dict[str, float]]:
    """True when price already ran: chasing here is the 'upper circuit' mistake."""
    move = abs(r15)
    atr_abs = entry * atr_pct / 100.0 if atr_pct else 0.0
    distances = [abs(entry - float(value)) for value in
                 (_num(data.get("ema_21")), _num(data.get("vwap"))) if value]
    distance = max(distances, default=0.0)
    distance_atr = safe_div(distance, atr_abs, default=0.0) if atr_abs else 0.0
    late = move >= float(settings.LATE_MOVE_MAX_PCT)
    late = late or (atr_abs > 0 and distance_atr >= float(settings.LATE_DISTANCE_ATR))
    return late, {"move_15m_pct": round(move, 3), "distance_atr": round(distance_atr, 2)}


def _plan(data: SymbolData, entry: float, direction: str,
          pattern: dict[str, Any] | None = None) -> dict[str, Any]:
    plan: dict[str, Any] | None = None
    try:
        params = calculate_trade_parameters(data, direction)
        if "error" not in params and params.get("entry"):
            plan = params
    except (KeyError, TypeError, ValueError):
        plan = None
    if plan is None:
        candles = data.get("candles_1m") or []
        atr_1m = _num(data.get("atr_1m")) or (atr_value(candles) if candles else 0.0)
        plan = _fallback_plan(entry, direction, float(atr_1m or 0.0))
    plan_entry = float(_num(plan.get("entry")) or entry)
    plan = _pattern_stop(plan, plan_entry, direction, pattern)
    return _enforce_targets(plan, direction)


def _direction_note(data: SymbolData, row: dict[str, Any], direction: str, weak: bool,
                    r1: float, r5: float, r15: float) -> str:
    """Plain-language 'why this side' so the direction is not a black box."""
    if weak:
        return ("Quiet market: no clear trend yet — this is only the latest short-term "
                "lean, not a confirmed direction.")
    price = _num(data.get("current_price")) or _num(row.get("last_price")) or 0.0
    ema_21 = _num(data.get("ema_21"))
    vwap = _num(data.get("vwap"))
    trend = str(data.get("trend") or "")
    parts: list[str] = []
    if price and ema_21:
        parts.append("price above EMA21" if price > ema_21 else "price below EMA21")
    if price and vwap:
        parts.append("above VWAP" if price > vwap else "below VWAP")
    if trend in ("bullish", "bearish"):
        parts.append(f"{trend} structure")
    parts.append(f"1m {r1:+.2f}%, 5m {r5:+.2f}%, 15m {r15:+.2f}%")
    return "Why: " + "; ".join(parts) + "."


def _strategy(data: SymbolData, direction: str, pattern: dict[str, Any] | None,
              weak: bool, pending_pattern: dict[str, Any] | None = None) -> str:
    """Name the setup in plain words (what kind of trade this is)."""
    if weak:
        return "No clear setup — quiet market"
    if pattern and pattern.get("direction") == direction:
        if "CONTINUATION" in str(pattern.get("name") or ""):
            return f"Breakout continuation ({pattern['label']}) at support/resistance"
        return f"Reversal at support/resistance ({pattern['label']})"
    if pending_pattern and pending_pattern.get("direction") == direction:
        return (f"{pending_pattern['label']} forming at support/resistance "
                f"(wait for the next candle)")
    long = direction == "LONG"
    trend = str(data.get("trend") or "")
    if long and trend == "bullish":
        return "Trend-following pullback long (EMA21/VWAP support)"
    if (not long) and trend == "bearish":
        return "Trend-following pullback short (EMA21/VWAP resistance)"
    return ("Counter-trend bounce long (mean reversion)" if long
            else "Counter-trend rejection short (mean reversion)")


def _confidence_label(confidence: int) -> str:
    if confidence >= 80:
        return "High"
    if confidence >= 70:
        return "Good"
    if confidence >= 60:
        return "Moderate"
    return "Low"


def _gate_note(row: dict[str, Any]) -> str:
    status = str(row.get("final_status") or "")
    reason = str(row.get("final_reason") or "")
    mapping = {
        "REJECTED_LIQUIDITY": "liquidity filter not met",
        "REJECTED_VOLATILITY": "volatility filter not met yet",
        "REJECTED_DERIVATIVES": "derivatives filter not met",
        "REJECTED_STRUCTURE": "market structure filter not met",
        "REJECTED_MOS": "opportunity score below alert threshold",
        "SHORTLISTED": "waiting for strategy / TQS confirmation",
        "CANDIDATE_NOT_PUBLISHED": "ranked below the alert list",
        "SUPPRESSED_DUPLICATE": "duplicate of a recent alert",
    }
    prefix = mapping.get(status)
    if prefix is None:
        return reason or "watchlist"
    return f"{prefix} ({reason})" if reason and reason.lower() not in prefix else prefix


def build_opportunities(snapshots: dict[str, SymbolData], rows: list[dict[str, Any]], *,
                        limit: int | None = None) -> list[dict[str, Any]]:
    """Rank the best current ideas, including symbols the strict gates reject."""
    if limit is None:
        limit = max(int(settings.OUTPUT_TOP_N), 1)
    opportunities: list[dict[str, Any]] = []
    for row in rows:
        symbol = str(row.get("symbol") or "")
        data = snapshots.get(symbol)
        if not symbol or not data:
            continue
        data_age_ms = _num(row.get("data_age_ms"))
        volatility = (row.get("stages") or {}).get("volatility") or {}
        if (
            (data_age_ms is not None and data_age_ms > C.MAX_DATA_AGE_MS)
            or "stale data" in str(volatility.get("reason") or row.get("final_reason") or "").lower()
        ):
            continue
        liquidity = (row.get("stages") or {}).get("liquidity") or {}
        if not liquidity.get("pass"):
            continue
        entry = _num(data.get("current_price")) or _num(row.get("last_price")) or 0.0
        if not entry:
            continue
        r1, r5, r15 = _returns(data, row)
        direction, strength = _direction(data, row)
        weak = False
        if not direction:
            # Quiet market: still rank the best available bias so the board is never empty.
            row_dir = str(row.get("direction") or "").upper()
            if row_dir in ("LONG", "SHORT"):
                direction = row_dir
                strength = 0.4 if row_dir == "LONG" else -0.4
            else:
                bias = r5 if abs(r5) >= 0.01 else (r1 if abs(r1) >= 0.01 else r15)
                direction = "LONG" if bias >= 0 else "SHORT"
                strength = clamp(bias / 0.5, -0.5, 0.5)
            weak = True

        volume = _num(row.get("quote_volume_24h")) or 0.0
        spread = _num(row.get("spread_pct")) or 0.0
        rvol = _num(row.get("rvol")) or 0.0
        atr_pct = _num(row.get("atr_1m_pct")) or 0.0
        horizon, holding = _horizon(atr_pct, rvol, r1, r5, r15)
        chart_interval = _chart_interval(horizon, holding)
        pattern_timeframe = "3m" if horizon == "SCALP" else "15m"
        pattern_candles = _candles_for(data, pattern_timeframe)
        # Measure support/resistance on the same candles the pattern is read
        # from, so a hammer on the 3m chart is judged against 3m levels (not a
        # stale 1m distance or a missing value that rejects every pattern).
        sr_distance = _num(data.get("nearest_support_resistance_distance_pct"))
        if pattern_candles and (sr_distance is None or sr_distance > 900):
            try:
                local_sr = nearest_sr_distance(pattern_candles, entry)
                sr_distance = _num(local_sr.get("nearest_support_resistance_distance_pct"))
            except (KeyError, TypeError, ValueError):
                pass
        pattern = detect_pattern(
            pattern_candles, pattern_timeframe, sr_distance_pct=sr_distance,
        )
        pending_pattern = None
        if pattern is None:
            pending_pattern = detect_pending_pattern(
                pattern_candles, pattern_timeframe, sr_distance_pct=sr_distance,
            )
        # A *confirmed* reversal candle on the scalp timeframe wins over slower
        # momentum: this is the "hammer formed, next candle closed up -> long,
        # not short" case.  An unconfirmed pattern only warns and lowers
        # confidence, so the board never claims a confident side against it.
        pattern_flip = False
        pattern_conflict = False
        if pattern and not weak and horizon == "SCALP" and pattern["direction"] != direction:
            direction = pattern["direction"]
            strength = 0.6 if direction == "LONG" else -0.6
            pattern_flip = True
        elif pending_pattern and not weak and pending_pattern["direction"] != direction:
            pattern_conflict = True
        late, late_info = _late_entry(data, entry, atr_pct, r15)
        confidence = _confidence(data, row, direction, strength, rvol, spread, volume)
        if pattern:
            if pattern["direction"] == direction:
                confidence += int(6 + 8 * pattern["strength"])
            else:
                confidence -= 8
        if pending_pattern:
            if pending_pattern["direction"] == direction:
                confidence += 2
            else:
                confidence -= 6
        if pattern_flip:
            confidence -= 3  # counter-trend scalp: real, but a quick trade only
        if weak:
            confidence -= 8
        if late:
            confidence -= 10
        confidence = int(clamp(confidence, 25, 95))
        plan = _plan(data, entry, direction, pattern if pattern and pattern["direction"] == direction else None)
        published = bool(row.get("published"))

        reasons = [
            f"24h volume ${volume / 1_000_000:,.0f}M",
            f"RVOL {rvol:.2f}x",
            f"5m {r5:+.2f}% · 15m {r15:+.2f}%",
            f"spread {spread:.3f}%",
        ]
        if pattern:
            relation = "confirms" if pattern["direction"] == direction else "conflicts with"
            reasons.append(
                f"{pattern['label']} on {pattern_timeframe} {relation} this idea "
                f"({pattern['confirmation_note']}, volume {pattern['volume_ratio']:.1f}x avg)"
            )
            if pattern["direction"] == direction and sr_distance is not None:
                reasons.append(f"pattern at support/resistance ({sr_distance:.2f}% away)")
        elif pending_pattern:
            relation = "supports" if pending_pattern["direction"] == direction else "is against"
            reasons.append(
                f"{pending_pattern['label']} just formed on {pattern_timeframe} and {relation} "
                f"this idea — waiting for the next closed candle "
                f"(volume {pending_pattern['volume_ratio']:.1f}x avg, "
                f"{pending_pattern['sr_distance_pct']:.2f}% from S/R)"
            )
        if pattern_flip:
            reasons.append(
                f"direction flipped to {direction} because the {pattern['label']} "
                f"closed with confirmation on {pattern_timeframe}"
            )
        if pattern_conflict:
            reasons.append(
                f"warning: fresh {pending_pattern['label']} on {pattern_timeframe} points "
                f"{pending_pattern['direction']} — wait for confirmation before {direction}"
            )
        if late:
            reasons.append(
                f"late entry: {late_info['move_15m_pct']:.2f}% move in 15m "
                f"({late_info['distance_atr']:.1f} ATR from VWAP/EMA)"
            )
        if weak:
            reasons.append("quiet market — weakest-conviction directional bias")
        mos = _num(row.get("mos"))
        if mos is not None:
            reasons.append(f"MOS {mos:.0f}/100")
        if (row.get("stages") or {}).get("derivatives", {}).get("bypassed"):
            reasons.append("OI history unavailable (gate bypassed)")

        risk_usdt = round(settings.ACCOUNT_BALANCE_USDT * settings.RISK_PER_TRADE_PCT / 100.0, 2)
        distance = abs(float(plan["entry"]) - float(plan["stop_loss"])) or entry * 0.01
        quantity = safe_div(risk_usdt, distance, default=0.0)

        verb = "Buy" if direction == "LONG" else "Sell / short"
        token = symbol.removesuffix("USDT")
        strong_threshold = int(settings.WATCH_STRONG_CONFIDENCE)
        if published:
            grade = "READY"
        elif confidence >= strong_threshold and not late and not pattern_conflict and not weak:
            grade = "STRONG"
        else:
            grade = "EARLY"
        guidance = {
            "READY": "Strict alert conditions met — this is a valid setup.",
            "STRONG": (
                "Strong watchlist idea: good momentum and quality, but at least one strict "
                "condition is still missing. Use the entry zone, keep size small and wait "
                "for confirmation."
            ),
            "EARLY": (
                "Early watchlist idea: not confirmed yet. Watch it rather than chasing the move."
            ),
        }[grade]
        if late and not published:
            guidance = (
                f"Move is already extended ({late_info['move_15m_pct']:.2f}% in 15m). "
                "Don't chase it — wait for a pullback/retest before entering."
            )
        elif pattern_conflict and not published:
            guidance = (
                f"Momentum still leans {direction}, but a fresh "
                f"{pending_pattern['label']} on {pattern_timeframe} points "
                f"{pending_pattern['direction']}. Wait for the next {pattern_timeframe} "
                f"candle to close before taking either side."
            )
        elif pattern_flip and not published:
            guidance = (
                f"{pattern['label']} confirmed on {pattern_timeframe}, so the short-term "
                f"scalp flips {direction} even though the bigger trend differs. This is a "
                f"quick trade: small size, use the pattern low/high as the stop."
            )
        elif weak and not published:
            guidance = (
                "Market is quiet: no setup passes the strict volatility gate. This is the "
                "least-bad directional idea only — watch it, don't force a trade."
            )
        if pattern and pattern["direction"] == direction:
            pattern_note = (
                f"{pattern['label']} on {pattern_timeframe} confirmed "
                f"({pattern['confirmation_note']})"
            )
        elif pattern:
            pattern_note = f"{pattern['label']} on {pattern_timeframe} (against direction)"
        elif pending_pattern:
            pattern_note = (
                f"{pending_pattern['label']} on {pattern_timeframe} formed — "
                f"waiting for the next candle to confirm"
            )
        else:
            pattern_note = f"No confirmed pattern on {pattern_timeframe}"
        if published:
            action_advice = (
                "Enter now inside the entry zone. Use the given stop and take "
                "partial profit at Target 1, then move the stop to entry."
            )
        elif pattern_conflict:
            action_advice = (
                f"Do not {direction.lower()} yet: a {pending_pattern['label']} just formed "
                f"on {pattern_timeframe}. Wait for the next {pattern_timeframe} candle to "
                f"close, then re-check this idea."
            )
        elif pattern_flip:
            action_advice = (
                f"{pattern['label']} confirmed on {pattern_timeframe}. Take this as a quick "
                f"scalp only — enter near the zone and use "
                f"{float(pattern['invalidation']):.6g} as the stop."
            )
        elif late:
            action_advice = (
                "Do not enter now — the move is extended. Wait for a pullback, "
                "then check this idea again."
            )
        elif weak:
            action_advice = (
                "No trade needed right now. Market is quiet; watch only until "
                "volume and volatility return."
            )
        elif pending_pattern and pending_pattern["direction"] == direction:
            action_advice = (
                f"{pending_pattern['label']} just formed on {pattern_timeframe} in the "
                f"trade direction. Wait for the next closed candle to confirm, then enter "
                f"near the zone."
            )
        elif grade == "STRONG":
            action_advice = (
                "Wait for price to come into the entry zone, then take the trade. "
                "If it runs away without a pullback, skip it."
            )
        else:
            action_advice = (
                "Not confirmed yet. Do not trade now; wait for the missing "
                "condition shown below."
            )
        if pattern_flip:
            pattern_sentence = (
                f" A {pattern['label']} confirmed on {pattern_timeframe} (the next candle "
                f"closed in the {direction.lower()} direction), so the short-term scalp "
                f"flips {direction} for the next 1-3 candles."
            )
        elif pattern_conflict:
            pattern_sentence = (
                f" Caution: a {pending_pattern['label']} just formed on {pattern_timeframe} "
                f"and points {pending_pattern['direction']}; wait for the next candle to close."
            )
        elif pending_pattern and pending_pattern["direction"] == direction:
            pattern_sentence = (
                f" A {pending_pattern['label']} just formed on {pattern_timeframe}; "
                f"confirmation is still pending."
            )
        elif pattern and pattern["direction"] != direction:
            pattern_sentence = (
                f" Note: the {pattern['label']} on {pattern_timeframe} points "
                f"{pattern['direction']}, against this {direction} idea."
            )
        else:
            pattern_sentence = ""
        opportunities.append({
            "symbol": symbol,
            "token": token,
            "direction": direction,
            "tier": "READY" if published else "WATCH",
            "grade": grade,
            "grade_label": {
                "READY": "READY ALERT",
                "STRONG": "STRONG WATCH",
                "EARLY": "WATCH",
            }[grade],
            "guidance": guidance,
            "action_advice": action_advice,
            "direction_plain": "UP" if direction == "LONG" else "DOWN",
            "direction_note": (
                ("LONG / BUY means price is expected to go UP. "
                 if direction == "LONG"
                 else "SHORT / SELL means price is expected to go DOWN. ")
                + _direction_note(data, row, direction, weak, r1, r5, r15)
                + pattern_sentence
            ),
            "strategy": _strategy(data, direction, pattern, weak, pending_pattern),
            "confidence_label": _confidence_label(confidence),
            "probability_note": (
                "Confidence is our setup-quality score (0-100), not a promise or a "
                "win probability."
            ),
            "weak_setup": weak,
            "chart_interval": chart_interval,
            "entry_timeframe": pattern_timeframe,
            "pattern": pattern,
            "pattern_label": pattern["label"] if pattern else (
                pending_pattern["label"] if pending_pattern else ""
            ),
            "pattern_note": pattern_note,
            "pattern_confirms": bool(pattern and pattern["direction"] == direction),
            "pattern_pending": pending_pattern,
            "pattern_confirmation": "confirmed" if pattern else (
                "pending" if pending_pattern else "none"
            ),
            "pattern_conflict": pattern_conflict,
            "pattern_flip": pattern_flip,
            "pattern_invalidation": (pattern or pending_pattern or {}).get("invalidation"),
            "late_entry": late,
            "late_move_pct": late_info["move_15m_pct"],
            "late_distance_atr": late_info["distance_atr"],
            "watch_strong_confidence": strong_threshold,
            "horizon": horizon,
            "holding_time": holding,
            "confidence": confidence,
            "score": confidence,
            "entry": plan["entry"],
            "entry_zone": plan.get("entry_zone"),
            "stop_loss": plan["stop_loss"],
            "target_1": plan["target_1"],
            "target_2": plan["target_2"],
            "risk_reward": plan.get("risk_reward"),
            "target_1_rr": C.TARGET_1_RR,
            "target_2_rr": C.TARGET_2_RR,
            "risk_usdt": risk_usdt,
            "quantity": round(quantity, 6),
            "position_size_usdt": round(quantity * float(plan["entry"]), 2),
            "horizon_note": f"{horizon.title()} · expected hold {holding}",
            "action": f"{verb} {token} around {plan['entry']:.6g}",
            "summary": (
                f"{verb} {token} near {plan['entry']:.6g}; "
                f"targets {plan['target_1']:.6g} / {plan['target_2']:.6g}, "
                f"stop {plan['stop_loss']:.6g}."
            ),
            "reasons": reasons,
            "gate": _gate_note(row),
            "gate_code": str(row.get("final_reason_code") or ""),
            "published": published,
            "last_price": entry,
            "quote_volume_24h": volume,
            "spread_pct": spread,
            "rvol": rvol,
            "atr_1m_pct": atr_pct,
            "return_1m_pct": r1,
            "return_5m_pct": r5,
            "return_15m_pct": r15,
            "mos": mos,
            "signal_id": row.get("signal_id"),
        })

    opportunities.sort(key=lambda item: (
        {"READY": 2, "STRONG": 1, "EARLY": 0}.get(item.get("grade", "EARLY"), 0),
        # A fresh entry always outranks an extended one, even at lower confidence.
        0 if item.get("late_entry") else 1,
        item["confidence"],
        item["quote_volume_24h"],
    ), reverse=True)
    selected = opportunities[:limit]
    for index, idea in enumerate(selected, 1):
        idea["rank"] = index
        if idea.get("late_entry"):
            idea["rank_note"] = (f"Rank #{index}: the move is already extended, so fresh "
                                 f"setups are ranked above it even at lower confidence")
        elif idea.get("weak_setup"):
            idea["rank_note"] = f"Rank #{index}: quiet market — no confirmed setup yet"
        elif idea.get("pattern_flip"):
            idea["rank_note"] = f"Rank #{index}: confirmed reversal candle on the chart"
        else:
            outranked = [other for other in selected[:index - 1]
                         if (_num(other.get("confidence")) or 0) < (_num(idea.get("confidence")) or 0)]
            idea["rank_note"] = (
                f"Rank #{index}: {outranked[-1].get('grade_label') or 'a higher-grade setup'} "
                f"ranks above it even at lower confidence, because grade comes first"
                if outranked else ""
            )
    return selected


__all__ = ["build_opportunities"]
