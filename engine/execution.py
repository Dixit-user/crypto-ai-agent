"""Isolated live execution for Binance USDT-M perpetual futures.

Safety model
------------
* Execution is disabled by default. Enabling it requires explicit opt-in
  (``EXECUTION_ENABLED=true``) and the default mode is ``dry_run``.
* Non-dry-run execution defaults to Binance Futures testnet.
* Real-money orders additionally require
  ``EXECUTION_LIVE_CONFIRM=I_UNDERSTAND_LIVE_RISK`` and
  ``EXECUTION_API_KEY_HYGIENE_CONFIRMED=true``.
* A hard kill switch and daily-loss guard flatten positions and lock the bot
  for 24 hours. Position count and per-trade margin caps are hard-capped in
  code even when environment values are looser.
* Entry is maker-first (``LIMIT`` + ``GTX`` post-only) with a cancel timeout.
  Protective STOP_MARKET and TAKE_PROFIT_MARKET orders are submitted
  immediately after a fill using exchange ``stepSize`` / ``tickSize``.
* Fills and account changes come from the private User Data Stream
  (``ORDER_TRADE_UPDATE`` / ``ACCOUNT_UPDATE``). REST reconciliation runs
  every 30-60 seconds against ``positionRisk`` and ``openOrders``.

Importing or instantiating this module never places orders by itself.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import time
import uuid
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP, InvalidOperation
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import urlencode

import aiohttp

from config import constants as C
from config.settings import settings as default_settings
from utils.logger import logger


# --------------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------------- #
class ExecutionError(RuntimeError):
    """Base execution error."""


class ExecutionRejected(ExecutionError):
    """Pre-flight or exchange rejected the requested order."""


class SafetyLockError(ExecutionError):
    """Execution is blocked by the kill switch or the 24h safety lock."""


class BinanceAPIError(ExecutionError):
    """Private Binance REST API returned an error payload."""

    def __init__(self, status: int, code: int | None = None, message: str = "",
                 retry_after: float | None = None) -> None:
        self.status = int(status)
        self.code = code
        self.message = message or f"HTTP {status}"
        self.retry_after = retry_after
        super().__init__(f"Binance API error {status} ({code}): {self.message}")


class RateLimitError(BinanceAPIError):
    """HTTP 429 or 418 from Binance."""


# --------------------------------------------------------------------------- #
# Precision helpers (Decimal based to avoid -1111 Precision errors)
# --------------------------------------------------------------------------- #
def _decimal(value: Any) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ExecutionRejected(f"Invalid numeric value: {value!r}") from exc


def _step_decimals(step: Decimal) -> int:
    exponent = step.normalize().as_tuple().exponent
    return max(0, -int(exponent))


def format_step_value(value: Any, step: Any, rounding: str = ROUND_DOWN) -> str:
    """Quantize ``value`` to an exchange step and return a clean string.

    Truncation (ROUND_DOWN) is used for position sizes so the bot never sends
    more quantity than intended. Prices round half-up to the nearest tick.
    """
    step_d = _decimal(step)
    value_d = _decimal(value)
    if step_d <= 0:
        raise ExecutionRejected("Exchange step size/tick size must be positive")
    units = (value_d / step_d).to_integral_value(rounding=rounding)
    quantized = units * step_d
    decimals = _step_decimals(step_d)
    if decimals:
        return f"{quantized:.{decimals}f}"
    return f"{quantized:.0f}"


def round_to_step(value: Any, step: Any, rounding: str = ROUND_DOWN) -> float:
    return float(format_step_value(value, step, rounding))


def round_price(value: Any, tick_size: Any) -> float:
    return round_to_step(value, tick_size, ROUND_HALF_UP)


def floor_quantity(value: Any, step_size: Any) -> float:
    return round_to_step(value, step_size, ROUND_DOWN)


# --------------------------------------------------------------------------- #
# Exchange symbol rules
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class SymbolRules:
    symbol: str
    tick_size: float
    step_size: float
    min_qty: float
    max_qty: float = 1_000_000_000.0
    min_notional: float = 0.0
    price_precision: int = 8
    quantity_precision: int = 8

    @classmethod
    def from_exchange_info(cls, payload: dict[str, Any], symbol: str) -> "SymbolRules":
        wanted = str(symbol).upper()
        for item in payload.get("symbols", []):
            if str(item.get("symbol", "")).upper() != wanted:
                continue
            filters = {f.get("filterType"): f for f in item.get("filters", [])}
            price_filter = filters.get("PRICE_FILTER", {})
            lot_filter = filters.get("LOT_SIZE", {})
            market_lot = filters.get("MARKET_LOT_SIZE", {})
            notional_filter = filters.get("MIN_NOTIONAL") or filters.get("NOTIONAL") or {}
            tick_size = float(price_filter.get("tickSize", 0.0001) or 0.0001)
            step_size = float(lot_filter.get("stepSize", 0.001) or 0.001)
            min_qty = float(lot_filter.get("minQty", 0.0) or 0.0)
            max_qty = float(
                market_lot.get("maxQty") or lot_filter.get("maxQty") or 1_000_000_000.0
            )
            min_notional = float(
                notional_filter.get("notional")
                or notional_filter.get("minNotional")
                or item.get("minNotional")
                or 0.0
            )
            return cls(
                symbol=wanted,
                tick_size=tick_size,
                step_size=step_size,
                min_qty=min_qty,
                max_qty=max_qty,
                min_notional=min_notional,
                price_precision=int(item.get("pricePrecision", 8) or 8),
                quantity_precision=int(item.get("quantityPrecision", 8) or 8),
            )
        raise ExecutionRejected(f"Symbol {wanted} not found in Binance futures exchangeInfo")


# --------------------------------------------------------------------------- #
# Signed private REST client
# --------------------------------------------------------------------------- #
class BinanceFuturesPrivateClient:
    """Minimal signed REST client for Binance USDⓈ-M Futures."""

    def __init__(
        self,
        api_key: str = "",
        api_secret: str = "",
        *,
        testnet: bool = True,
        base_url: str | None = None,
        session: aiohttp.ClientSession | None = None,
        timeout: float = 15.0,
        recv_window: int = 5000,
        on_rate_limit: Callable[[int, str, float | None], Awaitable[None]] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.api_key = api_key
        self.api_secret = api_secret
        resolved_base = base_url or (
            C.BINANCE_FUTURES_TESTNET_REST if testnet else C.BINANCE_FUTURES_REST
        )
        self.base_url = resolved_base.rstrip("/")
        self._session = session
        self._owns_session = session is None
        self._timeout = float(timeout)
        self.recv_window = int(recv_window)
        self._on_rate_limit = on_rate_limit
        self._clock = clock or time.time

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self._timeout)
            )
            self._owns_session = True
        return self._session

    async def close(self) -> None:
        if self._owns_session and self._session is not None and not self._session.closed:
            await self._session.close()

    # -- signing / request -------------------------------------------------- #
    def sign_query(self, params: dict[str, Any]) -> str:
        query = self._encode_params(params)
        signature = hmac.new(
            self.api_secret.encode("utf-8"),
            query.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return f"{query}&signature={signature}"

    @staticmethod
    def _encode_params(params: dict[str, Any]) -> str:
        clean: dict[str, Any] = {}
        for key, value in params.items():
            if value is None:
                continue
            if isinstance(value, bool):
                clean[key] = "true" if value else "false"
            else:
                clean[key] = value
        return urlencode(clean, doseq=True)

    async def _emit_rate_limit(self, status: int, endpoint: str,
                               retry_after: float | None) -> None:
        if self._on_rate_limit is None:
            return
        try:
            await self._on_rate_limit(status, endpoint, retry_after)
        except Exception as exc:  # noqa: BLE001 - alert callbacks must never mask the ban
            logger.warning(f"Rate-limit alert callback failed: {exc}")

    async def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        signed: bool = False,
        api_key_header: bool = False,
    ) -> Any:
        payload = dict(params or {})
        headers: dict[str, str] = {}
        if signed:
            payload.setdefault("recvWindow", self.recv_window)
            payload["timestamp"] = int(self._clock() * 1000)
            headers["X-MBX-APIKEY"] = self.api_key
            query = self.sign_query(payload)
        else:
            if api_key_header:
                headers["X-MBX-APIKEY"] = self.api_key
            query = self._encode_params(payload)
        url = f"{self.base_url}{path}" + (f"?{query}" if query else "")
        session = await self._get_session()
        try:
            async with session.request(method, url, headers=headers) as response:
                text = await response.text()
                if response.status in (429, 418):
                    retry_header = response.headers.get("Retry-After")
                    try:
                        retry_after = float(retry_header) if retry_header else None
                    except (TypeError, ValueError):
                        retry_after = None
                    await self._emit_rate_limit(response.status, path, retry_after)
                    raise RateLimitError(response.status, message=text[:300],
                                         retry_after=retry_after)
                if response.status >= 400:
                    code: int | None = None
                    message = text[:300]
                    try:
                        body = json.loads(text) if text else {}
                        code = int(body.get("code")) if body.get("code") is not None else None
                        message = str(body.get("msg", message))
                    except (ValueError, TypeError, AttributeError):
                        pass
                    raise BinanceAPIError(response.status, code, message)
                if not text:
                    return {}
                return json.loads(text)
        except aiohttp.ClientError as exc:
            raise ExecutionError(f"HTTP error calling {path}: {exc}") from exc

    # -- public / user data ------------------------------------------------ #
    async def exchange_info(self) -> dict[str, Any]:
        return await self._request("GET", "/fapi/v1/exchangeInfo")

    async def listen_key_create(self) -> dict[str, Any]:
        return await self._request("POST", "/fapi/v1/listenKey", api_key_header=True)

    async def listen_key_keepalive(self) -> dict[str, Any]:
        return await self._request("PUT", "/fapi/v1/listenKey", api_key_header=True)

    async def listen_key_delete(self) -> dict[str, Any]:
        return await self._request("DELETE", "/fapi/v1/listenKey", api_key_header=True)

    # -- private account / orders ------------------------------------------ #
    async def _v3_or_v2(self, v3_path: str, v2_path: str,
                        params: dict[str, Any] | None = None) -> Any:
        """Use Binance's v3 account endpoints with a v2 fallback."""
        try:
            return await self._request("GET", v3_path, params=params, signed=True)
        except BinanceAPIError as exc:
            if exc.status not in (404, 410):
                raise
            return await self._request("GET", v2_path, params=params, signed=True)

    async def account(self) -> dict[str, Any]:
        return await self._v3_or_v2("/fapi/v3/account", "/fapi/v2/account")

    async def position_risk(self, symbol: str | None = None) -> list[dict[str, Any]]:
        params = {"symbol": symbol} if symbol else None
        return await self._v3_or_v2(
            "/fapi/v3/positionRisk", "/fapi/v2/positionRisk", params=params
        )

    async def open_orders(self, symbol: str | None = None) -> list[dict[str, Any]]:
        params = {"symbol": symbol} if symbol else None
        return await self._request("GET", "/fapi/v1/openOrders", params=params, signed=True)

    async def place_order(self, **params: Any) -> dict[str, Any]:
        return await self._request("POST", "/fapi/v1/order", params=params, signed=True)

    async def cancel_order(self, symbol: str, *, order_id: str | int | None = None,
                           client_order_id: str | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"symbol": symbol}
        if order_id is not None:
            params["orderId"] = order_id
        if client_order_id is not None:
            params["origClientOrderId"] = client_order_id
        return await self._request("DELETE", "/fapi/v1/order", params=params, signed=True)

    async def cancel_all_open_orders(self, symbol: str) -> Any:
        return await self._request(
            "DELETE", "/fapi/v1/allOpenOrders", params={"symbol": symbol}, signed=True
        )

    async def set_leverage(self, symbol: str, leverage: int) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/fapi/v1/leverage",
            params={"symbol": symbol, "leverage": int(leverage)},
            signed=True,
        )


# --------------------------------------------------------------------------- #
# Safety guard: hard kill switch, daily loss lock, position/margin caps
# --------------------------------------------------------------------------- #
class SafetyGuard:
    """Hard-coded risk limits independent of exchange connectivity."""

    def __init__(
        self,
        *,
        state_path: str,
        max_daily_loss_pct: float = C.DEFAULT_MAX_DAILY_LOSS_PCT,
        max_open_positions: int = 2,
        max_margin_per_trade_pct: float = 10.0,
        lock_hours: int = C.EXECUTION_LOCK_HOURS,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.state_path = Path(state_path)
        self.clock = clock or time.time
        # Hard caps cannot be relaxed by env/settings.
        self.max_daily_loss_pct = max(
            0.1, min(abs(float(max_daily_loss_pct)), C.HARD_MAX_DAILY_LOSS_PCT)
        )
        self.max_open_positions = max(
            1, min(int(max_open_positions), C.HARD_MAX_OPEN_POSITIONS)
        )
        self.max_margin_per_trade_pct = max(
            0.1, min(abs(float(max_margin_per_trade_pct)), C.HARD_MAX_MARGIN_PER_TRADE_PCT)
        )
        self.lock_hours = int(lock_hours)
        self.kill_switch = False
        self.locked_until: float = 0.0
        self.lock_reason: str = ""
        self.day_key: str = ""
        self.day_start_equity: float = 0.0
        self.realized_pnl_today: float = 0.0
        self.lock_events: int = 0
        self._load()

    # -- persistence -------------------------------------------------------- #
    def _load(self) -> None:
        if not self.state_path.exists():
            return
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning(f"Could not load execution safety state: {exc}")
            return
        self.kill_switch = bool(data.get("kill_switch", False))
        self.locked_until = float(data.get("locked_until", 0.0) or 0.0)
        self.lock_reason = str(data.get("lock_reason", "") or "")
        self.day_key = str(data.get("day_key", "") or "")
        self.day_start_equity = float(data.get("day_start_equity", 0.0) or 0.0)
        self.realized_pnl_today = float(data.get("realized_pnl_today", 0.0) or 0.0)
        self.lock_events = int(data.get("lock_events", 0) or 0)

    def save(self) -> None:
        payload = {
            "kill_switch": self.kill_switch,
            "locked_until": self.locked_until,
            "lock_reason": self.lock_reason,
            "day_key": self.day_key,
            "day_start_equity": self.day_start_equity,
            "realized_pnl_today": self.realized_pnl_today,
            "lock_events": self.lock_events,
        }
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
            temp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            temp.replace(self.state_path)
        except OSError as exc:
            logger.warning(f"Could not save execution safety state: {exc}")

    # -- lock state --------------------------------------------------------- #
    def is_locked(self, now: float | None = None) -> bool:
        now = self.clock() if now is None else now
        if self.locked_until > now:
            return True
        if self.locked_until and self.locked_until <= now:
            self.locked_until = 0.0
            self.lock_reason = ""
            self.save()
        return False

    def locked_until_iso(self) -> str | None:
        if self.locked_until <= 0:
            return None
        return datetime.fromtimestamp(self.locked_until, tz=timezone.utc).isoformat()

    def activate_lock(self, reason: str, *, hours: float | None = None,
                      now: float | None = None) -> float:
        now = self.clock() if now is None else now
        duration_hours = self.lock_hours if hours is None else float(hours)
        self.locked_until = max(self.locked_until, now + duration_hours * 3600.0)
        self.lock_reason = reason
        self.lock_events += 1
        self.save()
        return self.locked_until

    def clear_lock(self) -> None:
        """Explicit operator reset; never called automatically before expiry."""
        self.locked_until = 0.0
        self.lock_reason = ""
        self.kill_switch = False
        self.save()

    # -- daily equity / loss ------------------------------------------------ #
    def _today_key(self, now: float) -> str:
        return datetime.fromtimestamp(now, tz=timezone.utc).strftime("%Y-%m-%d")

    def reset_day(self, equity: float, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        key = self._today_key(now)
        if key != self.day_key or self.day_start_equity <= 0:
            self.day_key = key
            self.day_start_equity = float(equity) if equity > 0 else 0.0
            self.realized_pnl_today = 0.0
            self.save()

    def update_equity(self, equity: float, now: float | None = None) -> tuple[bool, str]:
        """Check daily loss against day-start equity. Returns (newly_locked, reason)."""
        now = self.clock() if now is None else now
        if equity <= 0:
            reason = f"Equity depleted ({equity:.2f} USDT)"
            if not self.is_locked(now):
                self.activate_lock(reason, now=now)
                return True, reason
            return False, reason
        self.reset_day(equity, now)
        if self.day_start_equity <= 0:
            return False, ""
        drawdown_pct = (float(equity) - self.day_start_equity) / self.day_start_equity * 100.0
        if drawdown_pct <= -self.max_daily_loss_pct:
            reason = (
                f"Daily loss limit hit ({drawdown_pct:.2f}% <= "
                f"-{self.max_daily_loss_pct:.2f}%)"
            )
            if not self.is_locked(now):
                self.activate_lock(reason, now=now)
                return True, reason
            return False, reason
        return False, ""

    def record_realized_pnl(self, realized_pnl: float) -> None:
        if realized_pnl:
            self.realized_pnl_today += float(realized_pnl)
            self.save()

    # -- entry gate --------------------------------------------------------- #
    def check_entry(self, open_positions: int, balance: float,
                    required_margin: float) -> tuple[bool, str]:
        if self.kill_switch:
            return False, "Kill switch is enabled"
        if self.is_locked():
            return False, f"Safety lock active: {self.lock_reason}"
        if open_positions >= self.max_open_positions:
            return False, (
                f"Max open positions reached ({open_positions}/{self.max_open_positions})"
            )
        if balance <= 0:
            return False, "Account balance is not positive"
        if required_margin <= 0:
            return False, "Required margin is not positive"
        margin_cap = balance * self.max_margin_per_trade_pct / 100.0
        if required_margin > margin_cap + 1e-9:
            return False, (
                f"Required margin {required_margin:.4f} USDT exceeds "
                f"{self.max_margin_per_trade_pct:.1f}% cap ({margin_cap:.4f} USDT)"
            )
        return True, "OK"

    def status(self) -> dict[str, Any]:
        return {
            "kill_switch": self.kill_switch,
            "locked": self.is_locked(),
            "locked_until": self.locked_until_iso(),
            "lock_reason": self.lock_reason,
            "max_daily_loss_pct": self.max_daily_loss_pct,
            "max_open_positions": self.max_open_positions,
            "max_margin_per_trade_pct": self.max_margin_per_trade_pct,
            "day_key": self.day_key,
            "day_start_equity": self.day_start_equity,
            "realized_pnl_today": self.realized_pnl_today,
            "lock_events": self.lock_events,
        }


# --------------------------------------------------------------------------- #
# State dataclasses
# --------------------------------------------------------------------------- #
@dataclass
class OrderState:
    symbol: str
    side: str
    type: str
    role: str
    quantity: float
    price: float = 0.0
    stop_price: float = 0.0
    client_order_id: str = ""
    order_id: str = ""
    status: str = "NEW"
    filled_qty: float = 0.0
    avg_price: float = 0.0
    reduce_only: bool = False
    close_position: bool = False
    intent_id: str = ""
    created_at: str = ""

    @property
    def is_open(self) -> bool:
        return self.status in {"NEW", "PARTIALLY_FILLED"}

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PositionState:
    symbol: str
    side: str
    quantity: float
    entry_price: float
    leverage: float = 5.0
    stop_loss: float = 0.0
    target_1: float = 0.0
    target_2: float = 0.0
    source: str = "bot"
    intent_id: str = ""
    margin: float = 0.0
    opened_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TradeIntent:
    symbol: str
    direction: str
    entry_price: float
    stop_loss: float
    target_1: float
    target_2: float
    quantity: float
    leverage: float
    intent_id: str
    entry_mode: str = "LIMIT"
    margin_required: float = 0.0
    signal_id: str = ""

    def __post_init__(self) -> None:
        self.symbol = str(self.symbol).upper()
        self.direction = str(self.direction).upper()
        self.entry_mode = str(self.entry_mode).upper()
        self.intent_id = str(self.intent_id)


@dataclass
class ReconcileReport:
    positions_added: list[str] = field(default_factory=list)
    positions_removed: list[str] = field(default_factory=list)
    positions_updated: list[str] = field(default_factory=list)
    orders_added: list[str] = field(default_factory=list)
    orders_removed: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    exchange_positions: int = 0
    exchange_orders: int = 0

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["positions_added"] = len(self.positions_added)
        data["positions_removed"] = len(self.positions_removed)
        data["positions_updated"] = len(self.positions_updated)
        data["orders_added"] = len(self.orders_added)
        data["orders_removed"] = len(self.orders_removed)
        return data


def validate_intent(intent: TradeIntent, max_leverage: float = C.MAX_LEVERAGE) -> None:
    """Raise ExecutionRejected when intent levels or sizing are invalid."""
    if intent.direction not in {"LONG", "SHORT"}:
        raise ExecutionRejected(f"Invalid direction: {intent.direction}")
    if intent.entry_mode not in {"LIMIT", "MARKET"}:
        raise ExecutionRejected(f"Invalid entry mode: {intent.entry_mode}")
    for label, value in (
        ("entry", intent.entry_price), ("stop_loss", intent.stop_loss),
        ("target_1", intent.target_1), ("target_2", intent.target_2),
        ("quantity", intent.quantity), ("leverage", intent.leverage),
    ):
        if float(value) <= 0:
            raise ExecutionRejected(f"{label} must be positive")
    if float(intent.leverage) > float(max_leverage) + 1e-9:
        raise ExecutionRejected(
            f"Leverage {intent.leverage:.2f}x exceeds max {max_leverage:.2f}x"
        )
    if intent.direction == "LONG":
        if not (intent.stop_loss < intent.entry_price < intent.target_1 <= intent.target_2):
            raise ExecutionRejected(
                "LONG levels must satisfy stop_loss < entry < target_1 <= target_2"
            )
    else:
        if not (intent.stop_loss > intent.entry_price > intent.target_1 >= intent.target_2):
            raise ExecutionRejected(
                "SHORT levels must satisfy stop_loss > entry > target_1 >= target_2"
            )


# --------------------------------------------------------------------------- #
# User Data Stream (listenKey + ORDER_TRADE_UPDATE / ACCOUNT_UPDATE)
# --------------------------------------------------------------------------- #
class UserDataStream:
    """Private account stream with listenKey lifecycle and reconnect alerts."""

    def __init__(
        self,
        client: Any,
        *,
        on_order_update: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        on_account_update: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        on_disconnect: Callable[[str, Any, int], Awaitable[None]] | None = None,
        ws_base_url: str = C.BINANCE_FUTURES_WS,
        connector: Callable[..., Any] | None = None,
        keepalive_interval: float = 25 * 60.0,
    ) -> None:
        self.client = client
        self.on_order_update = on_order_update
        self.on_account_update = on_account_update
        self.on_disconnect = on_disconnect
        self.ws_base_url = ws_base_url.rstrip("/")
        self.connector = connector
        self.keepalive_interval = float(keepalive_interval)
        self.listen_key: str | None = None
        self.running = False
        self.connected = False
        self._task: asyncio.Task[Any] | None = None
        self._keepalive_task: asyncio.Task[Any] | None = None

    async def start(self) -> None:
        if self.running:
            return
        self.running = True
        await self._refresh_listen_key()
        self._task = asyncio.create_task(self._run(), name="binance-user-data-stream")

    async def _refresh_listen_key(self) -> str:
        payload = await self.client.listen_key_create()
        listen_key = payload.get("listenKey") or payload.get("listen_key")
        if not listen_key:
            raise ExecutionError("Binance listenKey response did not include listenKey")
        self.listen_key = str(listen_key)
        return self.listen_key

    async def _keepalive_loop(self) -> None:
        while self.running and self.connected:
            await asyncio.sleep(self.keepalive_interval)
            if not self.running:
                break
            try:
                await self.client.listen_key_keepalive()
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"listenKey keepalive failed: {exc}")

    async def _run(self) -> None:
        backoff = 1.0
        attempt = 0
        while self.running:
            if not self.listen_key:
                try:
                    await self._refresh_listen_key()
                except Exception as exc:  # noqa: BLE001
                    attempt += 1
                    await self._report_disconnect("user_data:listenKey", exc, attempt)
                    await asyncio.sleep(backoff)
                    backoff = min(backoff * 2, 60.0)
                    continue
            url = f"{self.ws_base_url}/ws/{self.listen_key}"
            connector = self.connector
            try:
                if connector is None:
                    import websockets

                    connector = websockets.connect
                async with connector(
                    url,
                    ping_interval=20,
                    ping_timeout=60,
                    close_timeout=10,
                    open_timeout=30,
                    max_size=2**22,
                ) as socket:
                    self.connected = True
                    attempt = 0
                    backoff = 1.0
                    logger.info("Binance user data stream connected")
                    self._keepalive_task = asyncio.create_task(self._keepalive_loop())
                    try:
                        async for raw in socket:
                            if not self.running:
                                break
                            try:
                                await self.handle_raw(raw)
                            except Exception as exc:  # noqa: BLE001
                                logger.debug(f"Bad user data message: {exc}")
                    finally:
                        self.connected = False
                        if self._keepalive_task:
                            self._keepalive_task.cancel()
                            with suppress(Exception):
                                await self._keepalive_task
                            self._keepalive_task = None
                if self.running:
                    raise ConnectionError("Binance user data stream closed unexpectedly")
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                attempt += 1
                self.connected = False
                logger.warning(f"User data stream disconnected ({exc}); retry #{attempt}")
                await self._report_disconnect("user_data", exc, attempt)
                # Refresh the key on reconnect; Binance may have expired it.
                self.listen_key = None
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60.0)

    async def _report_disconnect(self, stream: str, exc: Any, attempt: int) -> None:
        if self.on_disconnect is None:
            return
        try:
            await self.on_disconnect(stream, exc, attempt)
        except Exception as alert_exc:  # noqa: BLE001
            logger.warning(f"Disconnect callback failed: {alert_exc}")

    async def handle_raw(self, raw: str | bytes) -> None:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        await self.handle_message(json.loads(raw))

    async def handle_message(self, message: dict[str, Any]) -> None:
        event = message.get("e") or message.get("event")
        if event == "listenKeyExpired":
            logger.warning("Binance listenKey expired; refreshing")
            self.listen_key = None
            return
        if event == "ORDER_TRADE_UPDATE":
            order = message.get("o", {})
            if self.on_order_update:
                await self.on_order_update(order)
            return
        if event == "ACCOUNT_UPDATE":
            account = message.get("a", {})
            if self.on_account_update:
                await self.on_account_update(account)

    async def stop(self) -> None:
        self.running = False
        self.connected = False
        for task in (self._keepalive_task, self._task):
            if task and not task.done():
                task.cancel()
        for task in (self._keepalive_task, self._task):
            if task:
                with suppress(Exception):
                    await task
        self._task = None
        self._keepalive_task = None
        if self.listen_key:
            with suppress(Exception):
                await self.client.listen_key_delete()
        self.listen_key = None


# --------------------------------------------------------------------------- #
# Execution engine
# --------------------------------------------------------------------------- #
class ExecutionEngine:
    """Opt-in Binance USDT-M futures execution with hard safety guards."""

    def __init__(
        self,
        *,
        config: Any = default_settings,
        client: Any | None = None,
        alerts: Any | None = None,
        guard: SafetyGuard | None = None,
        event_recorder: Callable[[str, dict[str, Any]], Awaitable[None] | None] | None = None,
        clock: Callable[[], float] | None = None,
        connector: Callable[..., Any] | None = None,
    ) -> None:
        self.config = config
        self.enabled = bool(getattr(config, "EXECUTION_ENABLED", False))
        self.dry_run = bool(getattr(config, "EXECUTION_DRY_RUN", True))
        self.testnet = bool(
            getattr(config, "EXECUTION_TESTNET", True)
            or getattr(config, "BINANCE_TESTNET", False)
        )
        self.clock = clock or time.time
        self.alerts = alerts
        self.event_recorder = event_recorder
        self._owns_client = client is None
        self.client = client or BinanceFuturesPrivateClient(
            api_key=str(getattr(config, "BINANCE_API_KEY", "")),
            api_secret=str(getattr(config, "BINANCE_API_SECRET", "")),
            testnet=self.testnet,
            on_rate_limit=self._on_rate_limit,
            clock=self.clock,
        )
        state_path = str(getattr(config, "EXECUTION_STATE_PATH", "reports/execution_state.json"))
        self.guard = guard or SafetyGuard(
            state_path=state_path,
            max_daily_loss_pct=float(
                getattr(config, "EXECUTION_MAX_DAILY_LOSS_PCT", C.DEFAULT_MAX_DAILY_LOSS_PCT)
            ),
            max_open_positions=int(getattr(config, "EXECUTION_MAX_OPEN_POSITIONS", 2)),
            max_margin_per_trade_pct=float(
                getattr(config, "EXECUTION_MAX_MARGIN_PER_TRADE_PCT", 10.0)
            ),
            clock=self.clock,
        )
        self.positions: dict[str, PositionState] = {}
        self.orders: dict[str, OrderState] = {}
        self._orders_by_exchange_id: dict[str, OrderState] = {}
        self._rules: dict[str, SymbolRules] = {}
        self._intents: dict[str, dict[str, Any]] = {}
        self._timeout_tasks: dict[str, asyncio.Task[Any]] = {}
        self._tasks: list[asyncio.Task[Any]] = []
        self._state_lock = asyncio.Lock()
        self.balance = float(getattr(config, "ACCOUNT_BALANCE_USDT", 10_000.0))
        self.available_balance = float(
            getattr(config, "AVAILABLE_MARGIN_USDT", 2_000.0) or self.balance
        )
        self._runtime_state_path = Path(state_path + ".runtime.json")
        self._load_runtime_state()
        ws_url = C.BINANCE_FUTURES_TESTNET_WS if self.testnet else C.BINANCE_FUTURES_WS
        self.user_stream = UserDataStream(
            self.client,
            on_order_update=self.handle_order_update,
            on_account_update=self.handle_account_update,
            on_disconnect=self._on_ws_disconnect,
            ws_base_url=ws_url,
            connector=connector,
        )

    # ------------------------------------------------------------------ #
    # Runtime state / lifecycle
    # ------------------------------------------------------------------ #
    def _load_runtime_state(self) -> None:
        if not self._runtime_state_path.exists():
            return
        try:
            data = json.loads(self._runtime_state_path.read_text(encoding="utf-8"))
            self._intents = dict(data.get("intents", {}))
        except (OSError, ValueError) as exc:
            logger.warning(f"Could not load execution runtime state: {exc}")

    def _save_runtime_state(self) -> None:
        try:
            self._runtime_state_path.parent.mkdir(parents=True, exist_ok=True)
            temp = self._runtime_state_path.with_suffix(".tmp")
            temp.write_text(
                json.dumps({"intents": self._intents}, indent=2, default=str),
                encoding="utf-8",
            )
            temp.replace(self._runtime_state_path)
        except OSError as exc:
            logger.warning(f"Could not save execution runtime state: {exc}")

    async def _record_event(self, event_type: str, payload: dict[str, Any]) -> None:
        if self.event_recorder is None:
            return
        try:
            result = self.event_recorder(event_type, payload)
            if asyncio.iscoroutine(result):
                await result
        except Exception as exc:  # noqa: BLE001 - persistence must not block execution
            logger.debug(f"Execution event persistence failed: {exc}")

    async def _alert(self, method_name: str, *args: Any, **kwargs: Any) -> None:
        if self.alerts is None:
            return
        callback = getattr(self.alerts, method_name, None)
        if callback is None:
            return
        try:
            result = callback(*args, **kwargs)
            if asyncio.iscoroutine(result):
                await result
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Execution alert {method_name} failed: {exc}")

    async def _on_rate_limit(self, status: int, endpoint: str,
                             retry_after: float | None) -> None:
        logger.error(f"Binance rate limit {status} on {endpoint} (retry_after={retry_after})")
        await self._alert("notify_rate_limit", status, endpoint, retry_after)

    async def _on_ws_disconnect(self, stream: str, reason: Any, attempt: int) -> None:
        logger.warning(f"User data stream disconnect: {stream} ({reason}), attempt {attempt}")
        await self._alert("notify_websocket_disconnect", stream, reason, attempt)

    async def verify_account(self) -> dict[str, Any]:
        """Read futures account and refuse to trade if the account cannot trade."""
        account = await self.client.account()
        if account and account.get("canTrade") is False:
            raise ExecutionRejected("Binance futures account has canTrade=false")
        for asset in account.get("assets", []) or []:
            if str(asset.get("asset", "")).upper() == "USDT":
                if asset.get("walletBalance") is not None:
                    self.balance = float(asset["walletBalance"])
                if asset.get("availableBalance") is not None:
                    self.available_balance = float(asset["availableBalance"])
                break
        if not self.testnet and not self.dry_run:
            if not bool(getattr(self.config, "EXECUTION_API_KEY_HYGIENE_CONFIRMED", False)):
                raise ExecutionRejected(
                    "Live execution blocked: confirm API key hygiene "
                    "(futures-only, withdrawals disabled, VPS IP whitelist)"
                )
        if self.balance > 0:
            locked, reason = self.guard.update_equity(self.balance)
            if locked:
                await self._handle_guard_lock(reason)
        return account

    async def _handle_guard_lock(self, reason: str) -> None:
        async with self._state_lock:
            await self._handle_guard_lock_locked(reason)

    async def start(self) -> None:
        if not self.enabled:
            logger.info("Execution engine disabled (EXECUTION_ENABLED=false)")
            return
        if self.dry_run:
            logger.info("Execution engine started in DRY-RUN mode (no orders will be sent)")
            return
        await self.verify_account()
        await self.user_stream.start()
        self._tasks.append(
            asyncio.create_task(self.reconciliation_loop(), name="execution-reconcile")
        )
        logger.info(
            f"Execution engine started ({'TESTNET' if self.testnet else 'LIVE'}); "
            f"reconcile every {self.reconcile_interval_seconds}s"
        )

    async def stop(self) -> None:
        pending: list[asyncio.Task[Any]] = []
        for task in self._timeout_tasks.values():
            if not task.done():
                task.cancel()
                pending.append(task)
        self._timeout_tasks.clear()
        for task in self._tasks:
            if not task.done():
                task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        await self.user_stream.stop()
        if self._owns_client and hasattr(self.client, "close"):
            with suppress(Exception):
                await self.client.close()

    # ------------------------------------------------------------------ #
    # Config helpers / rules / intent construction
    # ------------------------------------------------------------------ #
    @property
    def reconcile_interval_seconds(self) -> int:
        value = int(getattr(self.config, "EXECUTION_RECONCILE_SECONDS", C.RECONCILE_INTERVAL_SECONDS))
        return max(30, min(60, value))

    @property
    def max_leverage(self) -> float:
        configured = float(getattr(self.config, "MAX_LEVERAGE", C.MAX_LEVERAGE))
        return max(1.0, min(configured, C.MAX_LEVERAGE))

    def _client_order_id(self, intent_id: str, leg: str, generation: int = 0) -> str:
        digest = hashlib.sha1(f"{intent_id}:{leg}".encode("utf-8")).hexdigest()[:12]
        suffix = "" if generation == 0 else str(generation)
        return f"ca-{leg}{suffix}-{digest}"[:36]

    async def ensure_symbol_rules(self, symbol: str, *, refresh: bool = False) -> SymbolRules:
        symbol = str(symbol).upper()
        if not refresh and symbol in self._rules:
            return self._rules[symbol]
        payload = await self.client.exchange_info()
        rules = SymbolRules.from_exchange_info(payload, symbol)
        self._rules[symbol] = rules
        return rules

    def build_intent(self, signal: dict[str, Any], *, balance: float | None = None) -> TradeIntent:
        """Convert a published signal into a margin-capped TradeIntent."""
        symbol = str(signal.get("symbol", "")).upper()
        direction = str(signal.get("direction", "")).upper()
        if not symbol or direction not in {"LONG", "SHORT"}:
            raise ExecutionRejected("Signal must include symbol and LONG/SHORT direction")
        zone = signal.get("entry_zone") or {}
        entry = signal.get("entry")
        if entry in (None, "", 0, 0.0):
            try:
                low = float(zone.get("min", 0.0))
                high = float(zone.get("max", 0.0))
                entry = (low + high) / 2.0 if low > 0 and high > 0 else 0.0
            except (TypeError, ValueError):
                entry = 0.0
        try:
            entry_price = float(entry or 0.0)
            stop_loss = float(signal.get("stop_loss", 0.0) or 0.0)
            target_1 = float(signal.get("target_1", 0.0) or 0.0)
            target_2 = float(signal.get("target_2", 0.0) or 0.0)
        except (TypeError, ValueError) as exc:
            raise ExecutionRejected(f"Invalid signal price fields: {exc}") from exc
        if entry_price <= 0:
            raise ExecutionRejected("Signal has no usable entry price")
        account_balance = float(
            balance if balance is not None else (
                self.available_balance if self.available_balance > 0 else self.balance
            )
        )
        if account_balance <= 0:
            raise ExecutionRejected("Account balance is not positive")
        leverage = float(
            signal.get("leverage")
            or getattr(self.config, "EXECUTION_DEFAULT_LEVERAGE", 5.0)
        )
        leverage = max(1.0, min(leverage, self.max_leverage))
        position_size = float(signal.get("position_size_usdt") or 0.0)
        distance = abs(entry_price - stop_loss)
        if position_size > 0:
            quantity = position_size / entry_price
        elif distance > 0:
            risk_pct = float(getattr(self.config, "RISK_PER_TRADE_PCT", 1.0))
            risk_amount = account_balance * risk_pct / 100.0
            quantity = risk_amount / distance
        else:
            raise ExecutionRejected("Signal has neither position size nor stop distance")
        # Fixed % margin/capital cap (hard-capped inside SafetyGuard too).
        margin_cap = account_balance * self.guard.max_margin_per_trade_pct / 100.0
        max_notional = margin_cap * leverage
        if quantity * entry_price > max_notional:
            quantity = max_notional / entry_price
        if quantity <= 0:
            raise ExecutionRejected("Calculated quantity is not positive")
        intent_id = str(signal.get("signal_id") or "").strip()
        if not intent_id:
            intent_id = f"{symbol}-{direction}-{uuid.uuid4().hex[:16]}"
        return TradeIntent(
            symbol=symbol,
            direction=direction,
            entry_price=entry_price,
            stop_loss=stop_loss,
            target_1=target_1,
            target_2=target_2,
            quantity=quantity,
            leverage=leverage,
            intent_id=intent_id,
            entry_mode=str(getattr(self.config, "EXECUTION_ENTRY_ORDER_TYPE", "LIMIT")).upper(),
            margin_required=quantity * entry_price / leverage,
            signal_id=str(signal.get("signal_id", "") or ""),
        )

    async def execute_signal(self, signal: dict[str, Any]) -> dict[str, Any]:
        if not self.enabled:
            return {"status": "DISABLED", "reason": "EXECUTION_ENABLED=false"}
        try:
            intent = self.build_intent(signal)
        except ExecutionRejected as exc:
            await self._alert(
                "notify_order_rejection",
                {"symbol": signal.get("symbol"), "side": signal.get("direction"),
                 "type": "SIGNAL", "role": "intent"},
                str(exc),
            )
            return {"status": "REJECTED", "reason": str(exc)}
        return await self.submit_intent(intent)

    # ------------------------------------------------------------------ #
    # Order submission / bracket management
    # ------------------------------------------------------------------ #
    @staticmethod
    def _apply_order_response(order: OrderState, response: dict[str, Any]) -> None:
        if not isinstance(response, dict):
            return
        if response.get("orderId") is not None:
            order.order_id = str(response["orderId"])
        if response.get("clientOrderId"):
            order.client_order_id = str(response["clientOrderId"])
        if response.get("status"):
            order.status = str(response["status"])
        if response.get("executedQty") not in (None, ""):
            with suppress(TypeError, ValueError):
                order.filled_qty = float(response["executedQty"])
        if response.get("avgPrice") not in (None, "", 0, "0", "0.0", "0.00000"):
            with suppress(TypeError, ValueError):
                order.avg_price = float(response["avgPrice"])
        if response.get("price") not in (None, ""):
            with suppress(TypeError, ValueError):
                order.price = float(response["price"]) or order.price

    def _register_order(self, order: OrderState) -> None:
        if order.client_order_id:
            self.orders[order.client_order_id] = order
        if order.order_id:
            self._orders_by_exchange_id[order.order_id] = order

    def _find_order(self, client_order_id: str | None = None,
                    order_id: str | None = None) -> OrderState | None:
        if client_order_id and client_order_id in self.orders:
            return self.orders[client_order_id]
        if order_id and order_id in self._orders_by_exchange_id:
            return self._orders_by_exchange_id[order_id]
        return None

    async def _place_protective_order(self, order: OrderState,
                                      params: dict[str, Any]) -> OrderState | None:
        try:
            response = await self.client.place_order(**params)
        except Exception as exc:  # noqa: BLE001 - any failure must be reported
            order.status = "REJECTED"
            self._register_order(order)
            await self._alert("notify_order_rejection", order.to_dict(), str(exc))
            await self._record_event("order_rejected", order.to_dict())
            return None
        self._apply_order_response(order, response)
        self._register_order(order)
        await self._record_event("order_submitted", {"role": order.role, **order.to_dict()})
        return order

    async def _sync_bracket(self, position: PositionState) -> None:
        """Immediately protect an open position with SL and T1/T2 orders."""
        if self.dry_run:
            return
        try:
            rules = await self.ensure_symbol_rules(position.symbol)
        except Exception as exc:  # noqa: BLE001
            await self._emergency_close(position, f"exchangeInfo failed: {exc}")
            return
        intent = self._intents.get(position.intent_id, {})
        exit_side = "SELL" if position.side == "LONG" else "BUY"
        active = [
            o for o in self.orders.values()
            if o.intent_id == position.intent_id and o.is_open
        ]
        active_sl = [o for o in active if o.role == "sl"]

        # 1) Protective stop-loss first. closePosition=True implies reduce-only
        # and automatically covers any partial-fill quantity.
        if not active_sl:
            sl_price = format_step_value(
                round_price(position.stop_loss, rules.tick_size), rules.tick_size, ROUND_HALF_UP
            )
            sl_order = OrderState(
                symbol=position.symbol,
                side=exit_side,
                type="STOP_MARKET",
                role="sl",
                quantity=0.0,
                stop_price=position.stop_loss,
                client_order_id=self._client_order_id(position.intent_id, "sl"),
                close_position=True,
                intent_id=position.intent_id,
                created_at=datetime.now(timezone.utc).isoformat(),
            )
            params = {
                "symbol": position.symbol,
                "side": exit_side,
                "type": "STOP_MARKET",
                "stopPrice": sl_price,
                "closePosition": True,
                "workingType": C.PROTECTIVE_WORKING_TYPE,
                "newClientOrderId": sl_order.client_order_id,
            }
            placed = await self._place_protective_order(sl_order, params)
            if placed is None:
                # Never leave the position unprotected if the stop is rejected.
                await self._emergency_close(position, "Protective stop rejected")
                return

        # 2) Take-profit orders (T1 half, T2 remainder) with reduceOnly + qty.
        t1_qty = floor_quantity(position.quantity * 0.5, rules.step_size)
        if t1_qty < rules.min_qty:
            t1_qty = 0.0
        t2_qty = floor_quantity(max(position.quantity - t1_qty, 0.0), rules.step_size)
        if t2_qty < rules.min_qty:
            t2_qty = 0.0
        desired: list[tuple[str, float, float]] = []
        if t1_qty > 0:
            desired.append(("t1", position.target_1, t1_qty))
        if t2_qty > 0:
            desired.append(("t2", position.target_2, t2_qty))
        active_tps = [o for o in active if o.role in {"t1", "t2"}]
        if len(active_tps) == len(desired):
            matches = all(
                any(
                    o.role == role
                    and abs(o.quantity - qty) <= max(rules.step_size, 1e-12)
                    and abs(o.stop_price - target) <= max(rules.tick_size, 1e-12)
                    for o in active_tps
                )
                for role, target, qty in desired
            )
            if matches:
                return
        # Partial fills or changed quantities: cancel stale TP orders first.
        for old in active_tps:
            with suppress(Exception):
                await self.client.cancel_order(
                    old.symbol, order_id=old.order_id or None,
                    client_order_id=old.client_order_id,
                )
            old.status = "CANCELED"
        if not desired:
            return
        generation = int(intent.get("tp_generation", 0))
        for role, target, qty in desired:
            generation += 1
            tp_order = OrderState(
                symbol=position.symbol,
                side=exit_side,
                type="TAKE_PROFIT_MARKET",
                role=role,
                quantity=qty,
                stop_price=target,
                client_order_id=self._client_order_id(position.intent_id, role, generation),
                reduce_only=True,
                intent_id=position.intent_id,
                created_at=datetime.now(timezone.utc).isoformat(),
            )
            target_str = format_step_value(
                round_price(target, rules.tick_size), rules.tick_size, ROUND_HALF_UP
            )
            qty_str = format_step_value(qty, rules.step_size, ROUND_DOWN)
            params = {
                "symbol": position.symbol,
                "side": exit_side,
                "type": "TAKE_PROFIT_MARKET",
                "stopPrice": target_str,
                "quantity": qty_str,
                "reduceOnly": True,
                "workingType": C.PROTECTIVE_WORKING_TYPE,
                "newClientOrderId": tp_order.client_order_id,
            }
            await self._place_protective_order(tp_order, params)
        if position.intent_id in self._intents:
            self._intents[position.intent_id]["tp_generation"] = generation

    async def _emergency_close(self, position: PositionState, reason: str) -> None:
        if self.dry_run:
            return
        try:
            rules = await self.ensure_symbol_rules(position.symbol)
            qty_str = format_step_value(position.quantity, rules.step_size, ROUND_DOWN)
            if float(qty_str) <= 0:
                return
            side = "SELL" if position.side == "LONG" else "BUY"
            await self.client.place_order(
                symbol=position.symbol,
                side=side,
                type="MARKET",
                quantity=qty_str,
                reduceOnly=True,
                newClientOrderId=f"ca-emg-{uuid.uuid4().hex[:16]}",
            )
            logger.error(f"Emergency close sent for {position.symbol}: {reason}")
            await self._record_event("emergency_close", {
                "symbol": position.symbol, "quantity": position.quantity, "reason": reason,
            })
        except Exception as exc:  # noqa: BLE001
            logger.error(f"Emergency close failed for {position.symbol}: {exc}")
            await self._alert("notify_order_rejection", {
                "symbol": position.symbol, "side": "CLOSE", "type": "MARKET",
                "role": "emergency_close",
            }, f"{reason}; emergency close failed: {exc}")

    async def _handle_entry_fill_unlocked(self, order: OrderState,
                                          response: dict[str, Any] | None = None) -> None:
        qty = order.filled_qty
        entry_price = order.avg_price or order.price
        if qty <= 0:
            return
        if entry_price <= 0:
            entry_price = float(
                self._intents.get(order.intent_id, {}).get("intent", {}).get("entry_price", 0.0)
            )
        if entry_price <= 0:
            await self._alert("notify_order_rejection", order.to_dict(), "Missing fill price")
            return
        intent_data = self._intents.get(order.intent_id, {})
        intent = intent_data.get("intent", {})
        side = "LONG" if order.side.upper() == "BUY" else "SHORT"
        existing = self.positions.get(order.symbol)
        if existing and existing.intent_id == order.intent_id:
            existing.quantity = qty
            existing.entry_price = entry_price
            existing.margin = qty * entry_price / max(existing.leverage, 1.0)
            position = existing
        elif existing and (existing.intent_id in {"", None} or existing.source == "exchange"):
            # ACCOUNT_UPDATE may arrive before ORDER_TRADE_UPDATE; adopt the
            # exchange-reported position and attach the intent's bracket levels.
            existing.intent_id = order.intent_id
            existing.source = "bot"
            existing.quantity = qty
            existing.entry_price = entry_price
            existing.stop_loss = float(intent.get("stop_loss", existing.stop_loss))
            existing.target_1 = float(intent.get("target_1", existing.target_1))
            existing.target_2 = float(intent.get("target_2", existing.target_2))
            existing.leverage = float(intent.get("leverage", existing.leverage or 5.0))
            existing.margin = qty * entry_price / max(existing.leverage, 1.0)
            position = existing
        elif existing and existing.intent_id != order.intent_id:
            logger.warning(f"Ignoring fill for {order.symbol}: another position is tracked")
            return
        else:
            leverage = float(intent.get("leverage", 5.0))
            position = PositionState(
                symbol=order.symbol,
                side=side,
                quantity=qty,
                entry_price=entry_price,
                leverage=leverage,
                stop_loss=float(intent.get("stop_loss", 0.0)),
                target_1=float(intent.get("target_1", 0.0)),
                target_2=float(intent.get("target_2", 0.0)),
                source="bot",
                intent_id=order.intent_id,
                margin=qty * entry_price / max(leverage, 1.0),
                opened_at=datetime.now(timezone.utc).isoformat(),
            )
            self.positions[order.symbol] = position
        if order.intent_id in self._intents:
            self._intents[order.intent_id]["status"] = (
                "PARTIAL" if order.status == "PARTIALLY_FILLED" else "FILLED"
            )
        if order.status == "FILLED":
            timeout_task = self._timeout_tasks.pop(order.intent_id, None)
            if timeout_task and not timeout_task.done():
                timeout_task.cancel()
        await self._sync_bracket(position)
        await self._record_event("position_opened", position.to_dict())

    async def submit_intent(self, intent: TradeIntent) -> dict[str, Any]:
        if not self.enabled:
            return {"status": "DISABLED", "reason": "EXECUTION_ENABLED=false"}
        async with self._state_lock:
            return await self._submit_intent_locked(intent)

    async def _submit_intent_locked(self, intent: TradeIntent) -> dict[str, Any]:
        try:
            validate_intent(intent, self.max_leverage)
        except ExecutionRejected as exc:
            await self._alert("notify_order_rejection", {
                "symbol": intent.symbol, "side": intent.direction,
                "type": intent.entry_mode, "role": "entry",
            }, str(exc))
            return {"status": "REJECTED", "reason": str(exc)}
        existing = self._intents.get(intent.intent_id)
        if existing and existing.get("status") in {
            "SUBMITTING", "SUBMITTED", "PARTIAL", "FILLED", "DRY_RUN",
            "CANCELED", "EXPIRED",
        }:
            return {
                "status": "DUPLICATE_IGNORED",
                "intent_id": intent.intent_id,
                "reason": "Idempotent retry ignored for an existing intent",
                "entry_client_order_id": existing.get("entry_client_order_id", ""),
            }
        if self.guard.kill_switch:
            return {"status": "BLOCKED", "reason": "Kill switch is enabled"}
        if self.guard.is_locked():
            return {"status": "BLOCKED", "reason": f"Safety lock active: {self.guard.lock_reason}"}
        if intent.symbol in self.positions:
            reason = f"Position already open for {intent.symbol}"
            await self._alert("notify_order_rejection", {
                "symbol": intent.symbol, "side": intent.direction,
                "type": intent.entry_mode, "role": "entry",
            }, reason)
            return {"status": "REJECTED", "reason": reason}
        try:
            rules = await self.ensure_symbol_rules(intent.symbol)
        except Exception as exc:  # noqa: BLE001
            reason = f"exchangeInfo failed: {exc}"
            await self._alert("notify_order_rejection", {
                "symbol": intent.symbol, "side": intent.direction,
                "type": intent.entry_mode, "role": "entry",
            }, reason)
            return {"status": "REJECTED", "reason": reason}

        qty_str = format_step_value(intent.quantity, rules.step_size, ROUND_DOWN)
        qty = float(qty_str)
        if qty > rules.max_qty:
            qty_str = format_step_value(rules.max_qty, rules.step_size, ROUND_DOWN)
            qty = float(qty_str)
        if qty <= 0 or qty < rules.min_qty + 1e-12:
            reason = f"Quantity {qty_str} below minQty {rules.min_qty}"
            await self._alert("notify_order_rejection", {
                "symbol": intent.symbol, "side": intent.direction,
                "type": intent.entry_mode, "role": "entry",
            }, reason)
            return {"status": "REJECTED", "reason": reason}
        entry_price = round_price(intent.entry_price, rules.tick_size)
        notional = qty * entry_price
        if rules.min_notional and notional < rules.min_notional - 1e-9:
            reason = f"Notional {notional:.4f} below minNotional {rules.min_notional}"
            await self._alert("notify_order_rejection", {
                "symbol": intent.symbol, "side": intent.direction,
                "type": intent.entry_mode, "role": "entry",
            }, reason)
            return {"status": "REJECTED", "reason": reason}
        leverage = max(1.0, min(float(intent.leverage), self.max_leverage))
        margin = notional / leverage
        balance = self.available_balance if self.available_balance > 0 else self.balance
        ok, reason = self.guard.check_entry(len(self.positions), balance, margin)
        if not ok:
            await self._alert("notify_order_rejection", {
                "symbol": intent.symbol, "side": intent.direction,
                "type": intent.entry_mode, "role": "entry",
            }, reason)
            return {"status": "REJECTED", "reason": reason}

        intent.quantity = qty
        intent.entry_price = entry_price
        intent.leverage = leverage
        intent.margin_required = margin
        entry_cid = self._client_order_id(intent.intent_id, "e")
        intent_state = {
            "intent": asdict(intent),
            "status": "SUBMITTING",
            "entry_client_order_id": entry_cid,
            "tp_generation": 0,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self._intents[intent.intent_id] = intent_state
        entry_side = "BUY" if intent.direction == "LONG" else "SELL"
        if self.dry_run:
            intent_state["status"] = "DRY_RUN"
            self._save_runtime_state()
            await self._record_event("dry_run_order", intent_state)
            return {
                "status": "DRY_RUN",
                "intent_id": intent.intent_id,
                "symbol": intent.symbol,
                "side": entry_side,
                "quantity": qty_str,
                "entry_price": entry_price,
                "margin_required": margin,
                "entry_client_order_id": entry_cid,
            }

        if not self.dry_run:
            leverage_setter = getattr(self.client, "set_leverage", None)
            if callable(leverage_setter):
                try:
                    await leverage_setter(intent.symbol, max(1, int(round(leverage))))
                except Exception as exc:  # noqa: BLE001 - fail closed on leverage error
                    reason = f"Could not set leverage {leverage:g}x: {exc}"
                    intent_state["status"] = "REJECTED"
                    self._save_runtime_state()
                    await self._alert("notify_order_rejection", {
                        "symbol": intent.symbol, "side": intent.direction,
                        "type": intent.entry_mode, "role": "leverage",
                    }, reason)
                    return {
                        "status": "REJECTED",
                        "intent_id": intent.intent_id,
                        "reason": reason,
                        "entry_client_order_id": entry_cid,
                    }
        price_str = format_step_value(entry_price, rules.tick_size, ROUND_HALF_UP)
        params: dict[str, Any] = {
            "symbol": intent.symbol,
            "side": entry_side,
            "newClientOrderId": entry_cid,
        }
        if intent.entry_mode == "LIMIT":
            params.update({
                "type": "LIMIT",
                "timeInForce": C.MAKER_ENTRY_TIF,
                "quantity": qty_str,
                "price": price_str,
            })
        else:
            params.update({"type": "MARKET", "quantity": qty_str})
        entry_order = OrderState(
            symbol=intent.symbol,
            side=entry_side,
            type=intent.entry_mode,
            role="entry",
            quantity=qty,
            price=entry_price,
            client_order_id=entry_cid,
            intent_id=intent.intent_id,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        try:
            response = await self.client.place_order(**params)
        except BinanceAPIError as exc:
            entry_order.status = "REJECTED"
            self._register_order(entry_order)
            intent_state["status"] = "REJECTED"
            self._save_runtime_state()
            await self._alert("notify_order_rejection", entry_order.to_dict(), str(exc))
            await self._record_event("order_rejected", entry_order.to_dict())
            return {
                "status": "REJECTED",
                "intent_id": intent.intent_id,
                "reason": str(exc),
                "entry_client_order_id": entry_cid,
            }
        except Exception as exc:  # noqa: BLE001
            entry_order.status = "REJECTED"
            self._register_order(entry_order)
            intent_state["status"] = "REJECTED"
            self._save_runtime_state()
            await self._alert("notify_order_rejection", entry_order.to_dict(), str(exc))
            return {
                "status": "REJECTED",
                "intent_id": intent.intent_id,
                "reason": str(exc),
                "entry_client_order_id": entry_cid,
            }
        self._apply_order_response(entry_order, response)
        self._register_order(entry_order)
        intent_state["status"] = (
            "SUBMITTED" if entry_order.is_open else entry_order.status
        )
        self._save_runtime_state()
        await self._record_event("order_submitted", {
            "role": "entry", **entry_order.to_dict(),
        })
        if entry_order.is_open and intent.entry_mode == "LIMIT":
            timeout = max(1, int(getattr(
                self.config, "EXECUTION_MAKER_TIMEOUT_SECONDS",
                C.ENTRY_FILL_TIMEOUT_SECONDS,
            )))
            self._timeout_tasks[intent.intent_id] = asyncio.create_task(
                self._entry_timeout(intent.intent_id, timeout),
                name=f"entry-timeout-{intent.intent_id}",
            )
        if entry_order.filled_qty > 0 or entry_order.status == "FILLED":
            await self._handle_entry_fill_unlocked(entry_order, response)
        return {
            "status": entry_order.status,
            "intent_id": intent.intent_id,
            "symbol": intent.symbol,
            "side": entry_side,
            "quantity": qty_str,
            "entry_price": entry_price,
            "order_id": entry_order.order_id,
            "entry_client_order_id": entry_cid,
        }

    async def _entry_timeout(self, intent_id: str, timeout: int) -> None:
        try:
            await asyncio.sleep(timeout)
        except asyncio.CancelledError:
            return
        try:
            await self.cancel_unfilled_entry(intent_id, reason="Maker entry timeout")
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Entry timeout cancel failed for {intent_id}: {exc}")

    async def cancel_unfilled_entry(self, intent_id: str, *, reason: str = "Cancel") -> dict[str, Any]:
        async with self._state_lock:
            intent_state = self._intents.get(intent_id, {})
            entry_cid = intent_state.get("entry_client_order_id", "")
            order = self._find_order(client_order_id=entry_cid)
            if order is None or not order.is_open:
                return {"status": "NO_OPEN_ENTRY", "intent_id": intent_id}
            if self.dry_run:
                order.status = "CANCELED"
                return {"status": "DRY_RUN_CANCELED", "intent_id": intent_id}
            try:
                await self.client.cancel_order(
                    order.symbol,
                    order_id=order.order_id or None,
                    client_order_id=order.client_order_id or None,
                )
            except BinanceAPIError as exc:
                logger.warning(f"Cancel entry failed ({reason}): {exc}")
                return {"status": "CANCEL_FAILED", "intent_id": intent_id, "reason": str(exc)}
            if order.filled_qty <= 0:
                order.status = "CANCELED"
                intent_state["status"] = "CANCELED"
            await self._record_event("entry_canceled", {
                "intent_id": intent_id, "reason": reason, "filled_qty": order.filled_qty,
            })
            return {
                "status": "CANCELED" if order.filled_qty <= 0 else "PARTIAL_FILL_KEPT",
                "intent_id": intent_id,
                "filled_qty": order.filled_qty,
            }


    # ------------------------------------------------------------------ #
    # User Data Stream handlers
    # ------------------------------------------------------------------ #
    async def handle_order_update(self, payload: dict[str, Any]) -> None:
        if not self.enabled:
            return
        async with self._state_lock:
            await self._handle_order_update_locked(payload)

    async def _handle_order_update_locked(self, o: dict[str, Any]) -> None:
        client_cid = str(o.get("c") or o.get("C") or "")
        order_id = str(o.get("i") or "")
        state = self._find_order(client_order_id=client_cid, order_id=order_id)
        role = state.role if state else "external"
        symbol = str(o.get("s") or (state.symbol if state else "")).upper()
        side = str(o.get("S") or (state.side if state else "")).upper()
        order_type = str(o.get("o") or (state.type if state else "")).upper()
        if state is None:
            quantity = float(o.get("q") or 0.0)
            state = OrderState(
                symbol=symbol,
                side=side,
                type=order_type or "EXTERNAL",
                role="external",
                quantity=quantity,
                price=float(o.get("p") or 0.0),
                client_order_id=client_cid or f"ext-{order_id}",
                order_id=order_id,
                status=str(o.get("X") or "NEW"),
                reduce_only=str(o.get("R", "")).lower() == "true",
                intent_id=str(o.get("c") or ""),
                created_at=datetime.now(timezone.utc).isoformat(),
            )
            self._register_order(state)
        status = str(o.get("X") or state.status).upper()
        exec_type = str(o.get("x") or "").upper()
        last_qty = float(o.get("l") or 0.0)
        last_price = float(o.get("L") or 0.0)
        if "z" in o and o.get("z") not in (None, ""):
            state.filled_qty = float(o["z"])
        elif exec_type == "TRADE" and last_qty > 0:
            state.filled_qty += last_qty
        if o.get("ap") not in (None, "", 0, "0"):
            with suppress(TypeError, ValueError):
                state.avg_price = float(o["ap"])
        if state.avg_price <= 0 and last_price > 0:
            state.avg_price = last_price
        state.status = status
        if order_id:
            state.order_id = order_id
            self._orders_by_exchange_id[order_id] = state
        realized_pnl = float(o.get("rp") or 0.0) if "rp" in o else 0.0

        if exec_type == "TRADE" and last_qty > 0:
            await self._alert("notify_trade_fill", {
                "symbol": symbol,
                "side": side,
                "role": role,
                "status": status,
                "filled_qty": last_qty,
                "avg_price": last_price or state.avg_price,
                "realized_pnl": realized_pnl,
                "client_order_id": state.client_order_id,
                "order_id": state.order_id,
            })
            await self._record_event("order_fill", {
                "symbol": symbol, "side": side, "role": role, "status": status,
                "last_qty": last_qty, "last_price": last_price,
                "realized_pnl": realized_pnl, "client_order_id": state.client_order_id,
            })

        if role == "entry":
            if state.filled_qty > 0 and status in {"PARTIALLY_FILLED", "FILLED"}:
                await self._handle_entry_fill_unlocked(state)
            elif status == "REJECTED":
                if state.intent_id in self._intents:
                    self._intents[state.intent_id]["status"] = "REJECTED"
                await self._alert("notify_order_rejection", state.to_dict(),
                                  str(o.get("r") or "Binance rejected entry order"))
                await self._record_event("order_rejected", state.to_dict())
            elif status in {"CANCELED", "EXPIRED"} and state.filled_qty <= 0:
                if state.intent_id in self._intents:
                    self._intents[state.intent_id]["status"] = status
                if status == "EXPIRED":
                    await self._alert("notify_order_rejection", state.to_dict(),
                                      "Order expired before fill")
        else:
            if exec_type == "TRADE" or (state.filled_qty > 0 and status in {
                "PARTIALLY_FILLED", "FILLED",
            } and role in {"sl", "t1", "t2", "protect"}):
                reduce_qty = last_qty if last_qty > 0 else state.filled_qty
                position = self.positions.get(symbol)
                if position and (not state.intent_id or position.intent_id == state.intent_id):
                    position.quantity = max(0.0, position.quantity - reduce_qty)
                    if position.quantity <= 1e-12:
                        self.positions.pop(symbol, None)
                        await self._cancel_remaining_bracket(position)
                        await self._record_event("position_closed", {
                            "symbol": symbol, "role": role,
                            "realized_pnl": realized_pnl,
                        })
            if status in {"REJECTED", "EXPIRED"}:
                await self._alert("notify_order_rejection", state.to_dict(),
                                  str(o.get("r") or f"{role} order {status}"))
                await self._record_event("order_rejected", state.to_dict())

        if realized_pnl:
            self.guard.record_realized_pnl(realized_pnl)
        if exec_type == "TRADE" or status in {"FILLED", "REJECTED", "EXPIRED", "CANCELED"}:
            await self._maybe_check_daily_loss_locked()

    async def _cancel_remaining_bracket(self, position: PositionState) -> None:
        if self.dry_run:
            return
        for order in list(self.orders.values()):
            if order.is_open and order.intent_id == position.intent_id:
                with suppress(Exception):
                    await self.client.cancel_order(
                        order.symbol,
                        order_id=order.order_id or None,
                        client_order_id=order.client_order_id,
                    )
                order.status = "CANCELED"

    async def _maybe_check_daily_loss_locked(self) -> None:
        locked, reason = self.guard.update_equity(self.balance)
        if (not locked and self.guard.day_start_equity > 0
                and self.guard.realized_pnl_today < 0):
            pct = self.guard.realized_pnl_today / self.guard.day_start_equity * 100.0
            if pct <= -self.guard.max_daily_loss_pct:
                reason = f"Daily realized loss limit hit ({pct:.2f}%)"
                if not self.guard.is_locked():
                    self.guard.activate_lock(reason)
                    locked = True
        if locked:
            await self._handle_guard_lock_locked(reason)

    async def _handle_guard_lock_locked(self, reason: str) -> None:
        logger.error(f"Execution safety lock activated: {reason}")
        await self.flatten_all(reason)
        await self._alert("notify_risk_lock", reason, self.guard.locked_until_iso())
        await self._record_event("safety_lock", {
            "reason": reason,
            "locked_until": self.guard.locked_until_iso(),
        })

    async def handle_account_update(self, account_payload: dict[str, Any]) -> None:
        if not self.enabled:
            return
        async with self._state_lock:
            await self._handle_account_update_locked(account_payload)

    async def _handle_account_update_locked(self, payload: dict[str, Any]) -> None:
        balances = payload.get("B") or payload.get("balances") or []
        for balance in balances:
            asset = str(balance.get("a") or balance.get("asset") or "").upper()
            if asset != "USDT":
                continue
            wallet = balance.get("wb", balance.get("walletBalance"))
            if wallet is not None:
                self.balance = float(wallet)
                if self.available_balance > 0:
                    self.available_balance = min(self.available_balance, self.balance)
            break
        positions = payload.get("P") or payload.get("positions") or []
        for item in positions:
            symbol = str(item.get("s") or item.get("symbol") or "").upper()
            if not symbol:
                continue
            raw_amount = item.get("pa", item.get("positionAmt", 0.0))
            amount = float(raw_amount or 0.0)
            if abs(amount) > 1e-12:
                entry = float(item.get("ep") or item.get("entryPrice") or 0.0)
                existing = self.positions.get(symbol)
                if existing is None:
                    self.positions[symbol] = PositionState(
                        symbol=symbol,
                        side="LONG" if amount > 0 else "SHORT",
                        quantity=abs(amount),
                        entry_price=entry,
                        source="exchange",
                        margin=float(item.get("iw") or 0.0),
                        opened_at=datetime.now(timezone.utc).isoformat(),
                    )
                    await self._record_event("external_position_detected", {
                        "symbol": symbol, "side": "LONG" if amount > 0 else "SHORT",
                        "quantity": abs(amount), "entry_price": entry,
                    })
                else:
                    existing.quantity = abs(amount)
                    if entry > 0:
                        existing.entry_price = entry
            elif symbol in self.positions:
                removed = self.positions.pop(symbol)
                await self._record_event("external_position_closed", {
                    "symbol": symbol, "quantity": removed.quantity,
                })
        await self._maybe_check_daily_loss_locked()

    # ------------------------------------------------------------------ #
    # Reconciliation: REST snapshot every 30-60s syncs manual changes
    # ------------------------------------------------------------------ #
    async def reconcile_once(self) -> ReconcileReport:
        report = ReconcileReport()
        if not self.enabled or self.dry_run:
            return report
        async with self._state_lock:
            try:
                exchange_positions = await self.client.position_risk()
                exchange_orders = await self.client.open_orders()
            except Exception as exc:  # noqa: BLE001
                report.warnings.append(f"Reconciliation REST failed: {exc}")
                logger.warning(f"Execution reconciliation failed: {exc}")
                return report
            ex_positions: dict[str, dict[str, Any]] = {}
            for item in exchange_positions or []:
                symbol = str(item.get("symbol", "")).upper()
                try:
                    amount = float(item.get("positionAmt", 0.0) or 0.0)
                except (TypeError, ValueError):
                    continue
                if symbol and abs(amount) > 1e-12:
                    ex_positions[symbol] = {**item, "_amount": amount}
            report.exchange_positions = len(ex_positions)
            report.exchange_orders = len(exchange_orders or [])
            local_symbols = set(self.positions)
            ex_symbols = set(ex_positions)
            for symbol in sorted(ex_symbols - local_symbols):
                item = ex_positions[symbol]
                amount = float(item["_amount"])
                self.positions[symbol] = PositionState(
                    symbol=symbol,
                    side="LONG" if amount > 0 else "SHORT",
                    quantity=abs(amount),
                    entry_price=float(item.get("entryPrice", 0.0) or 0.0),
                    leverage=float(item.get("leverage", 1.0) or 1.0),
                    source="exchange",
                    margin=float(item.get("positionInitialMargin", 0.0) or 0.0),
                    opened_at=datetime.now(timezone.utc).isoformat(),
                )
                report.positions_added.append(symbol)
                report.warnings.append(f"External/manual position detected: {symbol}")
            for symbol in sorted(local_symbols - ex_symbols):
                self.positions.pop(symbol, None)
                report.positions_removed.append(symbol)
                report.warnings.append(f"Position closed outside bot: {symbol}")
            for symbol in sorted(local_symbols & ex_symbols):
                position = self.positions[symbol]
                item = ex_positions[symbol]
                amount = abs(float(item["_amount"]))
                entry = float(item.get("entryPrice", 0.0) or 0.0)
                changed = False
                if abs(position.quantity - amount) > 1e-12:
                    position.quantity = amount
                    changed = True
                if entry > 0 and abs(position.entry_price - entry) > 1e-12:
                    position.entry_price = entry
                    changed = True
                if changed:
                    report.positions_updated.append(symbol)

            ex_order_keys: dict[str, dict[str, Any]] = {}
            for item in exchange_orders or []:
                key = str(item.get("clientOrderId") or item.get("orderId") or "")
                if key:
                    ex_order_keys[key] = item
            local_open = {cid: o for cid, o in self.orders.items() if o.is_open}
            for cid, order in local_open.items():
                if cid not in ex_order_keys and (not order.order_id or str(order.order_id) not in {
                    str(item.get("orderId")) for item in (exchange_orders or [])
                }):
                    order.status = "RECONCILED_MISSING"
                    report.orders_removed.append(cid)
            for key, item in ex_order_keys.items():
                if key in self.orders and self.orders[key].is_open:
                    continue
                order = OrderState(
                    symbol=str(item.get("symbol", "")).upper(),
                    side=str(item.get("side", "")).upper(),
                    type=str(item.get("type", "")).upper(),
                    role="external",
                    quantity=float(item.get("origQty", 0.0) or 0.0),
                    price=float(item.get("price", 0.0) or 0.0),
                    stop_price=float(item.get("stopPrice", 0.0) or 0.0),
                    client_order_id=key,
                    order_id=str(item.get("orderId", "") or ""),
                    status=str(item.get("status", "NEW") or "NEW"),
                    filled_qty=float(item.get("executedQty", 0.0) or 0.0),
                    avg_price=float(item.get("avgPrice", 0.0) or 0.0),
                    reduce_only=bool(item.get("reduceOnly", False)),
                    close_position=bool(item.get("closePosition", False)),
                    created_at=datetime.now(timezone.utc).isoformat(),
                )
                self._register_order(order)
                report.orders_added.append(key)
                report.warnings.append(f"External order detected: {order.symbol} {order.type}")
            for symbol in ex_positions:
                has_stop = any(
                    str(item.get("symbol", "")).upper() == symbol
                    and str(item.get("type", "")).upper() in {"STOP_MARKET", "STOP"}
                    and (bool(item.get("closePosition")) or bool(item.get("reduceOnly")))
                    for item in (exchange_orders or [])
                )
                if not has_stop:
                    report.warnings.append(f"UNPROTECTED POSITION: {symbol} has no stop order")

            if (report.positions_added or report.positions_removed or report.positions_updated
                    or report.orders_added or report.orders_removed or report.warnings):
                await self._record_event("reconciliation", report.to_dict())
                await self._alert("notify_reconciliation", report.to_dict())
            self._save_runtime_state()
        return report

    async def reconciliation_loop(self) -> None:
        while self.enabled:
            await asyncio.sleep(self.reconcile_interval_seconds)
            try:
                await self.reconcile_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"Reconciliation loop error: {exc}")

    # ------------------------------------------------------------------ #
    # Emergency flatten / kill switch
    # ------------------------------------------------------------------ #
    async def flatten_all(self, reason: str = "Manual kill switch") -> None:
        if self.dry_run:
            logger.info(f"[DRY-RUN] Would flatten all positions: {reason}")
            return
        symbols = set(self.positions) | {
            o.symbol for o in self.orders.values() if o.is_open
        }
        try:
            positions = await self.client.position_risk()
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"positionRisk failed during flatten ({exc}); using local state")
            positions = [
                {
                    "symbol": p.symbol,
                    "positionAmt": p.quantity if p.side == "LONG" else -p.quantity,
                }
                for p in self.positions.values()
            ]
        symbols |= {str(p.get("symbol", "")).upper() for p in positions if p.get("symbol")}
        for symbol in sorted(s for s in symbols if s):
            with suppress(Exception):
                await self.client.cancel_all_open_orders(symbol)
            for order in self.orders.values():
                if order.symbol == symbol and order.is_open:
                    order.status = "CANCELED"
        closed: set[str] = set()
        for item in positions or []:
            symbol = str(item.get("symbol", "")).upper()
            try:
                amount = float(item.get("positionAmt", 0.0) or 0.0)
            except (TypeError, ValueError):
                continue
            if not symbol or abs(amount) <= 1e-12:
                continue
            side = "SELL" if amount > 0 else "BUY"
            qty = abs(amount)
            try:
                rules = await self.ensure_symbol_rules(symbol)
                qty_str = format_step_value(qty, rules.step_size, ROUND_DOWN)
            except Exception:  # noqa: BLE001
                qty_str = str(qty)
            try:
                await self.client.place_order(
                    symbol=symbol,
                    side=side,
                    type="MARKET",
                    quantity=qty_str,
                    reduceOnly=True,
                    newClientOrderId=f"ca-flat-{uuid.uuid4().hex[:16]}",
                )
                closed.add(symbol)
            except Exception as exc:  # noqa: BLE001
                logger.error(f"Flatten order failed for {symbol}: {exc}")
                await self._alert("notify_order_rejection", {
                    "symbol": symbol, "side": side, "type": "MARKET",
                    "role": "flatten",
                }, str(exc))
        for symbol in closed:
            self.positions.pop(symbol, None)
        self._save_runtime_state()
        await self._record_event("flatten_all", {
            "reason": reason, "closed_symbols": sorted(closed),
        })

    async def trigger_kill_switch(self, reason: str = "Manual kill switch") -> dict[str, Any]:
        """Hard kill switch: flatten everything and lock new entries for 24h."""
        if not self.enabled:
            return {"status": "DISABLED", "reason": "EXECUTION_ENABLED=false"}
        self.guard.kill_switch = True
        self.guard.activate_lock(reason)
        async with self._state_lock:
            await self._handle_guard_lock_locked(reason)
        return {
            "status": "LOCKED",
            "reason": reason,
            "locked_until": self.guard.locked_until_iso(),
        }

    def clear_kill_switch(self) -> None:
        """Clear the kill-switch flag only; the 24h safety lock still applies."""
        self.guard.kill_switch = False
        self.guard.save()

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "dry_run": self.dry_run,
            "testnet": self.testnet,
            "balance": self.balance,
            "available_balance": self.available_balance,
            "positions": [p.to_dict() for p in self.positions.values()],
            "open_orders": sum(1 for o in self.orders.values() if o.is_open),
            "guard": self.guard.status(),
        }


__all__ = [
    "BinanceAPIError",
    "BinanceFuturesPrivateClient",
    "ExecutionEngine",
    "ExecutionError",
    "ExecutionRejected",
    "OrderState",
    "PositionState",
    "RateLimitError",
    "ReconcileReport",
    "SafetyGuard",
    "SafetyLockError",
    "SymbolRules",
    "TradeIntent",
    "UserDataStream",
    "floor_quantity",
    "format_step_value",
    "round_price",
    "round_to_step",
    "validate_intent",
]
