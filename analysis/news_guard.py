"""Phase 4 - real-time news and macro-event guard.

News now comes from the free cryptocurrency.cv API (300+ sources, no API key,
anonymous tier: 120 requests/hour per IP).  The guard calls ``/api/breaking``
once per scan cycle and reuses those headlines for every symbol, then only
falls back to a per-symbol ``/api/search`` when the breaking feed has nothing
for that coin -- this keeps us well inside the free rate limit.

Network failures deliberately *fail open* (with a warning) so that an API
outage cannot silently stop the scanner; a detected negative headline always
fails closed (hard reject).
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import aiohttp

from config import constants as C
from config.settings import settings
from utils.helpers import iso_utc, now_utc, to_datetime
from utils.logger import logger

_CRYPTO_NEWS_DEFAULT_BASE = "https://cryptocurrency.cv"
_BREAKING_PATH = "/api/breaking"
_SEARCH_PATH = "/api/search"


class NewsGuard:
    def __init__(self, config: Any = settings) -> None:
        self.config = config
        self.enabled = bool(config.NEWS_CHECK_ENABLED)
        self.base_url = str(
            getattr(config, "CRYPTO_NEWS_BASE_URL", _CRYPTO_NEWS_DEFAULT_BASE)
        ).rstrip("/")
        self._session: aiohttp.ClientSession | None = None
        self._symbol_cache: dict[str, tuple[datetime, dict[str, Any]]] = {}
        self._cache_ttl = timedelta(minutes=5)
        self._semaphore = asyncio.Semaphore(5)
        self._breaking_lock = asyncio.Lock()
        self._breaking_cache: tuple[datetime, list[dict[str, Any]]] | None = None
        self._breaking_ttl = timedelta(minutes=5)
        # Per-scan budget for symbol-specific search calls (shared across the
        # concurrent check_symbol() calls of one scan).
        self._search_calls_this_scan = 0
        self._search_budget_per_scan = 3
        self._macro_events: list[dict[str, Any]] = self._load_macro_calendar()

    # ------------------------------------------------------------------ #
    # Macro calendar (unchanged source of truth for CPI/FOMC/etc. blackouts)
    # ------------------------------------------------------------------ #
    def _load_macro_calendar(self) -> list[dict[str, Any]]:
        path = Path(self.config.MACRO_CALENDAR_PATH)
        try:
            if path.exists():
                payload = json.loads(path.read_text(encoding="utf-8"))
                events = payload.get("events", payload) if isinstance(payload, dict) else payload
                if isinstance(events, list):
                    return events
        except (OSError, ValueError) as exc:
            logger.warning(f"Could not load macro calendar {path}: {exc}")
        return list(C.DEFAULT_MACRO_EVENTS)

    # ------------------------------------------------------------------ #
    # HTTP session
    # ------------------------------------------------------------------ #
    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=5, connect=3)
            )
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def _get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        session = await self._get_session()
        try:
            async with session.get(self.base_url + path, params=params) as response:
                if response.status != 200:
                    logger.warning(f"cryptocurrency.cv {path} returned {response.status}")
                    return None
                return await response.json()
        except (aiohttp.ClientError, OSError, ValueError, TypeError, asyncio.TimeoutError) as exc:
            logger.warning(f"cryptocurrency.cv {path} check failed: {exc}")
            return None

    # ------------------------------------------------------------------ #
    # Breaking-news feed (shared across all symbols of one scan)
    # ------------------------------------------------------------------ #
    async def _ensure_breaking(self) -> list[dict[str, Any]]:
        now = now_utc()
        if (
            self._breaking_cache is not None
            and now - self._breaking_cache[0] < self._breaking_ttl
        ):
            return self._breaking_cache[1]
        async with self._breaking_lock:
            # Re-check inside the lock so only one coroutine actually fetches.
            if (
                self._breaking_cache is not None
                and now - self._breaking_cache[0] < self._breaking_ttl
            ):
                return self._breaking_cache[1]
            payload = await self._get_json(_BREAKING_PATH, {"limit": 60}) or {}
            articles = payload.get("articles", []) if isinstance(payload, dict) else []
            headlines: list[dict[str, Any]] = []
            for item in articles:
                if not isinstance(item, dict):
                    continue
                headlines.append(
                    {
                        "title": str(item.get("title", "") or ""),
                        "description": str(item.get("description", "") or ""),
                        "source": str(item.get("source", "") or ""),
                        "pubDate": item.get("pubDate"),
                        "link": item.get("link"),
                    }
                )
            self._breaking_cache = (now, headlines)
            return headlines

    async def _search_symbol(self, token: str) -> list[dict[str, Any]]:
        """One symbol-specific search; only used when breaking has nothing."""
        if self._search_calls_this_scan >= self._search_budget_per_scan:
            return []
        payload = await self._get_json(_SEARCH_PATH, {"q": token, "limit": 10}) or {}
        articles = payload.get("articles", []) if isinstance(payload, dict) else []
        headlines: list[dict[str, Any]] = []
        for item in articles:
            if not isinstance(item, dict):
                continue
            headlines.append(
                {
                    "title": str(item.get("title", "") or ""),
                    "description": str(item.get("description", "") or ""),
                    "source": str(item.get("source", "") or ""),
                    "pubDate": item.get("pubDate"),
                    "link": item.get("link"),
                }
            )
        self._search_calls_this_scan += 1
        return headlines

    # ------------------------------------------------------------------ #
    # Negative-news keyword check (same semantics as before)
    # ------------------------------------------------------------------ #
    def _is_negative(self, text: str, symbol: str) -> bool:
        lowered = text.lower()
        coin = symbol.replace("USDT", "").lower()
        return any(keyword in lowered for keyword in C.NEGATIVE_NEWS_KEYWORDS) and (
            not coin or coin in lowered or "crypto" in lowered or "market" in lowered
        )

    def _headline_text(self, item: dict[str, Any]) -> str:
        return f"{item.get('title', '')} {item.get('description', '')}"

    # ------------------------------------------------------------------ #
    # Public API (interface kept identical to the previous implementation)
    # ------------------------------------------------------------------ #
    async def check_symbol(self, symbol: str) -> dict[str, Any]:
        """Return negative-news verdict for one symbol."""
        if not self.enabled:
            return {
                "negative_news_detected": False,
                "headlines": [],
                "reason": "disabled",
            }
        cached = self._symbol_cache.get(symbol)
        if cached and now_utc() - cached[0] < self._cache_ttl:
            return cached[1]

        token = symbol.replace("USDT", "").upper()
        breaking = await self._ensure_breaking()
        symbol_headlines = [
            h
            for h in breaking
            if token in self._headline_text(h).upper()
        ]
        # Deeper per-symbol lookup only when the breaking feed is silent and
        # we still have search budget this scan.
        if not symbol_headlines:
            symbol_headlines.extend(await self._search_symbol(token))

        negative = [
            self._headline_text(h) for h in symbol_headlines if self._is_negative(self._headline_text(h), symbol)
        ]
        all_text = [self._headline_text(h) for h in symbol_headlines]
        verdict = {
            "negative_news_detected": bool(negative),
            "headlines": all_text[:10],
            "negative_headlines": negative[:5],
            "reason": "negative news" if negative else "clear",
            "checked_at": iso_utc(),
        }
        self._symbol_cache[symbol] = (now_utc(), verdict)
        return verdict

    def check_macro(self, moment: datetime | None = None) -> dict[str, Any]:
        """Return blackout state around high-impact macro events."""
        now = (moment or now_utc()).astimezone(timezone.utc)
        active: list[dict[str, Any]] = []
        upcoming: list[dict[str, Any]] = []
        for event in self._macro_events:
            name = str(event.get("name", ""))
            if not any(keyword.lower() in name.lower() for keyword in C.HIGH_IMPACT_MACRO_EVENTS):
                continue
            try:
                event_time = to_datetime(event["time"])
            except (KeyError, TypeError, ValueError):
                continue
            delta = (event_time - now).total_seconds() / 60.0
            if -C.MACRO_BLACKOUT_AFTER_MINUTES <= delta <= C.MACRO_BLACKOUT_BEFORE_MINUTES:
                active.append({"name": name, "time": iso_utc(event_time), "minutes_away": round(delta, 1)})
            if 0 <= delta <= 60:
                upcoming.append({"name": name, "time": iso_utc(event_time), "minutes_away": round(delta, 1)})
        blackout = bool(active)
        return {
            "high_impact_news_soon": blackout,
            "macro_event_soon": blackout or bool(upcoming),
            "active_events": active,
            "upcoming_events": upcoming[:5],
        }

    async def guard(self, symbol: str) -> dict[str, Any]:
        news, macro = await asyncio.gather(self.check_symbol(symbol),
                                           asyncio.to_thread(self.check_macro))
        return {
            "negative_news_detected": bool(news.get("negative_news_detected")),
            "headlines": news.get("headlines", []),
            "negative_headlines": news.get("negative_headlines", []),
            "news_reason": news.get("reason", ""),
            **macro,
        }


__all__ = ["NewsGuard"]
