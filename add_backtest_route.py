with open('api/routes/signals.py', 'r') as f:
    content = f.read()

old = '''@router.get("/calibration")
async def calibration(days: int = Query(default=7, ge=1, le=90)) -> dict[str, Any]:
    signals = await crud.list_signal_history(hours=days * 24, limit=5000)
    journal = await crud.list_journal(limit=5000)
    return build_calibration_report(signals, journal, days=days)


# ------------------------------------------------------------------ #
# V3 Phase 1 - Kill Switch Endpoints (static routes BEFORE param routes)
# ------------------------------------------------------------------ #
'''

new = '''@router.get("/calibration")
async def calibration(days: int = Query(default=7, ge=1, le=90)) -> dict[str, Any]:
    signals = await crud.list_signal_history(hours=days * 24, limit=5000)
    journal = await crud.list_journal(limit=5000)
    return build_calibration_report(signals, journal, days=days)


# ------------------------------------------------------------------ #
# V3 Phase 3 - Backtesting Endpoints
# ------------------------------------------------------------------ #
class BacktestRequest(BaseModel):
    symbol: str
    days: int = 7


@router.post("/backtest")
async def run_backtest_endpoint(request: BacktestRequest) -> dict[str, Any]:
    """Run backtest on historical candle data.

    Body:
        symbol: Trading symbol (e.g. BTCUSDT)
        days: Number of days of historical data to test
    """
    rt = _runtime()
    return await rt.run_backtest(
        symbol=request.symbol,
        days=request.days,
    )


@router.get("/backtest/{symbol}")
async def run_backtest_get(symbol: str,
                           days: int = Query(default=7, ge=1, le=30)) -> dict[str, Any]:
    """Run backtest on historical candle data (GET version).

    Query params:
        symbol: Trading symbol (e.g. BTCUSDT)
        days: Number of days of historical data to test
    """
    rt = _runtime()
    return await rt.run_backtest(symbol=symbol, days=days)


@router.get("/{signal_id}", response_model=SignalResponse)'''

if old in content:
    content = content.replace(old, new)
    with open('api/routes/signals.py', 'w') as f:
        f.write(content)
    print('SUCCESS: Backtest endpoints added')
else:
    print('ERROR: Old string not found')
    idx = content.find('@router.get("/calibration")')
    if idx >= 0:
        print('Found /calibration at index', idx)
        print(repr(content[idx:idx+300]))