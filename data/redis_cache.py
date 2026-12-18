"""Redis mirror of the live state with an in-memory fallback for local runs."""
from __future__ import annotations

import json
from typing import Any

from config import constants as C
from config.settings import settings
from utils.logger import logger

try:
    import redis.asyncio as aioredis
except ImportError:  # pragma: no cover - optional at runtime
    aioredis = None  # type: ignore[assignment]


class RedisCache:
    def __init__(self, url: str = settings.REDIS_URL) -> None:
        self.url = url
        self._client: Any = None
        self._memory: dict[str, str] = {}
        self.enabled = False

    async def connect(self) -> None:
        if aioredis is None:
            logger.warning("redis package unavailable; using in-memory cache")
            return
        try:
            self._client = aioredis.from_url(
                self.url, decode_responses=True,
                socket_connect_timeout=2, socket_timeout=2,
            )
            await self._client.ping()
            self.enabled = True
            logger.info(f"Redis connected: {self.url}")
        except Exception as exc:  # noqa: BLE001
            self._client = None
            logger.warning(f"Redis unavailable ({exc}); using in-memory cache")

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def set_json(self, key: str, value: Any, ttl: int | None = None) -> None:
        payload = json.dumps(value, default=str)
        self._memory[key] = payload
        if self.enabled and self._client is not None:
            try:
                await self._client.set(key, payload, ex=ttl)
            except Exception as exc:  # noqa: BLE001 - degrade instead of crashing the scanner
                logger.warning(f"Redis write failed ({exc}); switching to in-memory cache")
                self.enabled = False

    async def get_json(self, key: str) -> Any | None:
        payload = self._memory.get(key)
        if self.enabled and self._client is not None:
            try:
                payload = await self._client.get(key) or payload
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"Redis read failed ({exc}); switching to in-memory cache")
                self.enabled = False
        if payload is None:
            return None
        try:
            return json.loads(payload)
        except (TypeError, ValueError):
            return None

    async def set_snapshot(self, symbol: str, snapshot: dict[str, Any]) -> None:
        """Write the full snapshot plus the individual keys from the blueprint."""
        await self.set_json(f"snapshot:{symbol}", snapshot, ttl=3600)
        for key_name, value in (
            ("vwap", snapshot.get("vwap", 0.0)),
            ("cvd", snapshot.get("cvd", 0.0)),
            ("taker_ratio", snapshot.get("taker_ratio", 1.0)),
            ("indicators", {k: snapshot.get(k) for k in
                            ("ema_9", "ema_21", "rsi", "atr_1m", "atr_3m", "macd")}),
            ("order_book", snapshot.get("order_book", {})),
            ("live_candle_1m", snapshot.get("last_3_candles", [])[-1:] or []),
            ("live_candle_3m", snapshot.get("candles_3m", [])[-1:] or []),
        ):
            await self.set_json(C.REDIS_KEYS[key_name].format(symbol=symbol), value, ttl=3600)

    async def get_snapshot(self, symbol: str) -> dict[str, Any] | None:
        return await self.get_json(f"snapshot:{symbol}")

    async def publish_signal(self, signal: dict[str, Any]) -> None:
        """Publish to the cross-process bus so a separate API container can stream it."""
        if not (self.enabled and self._client is not None):
            return
        try:
            await self._client.publish(C.SIGNAL_CHANNEL, json.dumps(signal, default=str))
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Redis publish failed ({exc}); dashboard will fall back to polling")

    async def set_active_signals(self, signal_ids: list[str]) -> None:
        await self.set_json(C.REDIS_KEYS["active_signals"], signal_ids)

    async def get_active_signals(self) -> list[str]:
        return await self.get_json(C.REDIS_KEYS["active_signals"]) or []

    async def set_universe(self, symbols: list[str]) -> None:
        await self.set_json(C.REDIS_KEYS["universe"], symbols)

    async def get_universe(self) -> list[str]:
        return await self.get_json(C.REDIS_KEYS["universe"]) or []

    async def set_last_scan(self, timestamp: str) -> None:
        await self.set_json(C.REDIS_KEYS["last_scan"], timestamp, ttl=86400)

    async def get_last_scan(self) -> str | None:
        return await self.get_json(C.REDIS_KEYS["last_scan"])

    async def set_daily_pnl(self, pnl_usdt: float) -> None:
        await self.set_json(C.REDIS_KEYS["daily_pnl"], pnl_usdt, ttl=86400)

    async def get_daily_pnl(self) -> float:
        return float(await self.get_json(C.REDIS_KEYS["daily_pnl"]) or 0.0)

    async def set_circuit_breaker(self, paused: bool, reason: str = "") -> None:
        await self.set_json(C.REDIS_KEYS["circuit_breaker_status"], {"paused": paused, "reason": reason})

    async def get_circuit_breaker(self) -> dict[str, Any]:
        return await self.get_json(C.REDIS_KEYS["circuit_breaker_status"]) or {"paused": False, "reason": ""}

    async def set_calibration(self, report: dict[str, Any]) -> None:
        await self.set_json(C.REDIS_KEYS["calibration"], report, ttl=30 * 86400)

    async def get_calibration(self) -> dict[str, Any] | None:
        return await self.get_json(C.REDIS_KEYS["calibration"])


__all__ = ["RedisCache"]
