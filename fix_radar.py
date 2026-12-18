with open('data/binance_rest.py', 'r') as f:
    content = f.read()

old = '''    async def seed_universe(self, symbols: list[str]) -> dict[str, SymbolData]:
        """Seed all symbols concurrently with bounded parallelism."""
        volumes = await self.all_quote_volumes()
        fundings = await self.all_funding_rates()

        async def one(symbol: str) -> tuple[str, SymbolData] | None:
            try:
                state = await self.build_symbol_state(
                    symbol, volumes.get(symbol, 0.0), fundings.get(symbol, 0.0)
                )
                return symbol, state
            except (RuntimeError, ValueError, aiohttp.ClientError) as exc:
                logger.warning(f"Skipping {symbol} during seed: {exc}")
                return None

        results = await asyncio.gather(*(one(symbol) for symbol in symbols))
        seeded: dict[str, SymbolData] = {}
        for result in results:
            if result:
                symbol, state = result
                seeded[symbol] = state
        return seeded'''

new = '''    async def seed_universe(self, symbols: list[str]) -> dict[str, SymbolData]:
        """Seed all symbols sequentially with delays to avoid rate limits.
        
        Processes symbols one at a time with a small delay between each to avoid
        hitting Binance rate limits (429 errors).
        """
        volumes = await self.all_quote_volumes()
        fundings = await self.all_funding_rates()

        seeded: dict[str, SymbolData] = {}
        
        for symbol in symbols:
            try:
                state = await self.build_symbol_state(
                    symbol, volumes.get(symbol, 0.0), fundings.get(symbol, 0.0)
                )
                seeded[symbol] = state
                logger.debug(f"Seeded {symbol}")
            except (RuntimeError, ValueError, aiohttp.ClientError) as exc:
                logger.warning(f"Skipping {symbol} during seed: {exc}")
                continue
            # Small delay between symbols to avoid rate limits
            await asyncio.sleep(0.3)
        
        logger.info(f"Seeded {len(seeded)} symbols successfully")
        return seeded'''

if old in content:
    content = content.replace(old, new)
    with open('data/binance_rest.py', 'w') as f:
        f.write(content)
    print('SUCCESS: seed_universe updated to process symbols sequentially')
else:
    print('ERROR: Could not find old code')
    print('Searching for seed_universe...')
    if 'async def seed_universe' in content:
        print('Found seed_universe but format differs')
    else:
        print('seed_universe not found at all')