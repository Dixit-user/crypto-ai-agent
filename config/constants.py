"""Hard-coded thresholds and weights from the system blueprint.

Every number that appears in the filtering / scoring specification lives here so
that a single file can be tuned during the weekly calibration routine.
"""
from __future__ import annotations

# --------------------------------------------------------------------------- #
# Phase 2 - Universe scanner
# --------------------------------------------------------------------------- #
MIN_QUOTE_VOLUME_24H = 10_000_000.0      # USDT (retail-scale floor; env-overridable)
MAX_SPREAD_PCT = 0.05                      # percent
MIN_ORDER_BOOK_DEPTH_USDT = 25_000.0      # USDT on BOTH sides
DEPTH_BAND_PCT = 0.10                      # cumulative depth band around mid (percent)
LIQUIDITY_PERCENTILE_TOP = 0.30                      # cumulative depth band around mid (percent)
MAX_ZERO_VOLUME_CANDLES = 0                # last 3 candles must all trade
MAX_DATA_AGE_MS = 120_000                  # reject candles older than 2 minutes

# --------------------------------------------------------------------------- #
# V3 Phase 2 - Liquidity Tiers
# --------------------------------------------------------------------------- #
LIQUIDITY_TIER_A_MIN_VOLUME = 50_000_000.0   # Tier A: 24h quote turnover >= $50M
LIQUIDITY_TIER_B_MIN_VOLUME = 10_000_000.0   # Tier B: $10M–$50M
LIQUIDITY_TIER_C_MIN_VOLUME = 2_000_000.0    # Tier C: $2M–$10M
# Tier D: Below $2M (rejected by default)
INITIAL_MAX_SPREAD_PCT = 0.15                  # Initial spread threshold (percent)

ATR_1M_MIN_PCT = 0.01      # Lowered to catch more opportunities
ATR_1M_MAX_PCT = 2.00
ATR_3M_MIN_PCT = 0.05      # Lowered from 0.20
ATR_3M_MAX_PCT = 3.00
MIN_RVOL = 0.5             # Lowered from 1.0 to catch more symbols
PRICE_CHANGE_MIN_PCT = 0.01 # Lowered from 0.1 to catch more moves
PRICE_CHANGE_MAX_PCT = 5.0

Taker_RATIO_LONG = 1.2
Taker_RATIO_SHORT = 0.8
MIN_OI_CHANGE_PCT = 0.5
MAX_FUNDING_RATE = 0.0005                  # 0.05 % (Binance decimal notation)

# --------------------------------------------------------------------------- #
# V3 Phase 4 - Early Momentum & Volume Anomaly Detection (Engine A)
# --------------------------------------------------------------------------- #
MOMENTUM_VOLUME_ZSCORE_THRESHOLD = 2.0      # Volume z-score > 2 = anomalous
MOMENTUM_VOLUME_LOOKBACK = 20               # Bars for volume average/std
MOMENTUM_PRICE_CHANGE_1M_THRESHOLD = 0.3    # 1m price change threshold %
MOMENTUM_PRICE_CHANGE_3M_THRESHOLD = 0.6    # 3m price change threshold %
MOMENTUM_PRICE_CHANGE_5M_THRESHOLD = 1.0    # 5m price change threshold %
MOMENTUM_TRADE_COUNT_ACCELERATION = 2.0     # Trade count 2x recent average
MOMENTUM_BODY_RANGE_MIN_RATIO = 0.5         # Candle body/range >= 0.5 = strong
MOMENTUM_ATR_EXPANSION_THRESHOLD = 1.5      # ATR 1.5x recent average
MOMENTUM_MOMENTUM_ACCELERATION_THRESHOLD = 2.0  # Rate of change 2x

# --------------------------------------------------------------------------- #
# V3 Phase 5 - Derivatives Intelligence (Engine B)
# --------------------------------------------------------------------------- #
DERIV_OI_SURGE_THRESHOLD = 5.0        # OI change > 5% = surge
DERIV_OI_LOOKBACK_MINUTES = 15        # OI change lookback window
DERIV_FUNDING_ANOMALY_THRESHOLD = 0.0001  # 0.01% = funding anomaly
DERIV_FUNDING_EXTREME_THRESHOLD = 0.0005  # 0.05% = extreme funding
DERIV_LONG_SHORT_RATIO_LONG_THRESHOLD = 1.5  # L/S > 1.5 = long crowded
DERIV_LONG_SHORT_RATIO_SHORT_THRESHOLD = 0.5  # L/S < 0.5 = short crowded
DERIV_PRICE_OI_DIVERGENCE_THRESHOLD = 0.5  # Price/OI divergence score

BTC_MAX_1M_CHANGE_PCT = 0.3
MIN_SR_DISTANCE_PCT = 0.5

MOS_THRESHOLD = 70.0
MOS_WEIGHTS = {
    "liquidity": 0.20,
    "volatility": 0.35,
    "derivatives": 0.25,
    "structure": 0.20,
}
MCP_MIN_QUALITY_SCORE = 60
MCP_SENTIMENT_MAX_POINTS = 5.0
MCP_WHALE_MAX_POINTS = 5.0
SHORTLIST_MIN = 10
SHORTLIST_MAX = 40
MAX_SYMBOLS_PER_SECTOR = 5

# --------------------------------------------------------------------------- #
# Phase 3 - Strategy detection
# --------------------------------------------------------------------------- #
VWAP_ZSCORE_PERIOD = 20
RSI_PERIOD = 14
EMA_FAST = 9
EMA_SLOW = 21
MACD_FAST = 12
MACD_SLOW = 26
MACD_SIGNAL = 9
ATR_PERIOD = 14
RVOL_LOOKBACK = 20
SWING_LOOKBACK = 10
REJECTION_WICK_RATIO = 0.60
RSI_OVERSOLD = 30.0
RSI_OVERBOUGHT = 70.0
ORDER_BOOK_IMBALANCE_MIN = 0.2
RECENT_HIGH_LOW_BARS = 15

# --------------------------------------------------------------------------- #
# Phase 5 - Prediction
# --------------------------------------------------------------------------- #
EPR_ATR_MULTIPLIER = 1.5
SL_ATR_BUFFER = 0.5
ENTRY_ATR_BUFFER = 0.2
TARGET_1_RR = 2.0
TARGET_2_RR = 3.0

PROB_BASE = 50
PROB_PRICE_CVD_CONFIRM = 15
PROB_VWAP_CONFIRM = 15
PROB_RVOL_CONFIRM = 10
PROB_STRUCTURE_CONFIRM = 10
PROB_BTC_CHAOS_PENALTY = 20
PROB_FUNDING_PENALTY = 10
PROB_NEWS_PENALTY = 50
PROB_MIN = 55
PROB_MAX = 85
PROB_FUNDING_EXTREME = 0.0003

# --------------------------------------------------------------------------- #
# Phase 6 - Risk
# --------------------------------------------------------------------------- #
DEFAULT_RISK_PER_TRADE_PCT = 1.0
MAX_LEVERAGE = 10.0
TQS_THRESHOLD = 75.0
MIN_RR = 2.0
TQS_TREND_VWAP_MAX = 30
TQS_ORDER_BOOK_MAX = 30
TQS_RR_MAX = 20
TQS_NEWS_MAX = 20
DAILY_LOSS_LIMIT_PCT = -3.0
MAX_CONCURRENT_TRADES = 2
SPREAD_SPIKE_PCT = 0.05
OUTPUT_TOP_N = 5
WATCH_STRONG_CONFIDENCE = 70               # radar: "strong watch" vs "early idea"
OUTPUT_MIN_N = 3

# --------------------------------------------------------------------------- #
# V3 Phase 1 - Trailing Stop & Break-Even
# --------------------------------------------------------------------------- #
TRAILING_STOP_ENABLED: bool = True         # Trail SL after T1 hit to lock profits
BREAK_EVEN_ON_T1: bool = True              # Move SL to entry when T1 is hit
TRAILING_STOP_BUFFER_PCT: float = 0.1      # Buffer below/above price for trailing stop (percent)
TRAILING_STOP_STEP_PCT: float = 0.2        # Minimum move required to trail SL further (percent)

# --------------------------------------------------------------------------- #
# V3 Phase 2 - Advanced Strategies
# --------------------------------------------------------------------------- #
# Order Block + FVG (Fair Value Gap)
OB_FVG_MIN_BODY_RATIO = 0.6          # Minimum body-to-range ratio for order block candle
OB_FVG_MIN_GAP_PCT = 0.05            # Minimum FVG gap size (percent)
OB_FVG_MAX_RETEST_DISTANCE_PCT = 0.2 # Max distance from price to FVG zone for retest (percent)

# VWAP Reclaim
VWAP_RECLAIM_MAX_DISTANCE_PCT = 0.3  # Max distance from VWAP for reclaim setup (percent)
VWAP_RECLAIM_MIN_RVOL = 1.5          # Minimum RVOL for VWAP reclaim confirmation

# RSI + MACD Divergence
DIVERGENCE_LOOKBACK = 10             # Bars to look back for divergence
DIVERGENCE_MIN_RSI_DIFF = 5.0        # Minimum RSI difference between price lows/highs
DIVERGENCE_MIN_MACD_DIFF = 0.0       # Minimum MACD histogram difference

# Volume Expansion
VOLUME_EXPANSION_MIN_RVOL = 2.0      # Minimum RVOL for volume expansion
VOLUME_EXPANSION_MIN_BODY_RATIO = 0.5 # Minimum body-to-range ratio for expansion candle

# --------------------------------------------------------------------------- #
# Phase 4 - News guard
# --------------------------------------------------------------------------- #
NEWS_LOOKBACK_MINUTES = 30
NEGATIVE_NEWS_KEYWORDS = (
    "hack", "exploit", "delist", "sec", "lawsuit", "ban", "fraud",
    "ponzi", "bankrupt", "investigation", "liquidation", "breach",
)
MACRO_BLACKOUT_BEFORE_MINUTES = 15
MACRO_BLACKOUT_AFTER_MINUTES = 30
HIGH_IMPACT_MACRO_EVENTS = ("CPI", "FOMC", "NFP", "Fed Rate Decision", "PCE", "Nonfarm Payrolls")

# --------------------------------------------------------------------------- #
# Streams / Redis
# --------------------------------------------------------------------------- #
KLINE_INTERVALS = ("1m", "3m", "5m", "15m", "1h")
HISTORICAL_KLINES = 1000

REDIS_KEYS = {
    "live_candle_1m": "live_candle_1m:{symbol}",
    "live_candle_3m": "live_candle_3m:{symbol}",
    "order_book": "order_book:{symbol}",
    "cvd": "cvd:{symbol}",
    "taker_ratio": "taker_ratio:{symbol}",
    "vwap": "vwap:{symbol}",
    "indicators": "indicators:{symbol}",
    "metrics": "metrics:{symbol}",
    "active_signals": "active_signals",
    "daily_pnl": "daily_pnl",
    "circuit_breaker_status": "circuit_breaker_status",
    "universe": "universe",
    "last_scan": "last_scan",
    "calibration": "calibration:weekly",
}

# --------------------------------------------------------------------------- #
# V3 Phase 1 - Candle Data Validation
# --------------------------------------------------------------------------- #
CANDLE_MAX_GAP_MINUTES = 5          # Reject if gap between candles exceeds this
CANDLE_MAX_PRANGE_PCT = 10.0        # Reject if high-low range exceeds this % of price
CANDLE_MIN_VOLUME = 0.0             # Volume must be >= 0
CANDLE_REJECT_INVALID_OHLC = True   # Reject candles where high < max(open,close) or low > min(open,close)

# --------------------------------------------------------------------------- #
# V3 Phase 1 - Server Time Sync
# --------------------------------------------------------------------------- #
SERVER_TIME_SYNC_INTERVAL_SECONDS = 300  # Sync with Binance server time every 5 min
SERVER_TIME_MAX_DRIFT_MS = 1000          # Warn if local clock drifts more than this

# --------------------------------------------------------------------------- #
# V3 Phase 1 - Event Deduplication & Out-of-Order
# --------------------------------------------------------------------------- #
EVENT_DEDUP_WINDOW_MS = 1000           # Window for deduplicating WS events
EVENT_MAX_OUT_OF_ORDER_SECONDS = 60    # Reject events older than this

# Cross-process bridge: the agent publishes here, the API process fan-outs to websockets.
SIGNAL_CHANNEL = "signals:live"

BINANCE_FUTURES_REST = "https://fapi.binance.com"
BINANCE_FUTURES_TESTNET_REST = "https://testnet.binancefuture.com"
BINANCE_FUTURES_WS = "wss://fstream.binance.com"
BINANCE_FUTURES_TESTNET_WS = "wss://stream.binancefuture.com"

# --------------------------------------------------------------------------- #
# Live execution hard safety limits (non-negotiable caps, even if env is looser)
# --------------------------------------------------------------------------- #
HARD_MAX_DAILY_LOSS_PCT = 3.0          # kill switch + flatten + 24h lock at -3%
DEFAULT_MAX_DAILY_LOSS_PCT = 2.5
HARD_MAX_OPEN_POSITIONS = 3            # hard cap; default 2
HARD_MAX_MARGIN_PER_TRADE_PCT = 20.0   # hard cap on initial margin per trade
EXECUTION_LOCK_HOURS = 24              # lock duration after kill switch / loss limit
ENTRY_FILL_TIMEOUT_SECONDS = 30        # cancel maker entry if unfilled
RECONCILE_INTERVAL_SECONDS = 45        # 30-60s reconciliation cadence
MAKER_ENTRY_TIF = "GTX"                # post-only
PROTECTIVE_WORKING_TYPE = "MARK_PRICE"
FUTURES_TAKER_FEE_PCT = 0.05           # 0.05% per side = 0.10% round trip baseline
FUTURES_MAKER_FEE_PCT = 0.02

# --------------------------------------------------------------------------- #
# Backtester realistic cost model (all percentages are absolute %, not decimal)
# --------------------------------------------------------------------------- #
BACKTEST_FEE_PER_SIDE_PCT = 0.05       # 0.10% round-trip taker
BACKTEST_SLIPPAGE_PCT = 0.025          # 0.025% per side = 0.05% round-trip
BACKTEST_FUNDING_RATE_8H_PCT = 0.01    # 0.01% per 8h funding
BACKTEST_MIN_PROFIT_FACTOR = 1.3       # live promotion gate: PF must be > 1.3
BACKTEST_MAX_DRAWDOWN_PCT = 15.0       # live promotion gate: DD must be < 15%
BACKTEST_MIN_TRADES = 20
BACKTEST_MIN_OOS_TRADES = 10
BACKTEST_OOS_SPLIT = 0.70              # 70% in-sample / 30% out-of-sample
# Regime labels used by walk-forward/out-of-sample validation
BACKTEST_REGIMES = ("trending", "sideways")

# Combined-stream templates used by the single multiplexed WebSocket connection.
STREAM_TEMPLATES = {
    "kline_1m": "{symbol}@kline_1m",
    "kline_3m": "{symbol}@kline_3m",
    "kline_5m": "{symbol}@kline_5m",
    "kline_15m": "{symbol}@kline_15m",
    "kline_1h": "{symbol}@kline_1h",
    "kline_4h": "{symbol}@kline_4h",
    "agg_trade": "{symbol}@aggTrade",
    "depth20": "{symbol}@depth20@100ms",
    "mark_price": "{symbol}@markPrice@1s",   # carries the funding rate
    "ticker_arr": "!ticker@arr",              # market-wide ticker (no symbol prefix)
    "force_order": "!forceOrder@arr",          # public liquidation events
}

DEFAULT_MACRO_EVENTS = [
    # Replace with a real calendar feed (see config/macro_events.json).
    {"name": "FOMC", "time": "2026-12-16T19:00:00Z", "impact": "high"}
]
