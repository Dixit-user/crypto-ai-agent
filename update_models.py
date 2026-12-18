with open('database/models.py', 'r', encoding='utf-8') as f:
    content = f.read()

# SymbolMetadata에 market_type 추가
old_symbols = '''class SymbolMetadata(Base):
    """Symbol metadata for USDT-M perpetual contracts."""
    __tablename__ = "symbols_metadata"

    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    # Binance base assets can exceed 10 chars (e.g. BROCCOLI714).
    base_asset: Mapped[str] = mapped_column(String(30), nullable=False)
    quote_asset: Mapped[str] = mapped_column(String(30), nullable=False)
    min_qty: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    tick_size: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())'''

new_symbols = '''class SymbolMetadata(Base):
    """Symbol metadata for USDT-M perpetual futures."""
    __tablename__ = "symbols_metadata"

    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    # Binance base assets can exceed 10 chars (e.g. BROCCOLI714).
    base_asset: Mapped[str] = mapped_column(String(30), nullable=False)
    quote_asset: Mapped[str] = mapped_column(String(30), nullable=False)
    min_qty: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    tick_size: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    market_type: Mapped[str] = mapped_column(String(10), nullable=False, default="FUTURES")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())'''

content = content.replace(old_symbols, new_symbols)

# Candle1m에 market_type 추가
old_candles = '''class Candle1m(Base):
    """1-minute candles for USDT-M perpetual futures."""
    __tablename__ = "candles_1m"

    time: Mapped[datetime] = mapped_column(DateTime, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    open: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    high: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    low: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    close: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    volume: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    quote_volume: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    trades_count: Mapped[int] = mapped_column(Integer, nullable=False)'''

new_candles = '''class Candle1m(Base):
    """1-minute candles for USDT-M perpetual futures."""
    __tablename__ = "candles_1m"

    time: Mapped[datetime] = mapped_column(DateTime, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    market_type: Mapped[str] = mapped_column(String(10), primary_key=True)
    open: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    high: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    low: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    close: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    volume: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    quote_volume: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    trades_count: Mapped[int] = mapped_column(Integer, nullable=False)'''

content = content.replace(old_candles, new_candles)

with open('database/models.py', 'w', encoding='utf-8') as f:
    f.write(content)

print('models.py updated successfully')
