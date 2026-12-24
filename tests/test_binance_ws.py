from types import SimpleNamespace

from data.binance_ws import BinanceWebSocketManager


async def _handler(*_args):
    return None


def test_testnet_websocket_uses_futures_stream_host():
    manager = BinanceWebSocketManager(
        symbols=[],
        on_kline=_handler,
        on_agg_trade=_handler,
        on_depth=_handler,
        on_mark_price=_handler,
        config=SimpleNamespace(BINANCE_TESTNET=True),
    )

    assert manager.base_url == "wss://stream.binancefuture.com"


def test_websocket_manager_has_primary_and_fallback_hosts():
    manager = BinanceWebSocketManager(
        symbols=[],
        on_kline=_handler,
        on_agg_trade=_handler,
        on_depth=_handler,
        on_mark_price=_handler,
        config=SimpleNamespace(BINANCE_TESTNET=False),
    )

    assert manager.hosts == (
        "wss://fstream.binance.com",
        "wss://stream.binancefuture.com",
    )
