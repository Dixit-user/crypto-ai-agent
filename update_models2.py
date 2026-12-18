with open('database/models.py', 'r', encoding='utf-8') as f:
    content = f.read()

# Candle1m에 market_type 추가
old_candles = '''class Candle1m(Base):
    """1-minute candles for USDT-M perpetual futures."""
    __tablename__ = "candles_1m"

    time: Mapped[datetime] = mapped_column(DateTime, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    open: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)'''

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

# DerivativesMetric에 market_type 추가
old_deriv = '''class DerivativesMetric(Base):
    __tablename__ = "derivatives_metrics"

    time: Mapped[datetime] = mapped_column(DateTime, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    open_interest: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)'''

new_deriv = '''class DerivativesMetric(Base):
    __tablename__ = "derivatives_metrics"

    time: Mapped[datetime] = mapped_column(DateTime, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    market_type: Mapped[str] = mapped_column(String(10), primary_key=True)
    open_interest: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)'''

content = content.replace(old_deriv, new_deriv)

# Signal에 market_type 추가
old_signal = '''    symbol: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    direction: Mapped[str] = mapped_column(String(10), nullable=False)'''

new_signal = '''    symbol: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    market_type: Mapped[str] = mapped_column(String(10), nullable=False, default="FUTURES")
    direction: Mapped[str] = mapped_column(String(10), nullable=False)'''

content = content.replace(old_signal, new_signal)

# TradeJournal에 market_type 추가 (symbol_id 대신 market_type + symbol 기준)
old_journal = '''class TradeJournal(Base):
    __tablename__ = "trade_journal"

    trade_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    signal_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("signals_and_predictions.signal_id", ondelete="SET NULL"),
        nullable=True,
    )'''

new_journal = '''class TradeJournal(Base):
    __tablename__ = "trade_journal"

    trade_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    signal_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("signals_and_predictions.signal_id", ondelete="SET NULL"),
        nullable=True,
    )
    symbol: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    market_type: Mapped[str] = mapped_column(String(10), nullable=False, default="FUTURES")'''

content = content.replace(old_journal, new_journal)

with open('database/models.py', 'w', encoding='utf-8') as f:
    f.write(content)

print('database/models.py updated successfully')