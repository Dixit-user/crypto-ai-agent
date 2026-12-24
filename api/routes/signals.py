"""Signal endpoints."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from api.schemas import SignalList, SignalResponse, StatusUpdate
from api.state import get_runtime
from database import crud
from engine.calibration import build_calibration_report

router = APIRouter(prefix="/signals", tags=["signals"])


class KillSwitchUpdate(BaseModel):
    enabled: bool


def normalize_signal(item: dict[str, Any]) -> dict[str, Any]:
    output = dict(item)
    if not isinstance(output.get("entry_zone"), dict):
        output["entry_zone"] = {
            "min": float(output.get("entry_zone_min") or output.get("entry", 0.0)),
            "max": float(output.get("entry_zone_max") or output.get("entry", 0.0)),
        }
    try:
        output["risk_reward"] = float(output.get("risk_reward", 0.0))
    except (TypeError, ValueError):
        output["risk_reward"] = 0.0
    for key in ("stop_loss", "target_1", "target_2", "tqs_score", "probability_pct"):
        try:
            output[key] = float(output[key]) if key in ("stop_loss", "target_1", "target_2") else int(output[key])
        except (TypeError, ValueError, KeyError):
            output[key] = 0
    return output


def _runtime() -> Any:
    rt = get_runtime()
    if rt is None:
        raise HTTPException(status_code=503, detail="Agent runtime not available")
    return rt


@router.get("/active", response_model=SignalList)
async def active_signals() -> SignalList:
    signals = [SignalResponse.model_validate(normalize_signal(item))
               for item in await crud.list_active_signals()]
    return SignalList(count=len(signals), signals=signals)


@router.get("/history", response_model=SignalList)
async def signal_history(hours: int = Query(default=24, ge=1, le=720),
                         limit: int = Query(default=200, ge=1, le=1000)) -> SignalList:
    signals = [SignalResponse.model_validate(normalize_signal(item))
               for item in await crud.list_signal_history(hours=hours, limit=limit)]
    return SignalList(count=len(signals), signals=signals)


@router.get("/performance")
async def performance(days: int = Query(default=7, ge=1, le=90)) -> dict[str, Any]:
    return await crud.performance_metrics(days=days)


@router.get("/calibration")
async def calibration(days: int = Query(default=7, ge=1, le=90)) -> dict[str, Any]:
    signals = await crud.list_signal_history(hours=days * 24, limit=5000)
    journal = await crud.list_journal(limit=5000)
    return build_calibration_report(signals, journal, days=days)


# ------------------------------------------------------------------ #
# V3 Phase 3 - Backtesting Endpoints
# ------------------------------------------------------------------ #
class BacktestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    days: int = 7


@router.post("/backtest")
async def run_backtest_endpoint(request: BacktestRequest) -> dict[str, Any]:
    """Run backtest on historical candle data.

    Body:
        symbol: Trading symbol (e.g. BTCUSDT)
        days: Number of days of historical data to test
    """
    rt = _runtime()
    return await rt.run_backtest(
        symbol=request.symbol,
        days=request.days,
    )


@router.get("/backtest/{symbol}")
async def run_backtest_get(symbol: str,
                           days: int = Query(default=7, ge=1, le=30)) -> dict[str, Any]:
    """Run backtest on historical candle data (GET version).

    Query params:
        symbol: Trading symbol (e.g. BTCUSDT)
        days: Number of days of historical data to test
    """
    rt = _runtime()
    return await rt.run_backtest(symbol=symbol, days=days)


@router.get("/kill-switch")
async def kill_switch_status() -> dict[str, Any]:
    """Get current kill switch state and protection metrics."""
    rt = _runtime()
    return rt.get_kill_switch_status()


@router.post("/kill-switch")
async def kill_switch_toggle(update: KillSwitchUpdate) -> dict[str, Any]:
    """Enable or disable the kill switch at runtime."""
    rt = _runtime()
    return await rt.set_kill_switch(update.enabled)


@router.get("/{signal_id}", response_model=SignalResponse)
async def get_signal(signal_id: str) -> SignalResponse:
    item = await crud.get_signal(signal_id)
    if not item:
        raise HTTPException(status_code=404, detail="Signal not found")
    return SignalResponse.model_validate(normalize_signal(item))


@router.patch("/{signal_id}/status", response_model=SignalResponse)
async def update_status(signal_id: str, payload: StatusUpdate) -> SignalResponse:
    item = await crud.update_signal_status(signal_id, payload.status, payload.outcome)
    if not item:
        raise HTTPException(status_code=404, detail="Signal not found")
    return SignalResponse.model_validate(normalize_signal(item))
