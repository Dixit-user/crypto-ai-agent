"""V3 Phase 2 - Binance USDⓈ-M Futures Universe Discovery.

Dynamically discovers eligible USDT perpetual contracts from Binance exchangeInfo,
classifies them by liquidity tier, and supports periodic refresh to detect
newly listed, suspended, or removed contracts.

Design principles (per Master Engineering Prompt):
- Do NOT hardcode a permanent symbol list.
- Discover contracts dynamically using GET /fapi/v1/exchangeInfo.
- Eligibility: quoteAsset=USDT, contractType=PERPETUAL, status=TRADING.
- Lightweight market-wide data for broad discovery; deep analysis only for
  promising candidates.
- Refresh periodically to detect newly listed, suspended, or removed contracts.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from config import constants as C
from config.settings import settings
from data.binance_rest import BinanceREST
from utils.logger import logger


@dataclass
class ContractInfo:
    """Metadata for a single USDT-M perpetual contract."""
    symbol: str
    base_asset: str
    quote_asset: str
    tick_size: float
    min_qty: float
    is_active: bool
    quote_volume_24h: float = 0.0
    spread_pct: float = 0.0
    tier: str = "D"  # A, B, C, or D
    last_updated: datetime | None = None

    @property
    def is_tradable(self) -> bool:
        return self.is_active and self.tier in ("A", "B", "C")


@dataclass
class UniverseSnapshot:
    """Snapshot of the entire eligible universe at a point in time."""
    contracts: dict[str, ContractInfo] = field(default_factory=dict)
    tier_counts: dict[str, int] = field(default_factory=lambda: {"A": 0, "B": 0, "C": 0, "D": 0})
    total_contracts: int = 0
    tradable_count: int = 0
    refreshed_at: datetime | None = None


class UniverseDiscovery:
    """Discovers and maintains the Binance USDⓈ-M perpetual contract universe.

    Responsibilities:
    - Dynamic symbol discovery via exchangeInfo.
    - Liquidity tier classification (A/B/C/D).
    - Periodic refresh to detect new/suspended/removed contracts.
    - Lightweight market-wide ticker data for broad discovery.
    """

    def __init__(self, rest_client: BinanceREST | None = None) -> None:
        self.rest = rest_client or BinanceREST()
        self.universe: UniverseSnapshot = UniverseSnapshot()
        self._refresh_lock = asyncio.Lock()
        self._last_refresh: float = 0.0
        self._refresh_interval: float = 300.0  # Refresh every 5 minutes

    # ------------------------------------------------------------------ #
    # Discovery
    # ------------------------------------------------------------------ #
    async def discover_universe(self) -> UniverseSnapshot:
        """Discover all eligible USDT-M perpetual contracts from Binance.

        Returns a UniverseSnapshot with tier-classified contracts.
        """
        async with self._refresh_lock:
            return await self._do_discover()

    async def _do_discover(self) -> UniverseSnapshot:
        """Internal discovery implementation with lock held."""
        logger.info("Discovering Binance USDⓈ-M perpetual universe")

        # 1. Get exchange metadata
        exchange_info = await self.rest.exchange_info()
        if not exchange_info:
            logger.warning("exchangeInfo returned empty; keeping existing universe")
            return self.universe

        # 2. Get 24h quote volumes for liquidity tier classification
        volumes = await self.rest.all_quote_volumes()

        # 3. Build contract list
        contracts: dict[str, ContractInfo] = {}
        tier_counts = {"A": 0, "B": 0, "C": 0, "D": 0}

        for symbol, meta in exchange_info.items():
            # Eligibility check: exchange_info already filters for
            # quoteAsset=USDT, contractType=PERPETUAL, status=TRADING.
            # Double-check here for safety.
            if meta.get("quote_asset") != "USDT":
                continue
            if not meta.get("is_active", False):
                continue

            volume_24h = float(volumes.get(symbol, 0.0))
            tier = self._classify_tier(volume_24h)
            tier_counts[tier] += 1

            contracts[symbol] = ContractInfo(
                symbol=symbol,
                base_asset=meta.get("base_asset", ""),
                quote_asset=meta.get("quote_asset", "USDT"),
                tick_size=float(meta.get("tick_size", 0.0)),
                min_qty=float(meta.get("min_qty", 0.0)),
                is_active=bool(meta.get("is_active", False)),
                quote_volume_24h=volume_24h,
                tier=tier,
                last_updated=datetime.now(timezone.utc),
            )

        # 4. Build snapshot
        snapshot = UniverseSnapshot(
            contracts=contracts,
            tier_counts=tier_counts,
            total_contracts=len(contracts),
            tradable_count=tier_counts["A"] + tier_counts["B"] + tier_counts["C"],
            refreshed_at=datetime.now(timezone.utc),
        )

        self.universe = snapshot
        self._last_refresh = asyncio.get_event_loop().time()

        logger.info(
            f"Universe discovered: {snapshot.total_contracts} contracts "
            f"(A={tier_counts['A']}, B={tier_counts['B']}, C={tier_counts['C']}, "
            f"D={tier_counts['D']}), {snapshot.tradable_count} tradable"
        )

        return snapshot

    # ------------------------------------------------------------------ #
    # Tier Classification
    # ------------------------------------------------------------------ #
    def _classify_tier(self, quote_volume_24h: float) -> str:
        """Classify a contract into liquidity tier A/B/C/D."""
        if quote_volume_24h >= settings.LIQUIDITY_TIER_A_MIN_VOLUME:
            return "A"
        if quote_volume_24h >= settings.LIQUIDITY_TIER_B_MIN_VOLUME:
            return "B"
        if quote_volume_24h >= settings.LIQUIDITY_TIER_C_MIN_VOLUME:
            return "C"
        return "D"

    # ------------------------------------------------------------------ #
    # Refresh Logic
    # ------------------------------------------------------------------ #
    async def maybe_refresh(self) -> None:
        """Refresh the universe if the refresh interval has elapsed."""
        now = asyncio.get_event_loop().time()
        if now - self._last_refresh >= self._refresh_interval:
            await self.discover_universe()

    def get_tradable_symbols(self) -> list[str]:
        """Return symbols that are tradable (tier A, B, or C)."""
        return [
            symbol for symbol, info in self.universe.contracts.items()
            if info.is_tradable
        ]

    def get_tier_a_symbols(self) -> list[str]:
        """Return Tier A (highest liquidity) symbols."""
        return [
            symbol for symbol, info in self.universe.contracts.items()
            if info.tier == "A"
        ]

    def get_contract_info(self, symbol: str) -> ContractInfo | None:
        """Return contract info for a symbol, or None if not in universe."""
        return self.universe.contracts.get(symbol)

    def is_tradable(self, symbol: str) -> bool:
        """Check if a symbol is tradable (in tier A, B, or C)."""
        info = self.universe.contracts.get(symbol)
        return info.is_tradable if info else False

    @property
    def snapshot(self) -> UniverseSnapshot:
        return self.universe


__all__ = [
    "ContractInfo",
    "UniverseSnapshot",
    "UniverseDiscovery",
]
