"""V3 Phase 1 - Candle data validation.

Validates Binance Futures candle data for OHLC correctness, timestamp ordering,
and stale data. Never silently replaces missing values.
"""
from __future__ import annotations

from typing import Any

from config import constants as C
from config.settings import settings
from utils.logger import logger


class CandleValidationError(Exception):
    """Raised when a candle fails validation."""


def validate_ohlc(candle: dict[str, Any]) -> None:
    """Reject candles with invalid OHLC relationships.

    high must be >= max(open, close)
    low must be <= min(open, close)
    high must be >= low
    """
    if not C.CANDLE_REJECT_INVALID_OHLC:
        return
    open_ = float(candle["open"])
    high = float(candle["high"])
    low = float(candle["low"])
    close = float(candle["close"])

    if high < max(open_, close):
        raise CandleValidationError(
            f"high {high} < max(open={open_}, close={close})"
        )
    if low > min(open_, close):
        raise CandleValidationError(
            f"low {low} > min(open={open_}, close={close})"
        )
    if high < low:
        raise CandleValidationError(
            f"high {high} < low {low}"
        )


def validate_price_volume(candle: dict[str, Any]) -> None:
    """Reject candles with non-positive prices or negative volume."""
    open_ = float(candle["open"])
    high = float(candle["high"])
    low = float(candle["low"])
    close = float(candle["close"])
    volume = float(candle.get("volume", 0.0))

    if open_ <= 0 or high <= 0 or low <= 0 or close <= 0:
        raise CandleValidationError(
            f"non-positive price: o={open_}, h={high}, l={low}, c={close}"
        )
    if volume < C.CANDLE_MIN_VOLUME:
        raise CandleValidationError(
            f"negative volume: {volume}"
        )


def validate_timestamp(
    candle: dict[str, Any],
    previous_time_ms: int | None = None,
) -> int:
    """Validate candle timestamp and reject out-of-order data.

    Returns the candle's timestamp in ms.
    """
    time_ms = int(candle.get("time", candle.get("open_time", 0)))
    if time_ms <= 0:
        raise CandleValidationError(f"invalid timestamp: {time_ms}")

    if previous_time_ms is not None:
        gap_ms = time_ms - previous_time_ms
        if gap_ms < 0:
            raise CandleValidationError(
                f"out-of-order candle: new={time_ms} prev={previous_time_ms}"
            )

    return time_ms


def validate_candle(
    candle: dict[str, Any],
    previous_time_ms: int | None = None,
    interval: str = "1m",
) -> dict[str, Any]:
    """Run all validations on a single candle.

    Returns the candle if valid, raises CandleValidationError otherwise.
    Never modifies the candle in place.
    """
    validate_ohlc(candle)
    validate_price_volume(candle)
    validate_timestamp(candle, previous_time_ms)
    return candle


def validate_candle_batch(
    candles: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Validate a batch of candles chronologically.

    Returns (valid_candles, rejection_reasons). Invalid candles are skipped
    with a reason logged, never silently replaced with zero values.
    """
    valid: list[dict[str, Any]] = []
    rejections: list[str] = []
    previous_time_ms: int | None = None

    for idx, candle in enumerate(candles):
        try:
            validate_candle(candle, previous_time_ms)
            valid.append(candle)
            previous_time_ms = int(candle.get("time", candle.get("open_time", 0)))
        except CandleValidationError as exc:
            reason = f"candle[{idx}] rejected: {exc}"
            rejections.append(reason)
            logger.warning(reason)
        except (KeyError, TypeError, ValueError) as exc:
            reason = f"candle[{idx}] rejected: malformed data ({exc})"
            rejections.append(reason)
            logger.warning(reason)

    return valid, rejections


def is_stale(
    candle_time_ms: int,
    max_age_ms: int | None = None,
    now_ms: int | None = None,
    interval: str = "1m",
) -> bool:
    """Return True if the candle is older than max_age_ms.

    If ``now_ms`` is provided, uses Binance server time; otherwise falls back
    to local time.
    """
    if max_age_ms is None:
        max_age_ms = settings.MAX_DATA_AGE_MS
    import time as _time

    if now_ms is None:
        now_ms = int(_time.time() * 1000)
    interval_minutes = {
        "1m": 1, "3m": 3, "5m": 5, "15m": 15,
        "1h": 60, "4h": 240,
    }.get(interval, 1)
    max_age_ms = max(int(max_age_ms), interval_minutes * 60_000 * 2)
    return (now_ms - candle_time_ms) > max_age_ms


__all__ = [
    "CandleValidationError",
    "validate_ohlc",
    "validate_price_volume",
    "validate_timestamp",
    "validate_candle",
    "validate_candle_batch",
    "is_stale",
]
