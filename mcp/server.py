"""Read-only stdio MCP server for Binance public market data."""
from __future__ import annotations

import asyncio
import json
import sys
from typing import Any, Callable

from data.binance_rest import BinanceREST


TOOLS: list[dict[str, Any]] = [
    {
        "name": "binance_ticker_24h",
        "description": "Get Binance USDⓈ-M 24-hour ticker data for one symbol or all symbols.",
        "inputSchema": {
            "type": "object",
            "properties": {"symbol": {"type": "string"}},
            "additionalProperties": False,
        },
    },
    {
        "name": "binance_klines",
        "description": "Get historical Binance USDⓈ-M candlesticks.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "interval": {
                    "type": "string",
                    "enum": ["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d"],
                    "default": "1m",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 1500, "default": 100},
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
    },
    {
        "name": "binance_open_interest_history",
        "description": "Get public USDⓈ-M open-interest history, available for the latest 30 days.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "period": {
                    "type": "string",
                    "enum": ["5m", "15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d"],
                    "default": "15m",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 2},
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
    },
    {
        "name": "binance_funding_history",
        "description": "Get historical Binance USDⓈ-M funding rates.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 1000, "default": 3},
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
    },
    {
        "name": "binance_order_book",
        "description": "Get the current Binance USDⓈ-M order book.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "limit": {"type": "integer", "enum": [5, 10, 20, 50, 100], "default": 20},
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
    },
]
_TOOL_NAMES = {tool["name"] for tool in TOOLS}
_SUPPORTED_PROTOCOL_VERSIONS = {
    "2024-11-05",
    "2025-03-26",
    "2025-06-18",
    "2025-11-25",
}


def _validate_arguments(name: str, arguments: dict[str, Any]) -> None:
    allowed = {
        "binance_ticker_24h": {"symbol"},
        "binance_klines": {"symbol", "interval", "limit"},
        "binance_open_interest_history": {"symbol", "period", "limit"},
        "binance_funding_history": {"symbol", "limit"},
        "binance_order_book": {"symbol", "limit"},
    }[name]
    extra = set(arguments) - allowed
    if extra:
        raise ValueError(f"Unexpected arguments: {', '.join(sorted(extra))}")
    if name != "binance_ticker_24h" or "symbol" in arguments:
        symbol = arguments.get("symbol")
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("symbol must be a non-empty string")
    if name == "binance_klines":
        if arguments.get("interval", "1m") not in TOOLS[1]["inputSchema"]["properties"]["interval"]["enum"]:
            raise ValueError("Unsupported kline interval")
        limit = arguments.get("limit", 100)
        if type(limit) is not int or not 1 <= limit <= 1500:
            raise ValueError("Kline limit must be an integer between 1 and 1500")
    if name == "binance_open_interest_history":
        if arguments.get("period", "15m") not in TOOLS[2]["inputSchema"]["properties"]["period"]["enum"]:
            raise ValueError("Unsupported open-interest period")
        limit = arguments.get("limit", 2)
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("Open-interest limit must be an integer between 1 and 500")
    if name == "binance_funding_history":
        limit = arguments.get("limit", 3)
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("Funding limit must be an integer between 1 and 1000")
    if name == "binance_order_book":
        limit = arguments.get("limit", 20)
        if type(limit) is not int or limit not in (5, 10, 20, 50, 100):
            raise ValueError("Order-book limit must be one of 5, 10, 20, 50, 100")


async def call_binance_tool(
    name: str,
    arguments: dict[str, Any],
    rest_factory: Callable[[], BinanceREST] = BinanceREST,
) -> Any:
    if name not in _TOOL_NAMES:
        raise ValueError(f"Unknown or disallowed tool: {name}")
    _validate_arguments(name, arguments)

    rest = rest_factory()
    try:
        if name == "binance_ticker_24h":
            symbol = arguments.get("symbol")
            return await rest.ticker_24h(symbol)
        if name == "binance_klines":
            return await rest.klines(
                arguments["symbol"],
                arguments.get("interval", "1m"),
                int(arguments.get("limit", 100)),
            )
        if name == "binance_open_interest_history":
            return await rest.open_interest_hist(
                arguments["symbol"],
                arguments.get("period", "15m"),
                int(arguments.get("limit", 2)),
            )
        if name == "binance_funding_history":
            return await rest.funding_rate_history(
                arguments["symbol"],
                int(arguments.get("limit", 3)),
            )
        if name == "binance_order_book":
            return await rest.depth(
                arguments["symbol"],
                int(arguments.get("limit", 20)),
            )
        raise ValueError(f"Unknown or disallowed tool: {name}")
    finally:
        await rest.close()


def _success(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


async def handle_message(message: dict[str, Any]) -> dict[str, Any] | None:
    request_id = message.get("id")
    method = message.get("method")
    params = message.get("params") or {}

    if method == "notifications/initialized" or request_id is None:
        return None
    if method == "initialize":
        requested_version = params.get("protocolVersion")
        protocol_version = (
            requested_version
            if requested_version in _SUPPORTED_PROTOCOL_VERSIONS
            else "2025-11-25"
        )
        return _success(request_id, {
            "protocolVersion": protocol_version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "binance-public-market-data", "version": "1.0.0"},
        })
    if method == "ping":
        return _success(request_id, {})
    if method == "tools/list":
        return _success(request_id, {"tools": TOOLS})
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _success(request_id, {
                "content": [{"type": "text", "text": "Tool arguments must be a JSON object"}],
                "isError": True,
            })
        try:
            result = await call_binance_tool(str(name), arguments)
            content = json.dumps(result, separators=(",", ":"), ensure_ascii=True)
            return _success(request_id, {
                "content": [{"type": "text", "text": content}],
            })
        except Exception as exc:
            return _success(request_id, {
                "content": [{"type": "text", "text": str(exc)}],
                "isError": True,
            })
    return _error(request_id, -32601, f"Method not found: {method}")


def main() -> None:
    for line in sys.stdin:
        try:
            message = json.loads(line)
            if not isinstance(message, dict):
                raise ValueError("JSON-RPC message must be an object")
            response = asyncio.run(handle_message(message))
            if response is not None:
                sys.stdout.write(json.dumps(response, separators=(",", ":")) + "\n")
                sys.stdout.flush()
        except Exception as exc:
            sys.stderr.write(f"MCP server input error: {exc}\n")
            sys.stderr.flush()


if __name__ == "__main__":
    main()
