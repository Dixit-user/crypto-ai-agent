"""Scan audit endpoints (Task 1) - explain why each symbol was not selected.

The agent writes one row per symbol per scan. Selection thresholds are unchanged;
these endpoints are read-only diagnostics for calibration.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from database import crud
from filters import scanner

router = APIRouter(prefix="/audit", tags=["audit"])


def _response(entry: dict[str, Any] | None) -> dict[str, Any]:
    if not entry:
        return {
            "available": False,
            "scan_id": None,
            "timestamp": None,
            "summary": {},
            "rows": [],
        }
    return {"available": True, **entry}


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
    return {"count": len(opportunities), "opportunities": opportunities}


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
