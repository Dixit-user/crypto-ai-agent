"""Environment driven settings.

Copy ``.env.example`` to ``.env`` and fill in the values you need.  Nothing in
this project places orders: API keys are only used for private account / OI
history endpoints and can be left empty for read-only operation.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ---- Application ----------------------------------------------------- #
    APP_NAME: str = "Crypto Scalping AI Agent"
    LOG_LEVEL: str = "INFO"
    LOG_FILE: str = str(_ROOT / "logs" / "agent.log")

    # ---- Binance --------------------------------------------------------- #
    BINANCE_API_KEY: str = ""
    BINANCE_API_SECRET: str = ""
    BINANCE_TESTNET: bool = False
    BINANCE_FUTURES_REST: str = "https://fapi.binance.com"

    # ---- Storage --------------------------------------------------------- #
    REDIS_URL: str = "redis://localhost:6379/0"
    DATABASE_URL: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/crypto_scalping"
    DB_ECHO: bool = False

    # ---- Universe / scanning -------------------------------------------- #
    MAX_SYMBOLS: int = 0                    # 0 = every tradable USDT-M contract
    SCAN_INTERVAL_SECONDS: int = 60
    HISTORICAL_KLINES: int = 1000
    REST_CONCURRENCY: int = 12
    REQUIRE_OI_DATA: bool = False   # strict blueprint mode: reject when OI is unavailable
    REST_WEIGHT_LIMIT: int = 1800   # client-side request weight per minute (Binance cap: 2400)
    SCAN_AUDIT_KEEP: int = 120      # recent scans kept for the "why not selected?" audit

    # ---- MCP intelligence layer (read-only) ------------------------------ #
    MCP_ENABLED: bool = False
    MCP_URL: str = ""
    MCP_TRANSPORT: str = "http"
    MCP_TIMEOUT_SECONDS: float = 2.0
    MCP_MAX_RETRIES: int = 2
    MCP_HEALTH_INTERVAL_SECONDS: int = 30
    MCP_MIN_QUALITY_SCORE: int = 60
    MCP_SENTIMENT_WEIGHT: float = 0.0
    MCP_WHALE_WEIGHT: float = 0.0
    MCP_ALLOWED_TOOLS: str = "market_data,derivatives,news,sentiment,whale"
    MCP_BLOCKED_TOOLS: str = "trade,order,withdraw,transfer,cancel,leverage,margin"

    # ---- Scanner liquidity floor ----------------------------------------- #
    # The blueprint's $100M/$100k numbers only match ~20 Binance contracts, so
    # the default here is a realistic retail floor. Raise them for strict mode.
    MIN_QUOTE_VOLUME_24H: float = 10_000_000.0
    MAX_SPREAD_PCT: float = 0.05
    MIN_ORDER_BOOK_DEPTH_USDT: float = 25_000.0
    DEPTH_BAND_PCT: float = 0.10
    LIQUIDITY_PERCENTILE_TOP: float = 0.30
    MAX_DATA_AGE_MS: float = 120_000.0    # reject candles older than 2 minutes

    # ---- V3 Phase 2 - Liquidity Tiers ----------------------------------- #
    LIQUIDITY_TIER_A_MIN_VOLUME: float = 50_000_000.0   # Tier A: >= $50M
    LIQUIDITY_TIER_B_MIN_VOLUME: float = 10_000_000.0   # Tier B: $10M–$50M
    LIQUIDITY_TIER_C_MIN_VOLUME: float = 2_000_000.0    # Tier C: $2M–$10M
    INITIAL_MAX_SPREAD_PCT: float = 0.15                # Initial spread threshold

    # ---- Display / currency ---------------------------------------------- #
    DISPLAY_CURRENCY: str = "INR"          # dashboard default: INR or USDT
    USD_INR_RATE: float = 88.0             # fallback reference rate
    FX_LIVE_ENABLED: bool = True           # refresh USD/INR from a free FX feed
    FX_REFRESH_SECONDS: int = 3600

    # ---- Account / risk -------------------------------------------------- #
    ACCOUNT_BALANCE_USDT: float = 10_000.0
    AVAILABLE_MARGIN_USDT: float = 2_000.0
    RISK_PER_TRADE_PCT: float = 1.0
    MAX_LEVERAGE: float = 10.0
    OUTPUT_TOP_N: int = 5
    WATCH_STRONG_CONFIDENCE: int = 70   # radar: "strong watch" vs "early idea"

    # ---- Radar locking / entry quality ----------------------------------- #
    # Keep a published/ranked idea on the board for its full holding window so
    # a scalp does not vanish 2 minutes after it appears.
    SCALP_LOCK_MINUTES: int = 15
    INTRADAY_LOCK_MINUTES: int = 240
    OPPORTUNITY_STATE_PATH: str = str(_ROOT / "reports" / "opportunities_lock.json")
    # Skip ideas whose move is already extended ("upper circuit" chasing).
    LATE_MOVE_MAX_PCT: float = 2.0        # absolute 15m return
    LATE_DISTANCE_ATR: float = 2.5        # price distance from EMA/VWAP in 1m ATRs
    # Candle patterns only count when they are tradeable, not decoration.
    PATTERN_MIN_VOLUME_RATIO: float = 1.2  # pattern candle vs prior average volume
    PATTERN_SR_MAX_DISTANCE_PCT: float = 0.5  # pattern must sit at support/resistance

    # ---- News / events --------------------------------------------------- #
    NEWS_CHECK_ENABLED: bool = True
    CRYPTO_NEWS_BASE_URL: str = "https://cryptocurrency.cv"
    CRYPTOPANIC_API_KEY: str = ""
    TWITTER_BEARER_TOKEN: str = ""
    REDDIT_CLIENT_ID: str = ""
    REDDIT_CLIENT_SECRET: str = ""
    MACRO_CALENDAR_PATH: str = str(_ROOT / "config" / "macro_events.json")

    # ---- Alerts ---------------------------------------------------------- #
    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_CHAT_ID: str = ""
    DISCORD_WEBHOOK_URL: str = ""
    TELEGRAM_MIN_TQS: int = 85
    EMAIL_ENABLED: bool = False
    EMAIL_SMTP_HOST: str = ""
    EMAIL_SMTP_PORT: int = 587
    EMAIL_USER: str = ""
    EMAIL_PASSWORD: str = ""
    EMAIL_TO: str = ""

    # ---- API ------------------------------------------------------------- #
    API_HOST: str = "0.0.0.0"
    API_PORT: int = 8000

    # ---- V3 Phase 1 - Kill Switch ---------------------------------------- #
    KILL_SWITCH_ENABLED: bool = False          # Emergency: stops all new signals

    # ---- V3 Phase 1 - Consecutive Loss & Drawdown Protection ----------- #
    MAX_CONSECUTIVE_LOSSES: int = 3            # Pause new signals after N consecutive losses
    MAX_DAILY_DRAWDOWN_PCT: float = -5.0       # Pause if daily drawdown exceeds this %
    MAX_WEEKLY_DRAWDOWN_PCT: float = -10.0     # Pause if weekly drawdown exceeds this %

    # ---- V3 Phase 1 - Trailing Stop & Break-Even ---------------------- #
    TRAILING_STOP_ENABLED: bool = True         # Trail SL after T1 hit to lock profits
    BREAK_EVEN_ON_T1: bool = True              # Move SL to entry when T1 is hit
    TRAILING_STOP_BUFFER_PCT: float = 0.1      # Buffer below/above price for trailing stop (percent)
    TRAILING_STOP_STEP_PCT: float = 0.2        # Minimum move required to trail SL further (percent)

    # ---- V3 Phase 2 - Whale Activity Monitor ----------------------------- #
    WHALE_TRADE_MIN_USDT: float = 50_000.0      # Minimum USDT value for a whale trade
    WHALE_CLUSTER_WINDOW_MINUTES: int = 5        # Time window for clustering whale trades
    WHALE_CLUSTER_MIN_COUNT: int = 3             # Min whale trades in window to signal cluster
    WHALE_BUY_SELL_IMBALANCE_RATIO: float = 2.0  # Buy/sell ratio for whale imbalance signal

    # ---- V3 Phase 1 - Candle Data Validation ------------------------------- #
    CANDLE_MAX_GAP_MINUTES: int = 5           # Reject if gap between candles exceeds this
    CANDLE_MAX_PRANGE_PCT: float = 10.0       # Reject if high-low range exceeds this % of price
    CANDLE_MIN_VOLUME: float = 0.0            # Volume must be >= 0
    CANDLE_REJECT_INVALID_OHLC: bool = True   # Reject invalid OHLC candles

    # ---- V3 Phase 1 - Server Time Sync ----------------------------------- #
    SERVER_TIME_SYNC_INTERVAL_SECONDS: int = 300   # Sync with Binance server time every 5 min
    SERVER_TIME_MAX_DRIFT_MS: int = 1000             # Warn if local clock drifts more

    # ---- V3 Phase 1 - Event Deduplication & Out-of-Order ----------------- #
    EVENT_DEDUP_WINDOW_MS: int = 1000        # Window for deduplicating WS events
    EVENT_MAX_OUT_OF_ORDER_SECONDS: int = 60 # Reject events older than this

    # ---- V3 Phase 4 - Early Momentum & Volume Anomaly Detection ---------- #
    MOMENTUM_VOLUME_ZSCORE_THRESHOLD: float = 2.0      # Volume z-score > 2 = anomalous
    MOMENTUM_VOLUME_LOOKBACK: int = 20                  # Bars for volume average/std
    MOMENTUM_PRICE_CHANGE_1M_THRESHOLD: float = 0.3     # 1m price change threshold %
    MOMENTUM_PRICE_CHANGE_3M_THRESHOLD: float = 0.6     # 3m price change threshold %
    MOMENTUM_PRICE_CHANGE_5M_THRESHOLD: float = 1.0     # 5m price change threshold %
    MOMENTUM_TRADE_COUNT_ACCELERATION: float = 2.0      # Trade count 2x recent average
    MOMENTUM_BODY_RANGE_MIN_RATIO: float = 0.5          # Candle body/range >= 0.5 = strong
    MOMENTUM_ATR_EXPANSION_THRESHOLD: float = 1.5       # ATR 1.5x recent average
    MOMENTUM_MOMENTUM_ACCELERATION_THRESHOLD: float = 2.0  # Rate of change 2x

    # ---- V3 Phase 5 - Derivatives Intelligence ------------------------------- #
    DERIV_OI_SURGE_THRESHOLD: float = 5.0         # OI change > 5% = surge
    DERIV_OI_LOOKBACK_MINUTES: int = 15           # OI change lookback window
    DERIV_FUNDING_ANOMALY_THRESHOLD: float = 0.0001  # 0.01% = funding anomaly
    DERIV_FUNDING_EXTREME_THRESHOLD: float = 0.0005  # 0.05% = extreme funding
    DERIV_LONG_SHORT_RATIO_LONG_THRESHOLD: float = 1.5  # L/S > 1.5 = long crowded
    DERIV_LONG_SHORT_RATIO_SHORT_THRESHOLD: float = 0.5  # L/S < 0.5 = short crowded
    DERIV_PRICE_OI_DIVERGENCE_THRESHOLD: float = 0.5  # Price/OI divergence score

    @field_validator("RISK_PER_TRADE_PCT")
    @classmethod
    def _valid_risk(cls, value: float) -> float:
        if not 0 < value <= 5:
            raise ValueError("RISK_PER_TRADE_PCT must be greater than 0 and at most 5")
        return value

    @field_validator("WHALE_TRADE_MIN_USDT")
    @classmethod
    def _valid_whale_min(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("WHALE_TRADE_MIN_USDT must be > 0")
        return value

    @property
    def futures_rest_url(self) -> str:
        return self.BINANCE_FUTURES_REST


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


settings = get_settings()


def validate_startup_config(config: Settings | None = None) -> list[str]:
    """Validate sensitive/runtime configuration without logging secret values."""
    active = config or settings
    errors: list[str] = []

    api_key = active.BINANCE_API_KEY.strip()
    api_secret = active.BINANCE_API_SECRET.strip()
    placeholders = {"", "your_api_key", "your_secret_key", "safe_dummy_key", "safe_dummy_secret"}
    key_configured = api_key.lower() not in placeholders
    secret_configured = api_secret.lower() not in placeholders
    if key_configured != secret_configured:
        errors.append("BINANCE_API_KEY and BINANCE_API_SECRET must both be configured or both be empty")

    rest_url = active.BINANCE_FUTURES_REST.strip().lower()
    if not rest_url.startswith(("http://", "https://")):
        errors.append("BINANCE_FUTURES_REST must be an absolute HTTP(S) URL")
    return errors


__all__ = ["Settings", "get_settings", "settings", "validate_startup_config"]
