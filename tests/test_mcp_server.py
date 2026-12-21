import asyncio
import json

from mcp.server import TOOLS, call_binance_tool, handle_message


class FakeBinanceREST:
    def __init__(self):
        self.closed = False

    async def open_interest_hist(self, symbol, period, limit):
        return [symbol, period, limit]

    async def close(self):
        self.closed = True


def test_mcp_server_only_advertises_read_only_tools():
    names = {tool["name"] for tool in TOOLS}
    assert names == {
        "binance_ticker_24h",
        "binance_klines",
        "binance_open_interest_history",
        "binance_funding_history",
        "binance_order_book",
    }
    assert not any("trade" in name or "order" == name for name in names)


def test_mcp_server_initializes_and_lists_tools():
    initialized = asyncio.run(handle_message({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {"protocolVersion": "2025-03-26"},
    }))
    listed = asyncio.run(handle_message({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/list",
        "params": {},
    }))

    assert initialized["result"]["protocolVersion"] == "2025-03-26"
    assert len(listed["result"]["tools"]) == 5


def test_mcp_server_disallows_unlisted_tool():
    try:
        asyncio.run(call_binance_tool("binance_place_order", {}))
    except ValueError as exc:
        assert "disallowed" in str(exc)
    else:
        raise AssertionError("unlisted MCP tool must be rejected")


def test_mcp_server_rejects_bad_tool_arguments():
    try:
        asyncio.run(call_binance_tool(
            "binance_order_book",
            {"symbol": "BTCUSDT", "limit": 20, "side": "BUY"},
        ))
    except ValueError as exc:
        assert "Unexpected arguments" in str(exc)
    else:
        raise AssertionError("unexpected tool arguments must be rejected")


def test_mcp_server_routes_oi_call_to_rest():
    rest = FakeBinanceREST()
    result = asyncio.run(call_binance_tool(
        "binance_open_interest_history",
        {"symbol": "BTCUSDT", "period": "15m", "limit": 2},
        rest_factory=lambda: rest,
    ))

    assert result == ["BTCUSDT", "15m", 2]
    assert rest.closed is True
