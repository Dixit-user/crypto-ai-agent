"""Binance US futures REST client with rate limiting and weight budgeting."""

from __future__ import annotations

import asyncio
import time
from collections import deque
from typing import Any

import aiohttp

from analysis import indicators as ind
from config import constants as C
from config.settings import settings
from data.candle_validator import validate_candle_batch
from data.types import Candle, SymbolData
from utils.helpers import aggregate_candles
from utils.logger import logger



class BinanceREST:
    def __init__(self, config: Any = settings) -> None:
        self.config = config
        base_url = str(getattr(config, "BINANCE_FUTURES_REST", settings.BINANCE_FUTURES_REST)).rstrip("/")
        if getattr(config, "BINANCE_TESTNET", False) and base_url == C.BINANCE_FUTURES_REST:
            base_url = C.BINANCE_FUTURES_TESTNET_REST
        self.base_url = base_url
        self._session: aiohttp.ClientSession | None = None
        self._semaphore = asyncio.Semaphore(int(getattr(config, "REST_CONCURRENCY", 12)))
        # Client-side request-weight budget. Binance allows 2400/min; stay below it so a
        # full-universe seed (~500 contracts x (5 for klines + 2 for depth)) never trips a ban.
        self._weight_limit = int(getattr(config, "REST_WEIGHT_LIMIT", 1800))
        self._weight_window = 60.0
        self._weight_log: deque[tuple[float, int]] = deque()
        self._weight_lock = asyncio.Lock()
        # V3 Phase 3 - Server time synchronization
        self._server_time_offset_ms: float = 0.0  # local_ms - server_ms
        self._last_server_time_sync: float = 0.0

    async def sync_server_time(self) -> None:
        """Sync local clock with Binance server time.

        Calls GET /fapi/v1/time and stores the offset so that all timestamps
        used in the system are normalized to Binance server time.
        """
        try:
            payload = await self._get("/fapi/v1/time", weight=1)
            server_time_ms = int(payload.get("serverTime", 0))
            if server_time_ms > 0:
                import time as _time
                local_ms = int(_time.time() * 1000)
                self._server_time_offset_ms = local_ms - server_time_ms
                self._last_server_time_sync = _time.monotonic()
                drift_ms = abs(self._server_time_offset_ms)
                if drift_ms > C.SERVER_TIME_MAX_DRIFT_MS:
                    logger.warning(
                        f"Server time drift {drift_ms}ms exceeds max "
                        f"{C.SERVER_TIME_MAX_DRIFT_MS}ms"
                    )
                logger.debug(
                    f"Synced server time: server={server_time_ms}, "
                    f"offset={self._server_time_offset_ms}ms"
                )
        except Exception as exc:  # noqa: BLE001 - never block on time sync failure
            logger.debug(f"Server time sync failed: {exc}")

    def server_now_ms(self) -> int:
        """Return current time in Binance server time (ms)."""
        import time as _time
        return int(_time.time() * 1000) - int(self._server_time_offset_ms)

    def _should_sync_server_time(self) -> bool:
        """Return True if it's time to sync server time again."""
        import time as _time
        return (
            self._last_server_time_sync == 0.0
            or _time.monotonic() - self._last_server_time_sync
            >= C.SERVER_TIME_SYNC_INTERVAL_SECONDS
        )

    async def _acquire_weight(self, weight: int) -> None:
        """Block until admitting ``weight`` keeps the rolling minute under budget."""
        while True:
            async with self._weight_lock:
                now = time.monotonic()
                while self._weight_log and now - self._weight_log[0][0] >= self._weight_window:
                    self._weight_log.popleft()
                used = sum(item[1] for item in self._weight_log)
                if used + weight <= self._weight_limit:
                    self._weight_log.append((now, weight))
                    return
                freed = 0
                wait = 1.0
                for timestamp, entry_weight in self._weight_log:
                    freed += entry_weight
                    if used - freed + weight <= self._weight_limit:
                        wait = max(0.25, self._weight_window - (now - timestamp) + 0.05)
                        break
            await asyncio.sleep(wait)

    async def _session_obj(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            headers = {}
            if self.config.BINANCE_API_KEY:
                headers["X-MBX-APIKEY"] = self.config.BINANCE_API_KEY
            self._session = aiohttp.ClientSession(headers=headers, timeout=aiohttp.ClientTimeout(total=15))
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def _get(self, path: str, params: dict[str, Any] | None = None,
                   weight: int = 1) -> Any:
        """GET with a weight budget, 429 backoff, and hard stop on 418 bans."""
        attempts = 3
        status = 0
        text = ""
        for attempt in range(attempts):
            await self._acquire_weight(weight)
            wait = 0.0
            async with self._semaphore:
                session = await self._session_obj()
                async with session.get(f"{self.base_url}{path}", params=params or {}) as response:
                    status = response.status
                    text = await response.text()
                    if status == 200:
                        return await response.json(content_type=None)
                    retry_after = response.headers.get("Retry-After", "")
                    try:
                        retry_seconds = float(retry_after)
                    except ValueError:
                        retry_seconds = 0.0
                    if status == 418:
                        raise RuntimeError(
                            f"Binance {path} IP-banned (418); Retry-After "
                            f"{retry_after or 'unknown'}s - stop REST calls until it expires"
                        )
                    if status == 429:
                        wait = min(max(retry_seconds, 2.0 * (attempt + 1)), 60.0)
                    elif status >= 500:
                        wait = min(1.0 * (attempt + 1), 10.0)
            if wait <= 0 or attempt == attempts - 1:
                break
            logger.warning(f"Binance {path} returned {status}; retrying in {wait:.0f}s")
            await asyncio.sleep(wait)
        raise RuntimeError(f"Binance {path} returned {status}: {text[:200]}")

    async def exchange_info(self) -> dict[str, dict[str, Any]]:
        """Return active USDT-M perpetual contracts keyed by symbol."""
        payload = await self._get("/fapi/v1/exchangeInfo")
        result: dict[str, dict[str, Any]] = {}
        for item in payload.get("symbols", []):
            if item.get("quoteAsset") != "USDT" or item.get("contractType") != "PERPETUAL":
                continue
            if item.get("status") != "TRADING":
                continue
            filters = {f["filterType"]: f for f in item.get("filters", [])}
            result[item["symbol"]] = {
                "symbol": item["symbol"],
                "base_asset": item["baseAsset"],
                "quote_asset": item["quoteAsset"],
                "tick_size": float(filters.get("PRICE_FILTER", {}).get("tickSize", 0.0001)),
                "min_qty": float(filters.get("LOT_SIZE", {}).get("minQty", 0.001)),
                "is_active": True,
            }
        return result

    async def klines(self, symbol: str, interval: str = "1m", limit: int = C.HISTORICAL_KLINES) -> list[Candle]:
        limit = min(int(limit), 1500)
        weight = 10 if limit > 1000 else 5 if limit >= 500 else 2 if limit >= 100 else 1
        payload = await self._get("/fapi/v1/klines", {
            "symbol": symbol, "interval": interval, "limit": limit,
        }, weight=weight)
        raw_candles = [{
            "time": int(row[0]),
            "open": float(row[1]), "high": float(row[2]), "low": float(row[3]), "close": float(row[4]),
            "volume": float(row[5]), "quote_volume": float(row[7]), "trades_count": int(row[8]),
            "taker_buy_volume": float(row[9]), "taker_buy_quote_volume": float(row[10]),
        } for row in payload]
        # Validate all candles; reject invalid ones instead of returning bad data.
        valid_candles, rejections = validate_candle_batch(raw_candles)
        if rejections:
            logger.warning(
                f"{symbol} {interval}: {len(rejections)} invalid candles rejected "
                f"({len(valid_candles)} valid of {len(raw_candles)} fetched)"
            )
        return valid_candles

    async def ticker_24h(self, symbol: str | None = None) -> dict[str, Any] | list[dict[str, Any]]:
        params = {"symbol": symbol} if symbol else None
        return await self._get("/fapi/v1/ticker/24hr", params, weight=1 if symbol else 40)

    async def all_quote_volumes(self) -> dict[str, float]:
        payload = await self.ticker_24h()
        return {item["symbol"]: float(item["quoteVolume"]) for item in payload} if isinstance(payload, list) else {}

    async def depth(self, symbol: str, limit: int = 50) -> dict[str, list[dict[str, float]]]:
        """Top-of-book snapshot used to seed the liquidity filter before WS depth arrives."""
        try:
            payload = await self._get("/fapi/v1/depth", {"symbol": symbol, "limit": min(int(limit), 100)},
                                      weight=5 if limit > 50 else 2)
        except (RuntimeError, ValueError, TypeError) as exc:
            logger.debug(f"Order book unavailable for {symbol}: {exc}")
            return {"bids": [], "asks": []}
        return {
            "bids": [{"price": float(p), "qty": float(q)} for p, q in payload.get("bids", [])],
            "asks": [{"price": float(p), "qty": float(q)} for p, q in payload.get("asks", [])],
        }

    async def funding_rate(self, symbol: str) -> float:
        try:
            payload = await self._get("/fapi/v1/premiumIndex", {"symbol": symbol})
            return float(payload.get("lastFundingRate", 0.0))
        except (RuntimeError, ValueError, TypeError) as exc:
            logger.debug(f"Funding rate unavailable for {symbol}: {exc}")
            return 0.0

    async def all_funding_rates(self) -> dict[str, float]:
        try:
            payload = await self._get("/fapi/v1/premiumIndex", weight=10)
            return {item["symbol"]: float(item.get("lastFundingRate", 0.0)) for item in payload}
        except (RuntimeError, ValueError, TypeError) as exc:
            logger.debug(f"Funding rates unavailable: {exc}")
            return {}

    async def open_interest_hist(self, symbol: str, period: str = "15m", limit: int = 2) -> list[float]:
        """Return public USDⓈ-M OI value history (available for the last 30 days)."""
        allowed_periods = {"5m", "15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d"}
        if period not in allowed_periods:
            raise ValueError(f"Unsupported open-interest period: {period}")
        if not 1 <= limit <= 500:
            raise ValueError("Open-interest history limit must be between 1 and 500")
        try:
            payload = await self._get("/futures/data/openInterestHist", {
                "symbol": symbol, "period": period, "limit": limit,
            })
            return [float(row["sumOpenInterestValue"]) for row in payload]
        except (RuntimeError, ValueError, TypeError, KeyError) as exc:
            logger.debug(f"OI history unavailable for {symbol}: {exc}")
            return []

    async def funding_rate_history(self, symbol: str, limit: int = 3) -> list[dict[str, float]]:
        """Return public USDⓈ-M funding-rate history."""
        if not 1 <= limit <= 1000:
            raise ValueError("Funding history limit must be between 1 and 1000")
        try:
            payload = await self._get("/fapi/v1/fundingRate", {
                "symbol": symbol, "limit": limit,
            })
            return [
                {
                    "funding_time": float(row["fundingTime"]),
                    "funding_rate": float(row["fundingRate"]),
                }
                for row in payload
            ]
        except (RuntimeError, ValueError, TypeError, KeyError) as exc:
            logger.debug(f"Funding history unavailable for {symbol}: {exc}")
            return []

    async def build_symbol_state(self, symbol: str, quote_volume: float = 0.0,
                                 funding_rate: float | None = None,
                                 oi_history: list[float] | None = None) -> SymbolData:
        """Seed a symbol with 1000 historical 1m candles and derived 3m candles."""
        candles_1m = await self.klines(symbol, "1m", settings.HISTORICAL_KLINES)
        if len(candles_1m) < C.ATR_PERIOD + 1:
            raise ValueError(f"{symbol}: not enough historical candles")
        data: SymbolData = {
            "symbol": symbol,
            "market_type": "FUTURES",
            "candles_1m": candles_1m,
            "candles_3m": aggregate_candles(candles_1m, 3),
            "candles_5m": aggregate_candles(candles_1m, 5),
            "candles_15m": aggregate_candles(candles_1m, 15),
            "candles_1h": aggregate_candles(candles_1m, 60),
            "candles_4h": aggregate_candles(candles_1m, 240),
            "quote_volume_24h": quote_volume,
            "funding_rate": funding_rate if funding_rate is not None else await self.funding_rate(symbol),
            "order_book": await self.depth(symbol),
        }
        book = data["order_book"]
        if book.get("bids") and book.get("asks"):
            data["bids"] = book["bids"]
            data["asks"] = book["asks"]
            data["best_bid"] = max(float(level["price"]) for level in book["bids"])
            data["best_ask"] = min(float(level["price"]) for level in book["asks"])
        oi_history = oi_history or await self.open_interest_hist(symbol)
        if oi_history:
            data["oi"] = oi_history[-1]
            data["oi_15m_ago"] = oi_history[-2] if len(oi_history) > 1 else 0.0
            data["oi_source"] = "binance_rest"
            data["oi_history_updated_at_ms"] = int(time.time() * 1000)
        data["funding_history"] = await self.funding_rate_history(symbol)
        ind.calculate_all_indicators(data)
        return data

    async def build_symbol_state(self, symbol: str, quote_volume: float = 0.0,
                                 funding_rate: float | None = None,
                                 oi_history: list[float] | None = None) -> SymbolData:
        """Seed a symbol with historical 1m candles and derived candles."""
        candles_1m = await self.klines(symbol, "1m", settings.HISTORICAL_KLINES)
        if len(candles_1m) < C.ATR_PERIOD + 1:
            raise ValueError(f"{symbol}: not enough historical candles")
        data: SymbolData = {
            "symbol": symbol,
            "market_type": "FUTURES",
            "candles_1m": candles_1m,
            "candles_3m": aggregate_candles(candles_1m, 3),
            "candles_5m": aggregate_candles(candles_1m, 5),
            "candles_15m": aggregate_candles(candles_1m, 15),
            "candles_1h": aggregate_candles(candles_1m, 60),
            "candles_4h": aggregate_candles(candles_1m, 240),
            "quote_volume_24h": quote_volume,
            "funding_rate": funding_rate if funding_rate is not None else await self.funding_rate(symbol),
            "order_book": await self.depth(symbol),
        }
        book = data["order_book"]
        if book.get("bids") and book.get("asks"):
            data["bids"] = book["bids"]
            data["asks"] = book["asks"]
            data["best_bid"] = max(float(level["price"]) for level in book["bids"])
            data["best_ask"] = min(float(level["price"]) for level in book["asks"])
        oi_history = oi_history or await self.open_interest_hist(symbol)
        if oi_history:
            data["oi"] = oi_history[-1]
            data["oi_15m_ago"] = oi_history[0]
        ind.calculate_all_indicators(data)
        return data

    async def seed_universe(self, symbols: list[str]) -> dict[str, SymbolData]:
        """Seed all symbols with rate limiting to avoid Binance rate limits.

        Processes symbols in small batches with delays to avoid hitting
        Binance rate limits (429 errors).
        """
        volumes = await self.all_quote_volumes()
        fundings = await self.all_funding_rates()

        seeded: dict[str, SymbolData] = {}
        batch_size = 5  # Process 5 symbols at a time
        delay_between_symbols = 0.5  # Seconds between each symbol

        for i in range(0, len(symbols), batch_size):
            batch = symbols[i:i + batch_size]

            async def process_symbol(symbol: str) -> tuple[str, SymbolData] | None:
                try:
                    state = await self.build_symbol_state(
                        symbol, volumes.get(symbol, 0.0), fundings.get(symbol, 0.0)
                    )
                    return symbol, state
                except (RuntimeError, ValueError, aiohttp.ClientError) as exc:
                    logger.warning(f"Skipping {symbol} during seed: {exc}")
                    return None

            results = await asyncio.gather(*(process_symbol(s) for s in batch),
                                           return_exceptions=True)

            for result in results:
                if isinstance(result, tuple) and result[0] is not None:
                    symbol, state = result
                    seeded[symbol] = state

            # Wait between batches to avoid rate limits
            if i + batch_size < len(symbols):
                await asyncio.sleep(delay_between_symbols)

        logger.info(f"Seeded {len(seeded)} symbols successfully")
        return seeded


__all__ = ["BinanceREST"]
