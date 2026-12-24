"""Scan audit endpoints (Task 1) - explain why each symbol was not selected.

The agent writes one row per symbol per scan. Selection thresholds are unchanged;
these endpoints are read-only diagnostics for calibration.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from config.settings import settings
from database import crud
from filters import scanner

router = APIRouter(prefix="/audit", tags=["audit"])

_MIN_SCAN_FRESHNESS_SECONDS = 120


def _scan_freshness(entry: dict[str, Any] | None) -> dict[str, Any]:
    timestamp = (entry or {}).get("timestamp")
    if isinstance(timestamp, datetime):
        scanned_at = timestamp if timestamp.tzinfo else timestamp.replace(tzinfo=timezone.utc)
    else:
        try:
            scanned_at = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
            if scanned_at.tzinfo is None:
                scanned_at = scanned_at.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            scanned_at = None

    if scanned_at is None:
        return {
            "stale": True,
            "last_scan_at": None,
            "age_seconds": None,
            "message": "No valid scan timestamp; start or restart the agent to refresh market data.",
        }

    age_seconds = max(0.0, (datetime.now(timezone.utc) - scanned_at.astimezone(timezone.utc)).total_seconds())
    freshness_limit = max(
        _MIN_SCAN_FRESHNESS_SECONDS,
        float(settings.SCAN_INTERVAL_SECONDS) * 2,
    )
    stale = age_seconds > freshness_limit
    return {
        "stale": stale,
        "last_scan_at": scanned_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "age_seconds": round(age_seconds),
        "message": (
            "The agent has stopped scanning. Start or restart the agent to get current futures opportunities."
            if stale else ""
        ),
    }


def _response(entry: dict[str, Any] | None) -> dict[str, Any]:
    if not entry:
        return {
            "available": False,
            "scan_id": None,
            "timestamp": None,
            "summary": {},
            "rows": [],
            **_scan_freshness(entry),
        }
    return {"available": True, **entry, **_scan_freshness(entry)}


@router.get("/latest")
async def latest_audit() -> dict[str, Any]:
    """Latest scan's full funnel summary + per-symbol rows."""
    entry = await crud.latest_scan_audit()
    if not entry:
        # Split mode without a database: the agent mirrors the audit to disk.
        entry = scanner.read_audit_snapshot()
    return _response(entry)


@router.get("/opportunities")
async def latest_opportunities() -> dict[str, Any]:
    """Return the latest ranked dashboard ideas, including WATCH opportunities."""
    entry = await crud.latest_scan_audit()
    if not entry:
        entry = scanner.read_audit_snapshot()
    opportunities = ((entry or {}).get("summary") or {}).get("opportunities") or []
    freshness = _scan_freshness(entry)
    if freshness["stale"]:
        opportunities = []
    return {"count": len(opportunities), "opportunities": opportunities, **freshness}


@router.get("")
async def list_audits(limit: int = Query(default=10, ge=1, le=50)) -> dict[str, Any]:
    """Recent scan summaries (rows omitted to keep the payload small)."""
    entries = await crud.list_scan_audits(limit=limit, include_rows=False)
    if not entries:
        snapshot = scanner.read_audit_snapshot()
        if snapshot:
            entries = [{
                "scan_id": snapshot.get("scan_id"),
                "timestamp": snapshot.get("timestamp"),
                "summary": snapshot.get("summary", {}),
            }]
    return {"count": len(entries), "scans": entries}


@router.get("/{scan_id}")
async def get_audit(scan_id: str) -> dict[str, Any]:
    entry = await crud.get_scan_audit(scan_id)
    if not entry:
        snapshot = scanner.read_audit_snapshot()
        if snapshot and str(snapshot.get("scan_id")) == scan_id:
            entry = snapshot
    if not entry:
        raise HTTPException(status_code=404, detail=f"No scan audit for {scan_id}")
    return _response(entry)
