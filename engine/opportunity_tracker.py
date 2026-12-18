"""Keep ranked ideas on the board for their full holding window.

The scanner runs every minute, but a 3-15 minute scalp should not disappear
after two scans.  This module merges each new radar batch with the ideas that
are still valid, so the dashboard shows a stable trade plan until it is either

* expired (15 min for a scalp, 4 h for an intraday idea),
* stopped out, or
* finished at target 2.

Target 1 does not remove the idea: the stop is moved to entry and the runner is
kept for target 2.  State is stored as JSON so a restart keeps the same board.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from config.settings import settings
from utils.helpers import iso_utc, now_utc

_GRADE_RANK = {"READY": 3, "STRONG": 2, "EARLY": 1}
# A stored plan whose entry is this far from the live price is stale (restart
# with old state, test data, or a different market) and must not be displayed.
_STALE_ENTRY_PCT = 0.10
# Plan levels stay frozen while locked, but these describe the *current* market
# and must follow the latest scan so the card never shows stale context.
_LIVE_FIELDS = (
    "last_price", "gate", "gate_code", "published", "tier", "grade", "grade_label",
    "reasons", "return_1m_pct", "return_5m_pct", "return_15m_pct", "rvol",
    "atr_1m_pct", "quote_volume_24h", "spread_pct", "late_entry", "late_move_pct",
    "late_distance_atr", "weak_setup", "direction_note", "strategy",
    "probability_note", "pattern", "pattern_label", "pattern_note",
    "pattern_confirms", "pattern_pending", "pattern_confirmation",
    "pattern_conflict", "pattern_flip", "pattern_invalidation",
)
_TIMEFRAMES = {"1m", "3m", "5m", "15m", "1h", "4h"}


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _moment(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _lock_minutes(idea: dict[str, Any]) -> int:
    if str(idea.get("horizon") or "").upper() == "INTRADAY":
        return max(1, int(settings.INTRADAY_LOCK_MINUTES))
    return max(1, int(settings.SCALP_LOCK_MINUTES))


def _price_outcome(idea: dict[str, Any], price: float | None) -> str | None:
    """Return STOP / T1 / T2 when price has crossed a plan level."""
    if price is None or price <= 0:
        return None
    long = str(idea.get("direction") or "").upper() == "LONG"
    stop = _num(idea.get("stop_loss"))
    t1 = _num(idea.get("target_1"))
    t2 = _num(idea.get("target_2"))
    if stop is None:
        return None
    if (long and price <= stop) or (not long and price >= stop):
        return "STOP"
    if t2 is not None and ((long and price >= t2) or (not long and price <= t2)):
        return "T2"
    if t1 is not None and ((long and price >= t1) or (not long and price <= t1)):
        return "T1"
    return None


def _mark(idea: dict[str, Any], status: str) -> dict[str, Any]:
    idea = dict(idea)
    idea["status"] = status
    idea["locked"] = True
    if status == "T1_HIT":
        idea["stop_loss"] = idea.get("entry")
        idea["status_note"] = "Target 1 hit — stop moved to entry, hold for target 2."
    elif status == "T2_HIT":
        idea["status_note"] = "Target 2 hit — consider booking profit."
    return idea


def _chart_interval(idea: dict[str, Any]) -> str:
    """Chart must match the timeframe the locked entry was confirmed on."""
    frame = str(idea.get("entry_timeframe") or "")
    if frame in _TIMEFRAMES:
        return frame
    return "3m" if str(idea.get("horizon") or "").upper() == "SCALP" else "15m"


def _fmt_price(value: Any) -> str:
    number = _num(value)
    if number is None:
        return "—"
    if abs(number) >= 1000:
        return f"{number:,.2f}"
    if abs(number) >= 1:
        return f"{number:.4f}".rstrip("0").rstrip(".")
    return f"{number:.8f}".rstrip("0").rstrip(".")


def _guided_action(idea: dict[str, Any]) -> str:
    """Plain-language instruction that still makes sense after the lock age.

    The text is specific to *this* symbol and current price so two different
    shorts never show the same generic sentence.
    """
    token = idea.get("token") or str(idea.get("symbol") or "").removesuffix("USDT")
    status = str(idea.get("status") or "")
    if status == "T1_HIT":
        return (f"{token}: Target 1 hit. Stop is now at your entry — hold the rest "
                f"for Target 2 and do not add size.")
    if status == "T2_HIT":
        return f"{token}: Target 2 hit — book the profit."
    entry = _num(idea.get("entry"))
    price = _num(idea.get("last_price"))
    stop = _num(idea.get("stop_loss"))
    t1 = _num(idea.get("target_1"))
    t2 = _num(idea.get("target_2"))
    plan = ""
    if stop is not None and t1 is not None and t2 is not None:
        plan = (f" Stop {_fmt_price(stop)}, T1 {_fmt_price(t1)}, "
                f"T2 {_fmt_price(t2)}.")
    holding = idea.get("holding_time")
    if holding:
        plan += f" Expected hold: {holding}."
    if not entry or not price:
        return (f"{token}: plan is locked — enter only inside the entry zone with "
                f"the given stop.")
    zone = idea.get("entry_zone") or {}
    low = _num(zone.get("min")) or entry
    high = _num(zone.get("max")) or entry
    lo, hi = min(low, high), max(low, high)
    if idea.get("late_entry"):
        return (f"{token}: the move is already extended, so do not chase it. "
                f"Wait for a pullback to {_fmt_price(lo)}–{_fmt_price(hi)} and a fresh "
                f"confirmation before entering.{plan}")
    if lo <= price <= hi:
        return (f"{token}: price {_fmt_price(price)} is inside the entry zone "
                f"({_fmt_price(lo)}–{_fmt_price(hi)}). You may enter now with the locked "
                f"stop and targets.{plan}")
    long = str(idea.get("direction") or "").upper() == "LONG"
    moved_past = (long and price > hi) or (not long and price < lo)
    if moved_past:
        edge = hi if long else lo
        overshoot = abs(price - edge)
        distance = overshoot / edge * 100 if edge else 0.0
        # Anything within half an ATR of the zone edge is normal noise on the
        # entry timeframe, not an extended move — do not tell the user to skip a
        # trade for a 0.05% drift.
        atr_price = price * (_num(idea.get("atr_1m_pct")) or 0.0) / 100.0
        tolerance = max(0.5 * atr_price, 2.5 * (hi - lo))
        if overshoot <= tolerance:
            return (f"{token}: price {_fmt_price(price)} is only {distance:.2f}% beyond the "
                    f"entry zone edge ({_fmt_price(lo)}–{_fmt_price(hi)}) — that is within "
                    f"normal noise. You may enter at market with the locked stop, or wait "
                    f"for a tick back inside the zone.{plan}")
        return (f"{token}: price already moved {distance:.2f}% past the entry zone "
                f"({_fmt_price(lo)}–{_fmt_price(hi)}) in the trade direction. "
                f"Do not chase — wait for a pullback to the entry zone.{plan}")
    edge = lo if long else hi
    distance = abs(edge - price) / price * 100 if price else 0.0
    return (f"{token}: price has not reached the entry zone yet — it is {distance:.2f}% "
            f"away. Wait for {_fmt_price(lo)}–{_fmt_price(hi)} before entering.{plan}")


def _sync_text(idea: dict[str, Any]) -> None:
    """Keep the human-readable summary in step with the frozen plan levels."""
    entry = _num(idea.get("entry"))
    stop = _num(idea.get("stop_loss"))
    t1 = _num(idea.get("target_1"))
    t2 = _num(idea.get("target_2"))
    if None in (entry, stop, t1, t2):
        return
    token = idea.get("token") or str(idea.get("symbol") or "").removesuffix("USDT")
    verb = "Buy" if str(idea.get("direction") or "").upper() == "LONG" else "Sell / short"
    idea["action"] = f"{verb} {token} around {entry:.6g}"
    idea["summary"] = (
        f"{verb} {token} near {entry:.6g}; targets {t1:.6g} / {t2:.6g}, "
        f"stop {stop:.6g}."
    )


def _confidence_band(value: Any) -> str:
    """Plain label that always matches the displayed 0-100 score."""
    score = _num(value) or 0.0
    if score >= 80:
        return "High"
    if score >= 70:
        return "Good"
    if score >= 60:
        return "Moderate"
    return "Low"


def _flip_confirmed(stored: dict[str, Any], candidate: dict[str, Any]) -> bool:
    """Only change side when the opposite move is real, not scan-to-scan noise.

    Without this gate a coin could flip LONG/SHORT every scan whenever short-term
    momentum wobbled.  A locked idea now changes direction only when the opposite
    idea is STRONG/READY and its 5m/15m move genuinely supports the new side.
    """
    if (candidate.get("pattern_flip")
            and candidate.get("pattern_confirmation") == "confirmed"):
        # A confirmed reversal candle on the scalp timeframe is itself the reason
        # to change side, even if the strict gates still call it a watch idea.
        return True
    if str(candidate.get("grade") or "EARLY") not in {"READY", "STRONG"}:
        return False
    confidence = _num(candidate.get("confidence")) or 0.0
    if confidence < max(70.0, _num(stored.get("confidence")) or 0.0):
        return False
    r5 = _num(candidate.get("return_5m_pct")) or 0.0
    r15 = _num(candidate.get("return_15m_pct")) or 0.0
    support = r5 * 0.5 + r15
    if str(candidate.get("direction")) == "SHORT":
        support = -support
    return support >= 0.25


def lock_ideas(fresh: list[dict[str, Any]], state: dict[str, Any] | None, *,
               at: datetime | None = None, limit: int | None = None,
               prices: dict[str, float] | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Merge fresh radar ideas with still-valid locked ideas.

    ``prices`` maps symbol -> latest price and is used even for symbols that are
    not in the fresh ranking, so a locked plan is always checked against the live
    market instead of yesterday's price.

    Pure function: the caller loads/saves state.  Returns (display ideas, new state).
    """
    at = at or now_utc()
    limit = max(1, int(limit if limit is not None else settings.OUTPUT_TOP_N))
    previous = list((state or {}).get("ideas") or [])
    fresh_by_symbol = {str(item.get("symbol")): item for item in fresh if item.get("symbol")}
    price_map = prices or {}

    active: dict[str, dict[str, Any]] = {}
    blocked: set[str] = set()
    for stored in previous:
        symbol = str(stored.get("symbol") or "")
        if not symbol:
            continue
        if stored.get("status") in {"T2_HIT", "STOPPED", "EXPIRED"}:
            blocked.add(symbol)
            continue
        valid_until = _moment(stored.get("valid_until"))
        if valid_until and at >= valid_until:
            continue
        candidate = fresh_by_symbol.get(symbol)
        if candidate and candidate.get("direction") != stored.get("direction"):
            if _flip_confirmed(stored, candidate):
                continue  # real structure flip: replace with the fresh plan
            candidate = None  # noisy flip: keep the locked plan stable
        if candidate:
            fresh_price = _num(candidate.get("last_price"))
            stored_entry = _num(stored.get("entry"))
            market_price = _num(price_map.get(symbol)) or fresh_price
            if (market_price and stored_entry
                    and abs(market_price - stored_entry) / market_price > _STALE_ENTRY_PCT):
                continue  # stale plan: let the fresh candidate re-lock below
        idea = dict(stored)
        idea["locked"] = True
        idea.setdefault("status", "ACTIVE")
        locked_at = _moment(idea.get("locked_at") or idea.get("first_seen") or at)
        idea["age_minutes"] = round((at - locked_at).total_seconds() / 60.0, 1) if locked_at else 0.0
        if candidate:
            for field in _LIVE_FIELDS:
                if field in candidate:
                    idea[field] = candidate[field]
        live_price = _num(price_map.get(symbol))
        if live_price:
            idea["last_price"] = live_price
        idea["chart_interval"] = _chart_interval(idea)
        outcome = _price_outcome(idea, _num(idea.get("last_price")))
        if outcome == "STOP":
            blocked.add(symbol)
            continue
        if outcome in {"T1", "T2"}:
            idea = _mark(idea, f"{outcome}_HIT")
        idea["action_advice"] = _guided_action(idea)
        _sync_text(idea)
        active[symbol] = idea

    fresh_candidates = [dict(item) for symbol, item in fresh_by_symbol.items()
                        if symbol not in active and symbol not in blocked]
    fresh_candidates.sort(key=lambda item: (
        _GRADE_RANK.get(str(item.get("grade") or "EARLY"), 0),
        _num(item.get("confidence")) or 0.0,
    ), reverse=True)
    merged = list(active.values())[:limit] + fresh_candidates[:max(0, limit - len(active))]
    for idea in merged:
        idea["chart_interval"] = _chart_interval(idea)
        idea["confidence_label"] = _confidence_band(idea.get("confidence"))
        if idea.get("locked_at"):
            continue
        locked_at = at
        idea["locked"] = True
        idea["status"] = "ACTIVE"
        idea["locked_at"] = iso_utc(locked_at)
        idea["first_seen"] = iso_utc(locked_at)
        idea["valid_until"] = iso_utc(locked_at + timedelta(minutes=_lock_minutes(idea)))
        idea["age_minutes"] = 0.0

    merged.sort(key=lambda item: (
        _GRADE_RANK.get(str(item.get("grade") or "EARLY"), 0),
        # Fresh setups always rank above an extended move, even at a lower score.
        0 if item.get("late_entry") else 1,
        _num(item.get("confidence")) or 0.0,
        -float(_num(item.get("age_minutes")) or 0.0),
    ), reverse=True)
    display = merged[:limit]
    for index, idea in enumerate(display, 1):
        idea["rank"] = index
        idea["action_advice"] = _guided_action(idea)
        _sync_text(idea)
        if idea.get("late_entry"):
            idea["rank_note"] = (f"Rank #{index}: the move is already extended, so fresh "
                                 f"setups are ranked above it even at lower confidence")
        elif idea.get("weak_setup"):
            idea["rank_note"] = f"Rank #{index}: quiet market — no confirmed setup yet"
        elif idea.get("pattern_flip"):
            idea["rank_note"] = f"Rank #{index}: confirmed reversal candle on the chart"
        else:
            outranked = [other for other in display[:index - 1]
                         if (_num(other.get("confidence")) or 0) < (_num(idea.get("confidence")) or 0)]
            idea["rank_note"] = (
                f"Rank #{index}: {outranked[-1].get('grade_label') or 'a higher-grade setup'} "
                f"ranks above it even at lower confidence, because grade comes first"
                if outranked else ""
            )
    return display, {"ideas": display, "updated": iso_utc(at)}


def load_state(path: str | Path | None = None) -> dict[str, Any]:
    target = Path(path or settings.OPPORTUNITY_STATE_PATH)
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else {"ideas": []}
    except (OSError, ValueError, TypeError):
        return {"ideas": []}


def save_state(state: dict[str, Any], path: str | Path | None = None) -> None:
    target = Path(path or settings.OPPORTUNITY_STATE_PATH)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
    except (OSError, TypeError, ValueError):
        # The board can always rebuild from the next scan; persistence is best-effort.
        pass


__all__ = ["lock_ideas", "load_state", "save_state"]
