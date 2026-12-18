"""Display-only USD/INR reference rate.

The agent stores and computes every price in USDT (the Binance quote asset).
The dashboard can *display* those values in Indian rupees by multiplying with a
reference USD/INR rate. The rate is refreshed hourly from a free feed and falls
back to ``settings.USD_INR_RATE`` when the feed is unreachable, so the UI never
breaks offline.
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from typing import Any

import aiohttp

from config.settings import settings
from utils.helpers import iso_utc
from utils.logger import logger

_FX_URL = "https://open.er-api.com/v6/latest/USD"
_MIN_RATE, _MAX_RATE = 40.0, 200.0

_cache: dict[str, Any] = {"rate": None, "updated_at": 0.0, "source": "config"}
_lock = asyncio.Lock()


def _payload() -> dict[str, Any]:
    updated_at = float(_cache.get("updated_at") or 0.0)
    return {
        "base": "USDT",
        "quote": "INR",
        "rate": round(float(_cache.get("rate") or settings.USD_INR_RATE), 4),
        "display_currency": settings.DISPLAY_CURRENCY,
        "source": _cache.get("source", "config"),
        "updated_at": (iso_utc(datetime.fromtimestamp(updated_at, tz=timezone.utc))
                       if updated_at else None),
    }


async def _fetch_live_rate() -> float | None:
    timeout = aiohttp.ClientTimeout(total=4)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(_FX_URL) as response:
                if response.status != 200:
                    return None
                data = await response.json(content_type=None)
        rate = float((data.get("rates") or {}).get("INR") or 0.0)
    except (aiohttp.ClientError, asyncio.TimeoutError, TypeError, ValueError) as exc:
        logger.debug(f"USD/INR feed unavailable: {exc}")
        return None
    return rate if _MIN_RATE <= rate <= _MAX_RATE else None


async def get_usd_inr_rate(force: bool = False) -> dict[str, Any]:
    """Return the cached rate, refreshing it at most once per hour."""
    now = time.time()
    refresh_after = max(60, int(settings.FX_REFRESH_SECONDS))
    stale = now - float(_cache.get("updated_at") or 0.0) >= refresh_after
    if not force and _cache.get("rate") and not stale:
        return _payload()
    if not settings.FX_LIVE_ENABLED:
        _cache.update(rate=float(settings.USD_INR_RATE), updated_at=now, source="config")
        return _payload()
    async with _lock:
        # Another request may have refreshed while this one waited.
        if not force and _cache.get("rate") and \
                time.time() - float(_cache.get("updated_at") or 0.0) < refresh_after:
            return _payload()
        rate = await _fetch_live_rate()
        if rate is None:
            rate = float(settings.USD_INR_RATE)
            _cache.update(rate=rate, updated_at=now, source="config (fallback)")
        else:
            _cache.update(rate=rate, updated_at=now, source="open.er-api.com")
    return _payload()


__all__ = ["get_usd_inr_rate"]
