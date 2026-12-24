"""FastAPI application - dashboard backend and live signal stream."""
from __future__ import annotations

import asyncio
import json
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from api.routes import audit, journal, market, signals
from api.schemas import HealthResponse
from api.state import get_runtime, set_cache
from config import constants as C
from config.settings import settings
from data.redis_cache import RedisCache
from database import crud
from utils.logger import logger

_started_at = time.time()
_db_ready = False
_redis_ready = False
_websocket_clients: set[WebSocket] = set()


async def _signal_bus_listener() -> None:
    """Bridge signals published by the agent process (Redis pub/sub) to websockets."""
    try:
        import redis.asyncio as aioredis
    except ImportError:  # pragma: no cover - optional dependency
        return
    while True:
        client = None
        try:
            client = aioredis.from_url(
                settings.REDIS_URL,
                decode_responses=True,
                socket_connect_timeout=2,
            )
            pubsub = client.pubsub()
            await pubsub.subscribe(C.SIGNAL_CHANNEL)
            logger.info(f"Signal bus subscribed: {C.SIGNAL_CHANNEL}")
            async for message in pubsub.listen():
                if message.get("type") != "message":
                    continue
                try:
                    payload = json.loads(message["data"])
                except (TypeError, ValueError):
                    continue
                await broadcast_signal(payload)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - API must stay up without Redis
            logger.debug(f"Signal bus unavailable ({exc}); retrying")
            await asyncio.sleep(5)
        finally:
            if client is not None:
                try:
                    await client.aclose()
                except Exception:  # noqa: BLE001
                    pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _db_ready, _redis_ready
    logger.info("API starting up")
    try:
        await crud.init_db()
        _db_ready = True
        logger.info("Database initialised")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"Database initialisation failed: {exc}")
    bus_task = asyncio.create_task(_signal_bus_listener())
    shared_cache = RedisCache()
    await shared_cache.connect()
    _redis_ready = shared_cache.enabled
    set_cache(shared_cache)
    yield
    bus_task.cancel()
    await asyncio.gather(bus_task, return_exceptions=True)
    await shared_cache.close()
    _redis_ready = False
    set_cache(None)
    logger.info("API shutting down")


app = FastAPI(title=settings.APP_NAME, version="2.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(signals.router, prefix="/api")
app.include_router(market.router, prefix="/api")
app.include_router(journal.router, prefix="/api")
app.include_router(audit.router, prefix="/api")

# Dependency-free static dashboard (vanilla HTML/CSS/JS).
_FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
if _FRONTEND_DIR.is_dir():
    app.mount("/ui", StaticFiles(directory=str(_FRONTEND_DIR), html=True), name="frontend")


def _credential_is_configured(value: str) -> bool:
    normalized = value.strip().lower()
    return bool(normalized) and normalized not in {
        "your_api_key",
        "your_secret_key",
        "safe_dummy_key",
        "safe_dummy_secret",
    }


@app.get("/api/integrations/binance/status")
async def binance_credential_status() -> dict[str, Any]:
    return {
        "api_key_configured": _credential_is_configured(settings.BINANCE_API_KEY),
        "api_secret_configured": _credential_is_configured(settings.BINANCE_API_SECRET),
        "credentials_validated": False,
    }


@app.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    runtime = get_runtime()
    return HealthResponse(
        status="ok",
        redis=_redis_ready or bool(runtime and runtime.cache and runtime.cache.enabled),
        database=_db_ready,
        websocket_connected=bool(runtime and runtime.ws and runtime.ws.running),
        uptime_seconds=round(time.time() - _started_at, 1),
    )


@app.get("/")
async def root() -> dict[str, Any]:
    return {"name": settings.APP_NAME, "version": "2.0.0",
            "docs": "/docs", "health": "/health", "mode": "signals + opt-in execution"}


async def broadcast_signal(payload: dict[str, Any]) -> None:
    """Push a new signal to every connected dashboard tab."""
    if not _websocket_clients:
        return
    results = await asyncio.gather(
        *(client.send_json(payload) for client in list(_websocket_clients)),
        return_exceptions=True,
    )
    for result in results:
        if isinstance(result, Exception):
            logger.debug(f"WebSocket broadcast failed: {result}")


@app.websocket("/ws/signals")
async def signal_stream(socket: WebSocket) -> None:
    await socket.accept()
    _websocket_clients.add(socket)
    try:
        while True:
            await socket.receive_text()  # keep alive; client pings are ignored
    except WebSocketDisconnect:
        pass
    finally:
        _websocket_clients.discard(socket)
