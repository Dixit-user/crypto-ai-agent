"""Manual trade journal endpoints."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from api.schemas import JournalCreate, JournalResponse, JournalUpdate
from database import crud

router = APIRouter(prefix="/journal", tags=["journal"])


@router.post("", response_model=JournalResponse, status_code=201)
async def create_entry(payload: JournalCreate) -> JournalResponse:
    entry = await crud.create_journal_entry(payload.model_dump(exclude_none=True))
    return JournalResponse.model_validate(entry)


@router.get("")
async def list_entries(limit: int = 100) -> dict[str, object]:
    entries = await crud.list_journal(limit=limit)
    return {"count": len(entries), "entries": [JournalResponse.model_validate(e) for e in entries]}


@router.patch("/{trade_id}", response_model=JournalResponse)
async def update_entry(trade_id: str, payload: JournalUpdate) -> JournalResponse:
    entry = await crud.update_journal_entry(trade_id, payload.model_dump(exclude_none=True))
    if not entry:
        raise HTTPException(status_code=404, detail="Journal entry not found")
    return JournalResponse.model_validate(entry)
