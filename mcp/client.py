"""Read-only HTTP MCP client with allowlisting and a circuit breaker."""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

import aiohttp


FORBIDDEN_TOOL_NAMES = {
    "trade", "order", "create_order", "cancel_order", "withdraw",
    "transfer", "set_leverage", "change_margin", "close_position",
}


class MCPCallError(RuntimeError):
    pass


@dataclass
class MCPHealth:
    status: str
    latency_ms: int = 0
    error: str = ""


class MCPClient:
    def __init__(
        self,
        url: str,
        *,
        timeout_seconds: float = 2.0,
        max_retries: int = 2,
        allowed_tools: set[str] | None = None,
        blocked_tools: set[str] | None = None,
        enabled: bool = True,
    ) -> None:
        self.url = url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.allowed_tools = allowed_tools or {"market_data", "derivatives", "news", "sentiment", "whale"}
        self.blocked_tools = (blocked_tools or set()) | FORBIDDEN_TOOL_NAMES
        self.enabled = enabled and bool(url)
        self._state = "CLOSED"
        self._opened_until = 0.0
        self._failures = 0

    def _is_allowed(self, tool: str) -> bool:
        normalized = tool.lower().strip()
        if normalized in self.blocked_tools:
            raise MCPCallError(f"MCP write/trading tool blocked: {tool}")
        if normalized not in self.allowed_tools:
            raise MCPCallError(f"MCP tool not allowlisted: {tool}")

    async def health(self) -> MCPHealth:
        if not self.enabled:
            return MCPHealth(status="disabled")
        started = time.monotonic()
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    self.url,
                    json={"jsonrpc": "2.0", "id": "health", "method": "tools/list", "params": {}},
                    timeout=aiohttp.ClientTimeout(total=self.timeout_seconds),
                ) as response:
                    if response.status >= 400:
                        raise MCPCallError(f"HTTP {response.status}")
                    payload = await response.json()
                    if "error" in payload:
                        raise MCPCallError(str(payload["error"]))
            latency = int((time.monotonic() - started) * 1000)
            self._record_success()
            return MCPHealth(status="available", latency_ms=latency)
        except Exception as exc:
            self._record_failure()
            return MCPHealth(status="unavailable", latency_ms=int((time.monotonic() - started) * 1000), error=str(exc))

    async def call_tool(self, tool: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.enabled:
            return {}
        self._is_allowed(tool)
        now = time.monotonic()
        if self._state == "OPEN":
            if now < self._opened_until:
                raise MCPCallError("MCP circuit breaker is open")
            self._state = "HALF_OPEN"

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.post(
                        self.url,
                        json={
                            "jsonrpc": "2.0",
                            "id": f"mcp-{attempt}",
                            "method": "tools/call",
                            "params": {"name": tool, "arguments": arguments or {}},
                        },
                        timeout=aiohttp.ClientTimeout(total=self.timeout_seconds),
                    ) as response:
                        if response.status >= 400:
                            raise MCPCallError(f"HTTP {response.status}")
                        payload = await response.json()
                        if "error" in payload:
                            raise MCPCallError(str(payload["error"]))
                self._record_success()
                return payload.get("result", payload)
            except Exception as exc:
                last_error = exc
                self._record_failure()
                if attempt < self.max_retries:
                    await asyncio.sleep(min(0.5 * (2 ** attempt), 2.0))
        raise MCPCallError(str(last_error or "MCP call failed"))

    def _record_success(self) -> None:
        self._failures = 0
        self._state = "CLOSED"

    def _record_failure(self) -> None:
        self._failures += 1
        if self._failures >= 3:
            self._state = "OPEN"
            self._opened_until = time.monotonic() + 30.0
