with open('data/binance_rest.py', 'r') as f:
    content = f.read()

# Find seed_universe method
start_line = None
for i, line in enumerate(content.split('\n')):
    if 'async def seed_universe(self, symbols: list[str]) -> dict[str, SymbolData]:' in line:
        start_line = i
        break

if start_line is None:
    print('ERROR: Could not find seed_universe method')
    exit(1)

# Find end of method
lines = content.split('\n')
end_line = len(lines)
for i in range(start_line + 1, len(lines)):
    if lines[i].startswith('    async def '):
        end_line = i
        break

# Build new seed_universe method
new_method = '''    async def seed_universe(self, symbols: list[str]) -> dict[str, SymbolData]:
        """Seed all symbols one at a time to avoid Binance rate limits.

        Processes symbols sequentially with a delay between each to avoid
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
            # Delay between symbols to avoid rate limits
            await asyncio.sleep(0.3)

        logger.info(f"Seeded {len(seeded)} symbols successfully")
        return seeded

'''

# Replace lines start_line:end_line
new_lines = content[:start_line] + new_method + content[end_line:]

with open('data/binance_rest.py', 'w') as f:
    f.write(new_lines)

print("SUCCESS: seed_universe updated to process symbols one at a time")