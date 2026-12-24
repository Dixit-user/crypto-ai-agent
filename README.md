# Crypto Scalping AI Agent (v2.0)

Semi-autonomous crypto scalping agent for Binance USDT-M perpetual futures.
It ingests 1m/3m data, filters 300+ contracts, detects Micro-Momentum and Liquidity-Sweep setups,
prices risk (SL/TP, R:R, position size, leverage), scores every candidate, and publishes a ranked
Top 3–5 list to a web dashboard, REST API, WebSocket stream and Telegram/Discord/email alerts.
The scanner, signals, backtester and optional execution engine are futures-only.

> **Execution is disabled by default.** By default the agent places no orders and API keys are
> optional/read-only. Live or testnet order execution is isolated in `engine/execution.py` and
> requires explicit opt-in (`EXECUTION_ENABLED=true`, plus live confirmations and API-key hygiene
> confirmation). See [docs/LIVE_EXECUTION.md](docs/LIVE_EXECUTION.md) and
> [docs/VPS_DEPLOYMENT.md](docs/VPS_DEPLOYMENT.md).

---

## Features by phase

| Phase | What it does |
| --- | --- |
| 1 · Data | Binance USDⓈ-M Futures SDK for REST market data + existing multiplexed WebSockets: 1m/3m klines, aggTrades (CVD, taker buy/sell), `depth20@100ms`, mark price / funding. A REST reconciliation pass keeps candles, order books and funding fresh when a stream is unavailable. Snapshots mirrored to Redis, candles to TimescaleDB/PostgreSQL. By default the SDK is used for read-only market data only. |
| 2 · Filters | Liquidity → Volatility → Derivatives → Market structure. Survivors get a **MOS** score; only MOS ≥ 70 reach the strategy engine. |
| 3 · Analysis | EMA 9/21, VWAP (daily reset) + z-score, RSI, ATR 1m/3m, RVOL, MACD, Bollinger, support/resistance, order-book imbalance, liquidity voids. |
| 4 · Guard | CryptoPanic/Twitter/Reddit headlines + macro calendar blackout. Negative news hard-caps probability; blackout suppresses new signals. |
| 5 · Prediction | Expected price range (EPR), SL/T1/T2 with ATR + structure + order-book adjustment, R:R ≥ 1:2 (T2 = 1:3), calibrated probability %. |
| 6 · Risk & score | 0.5–1 % risk sizing, leverage capped at 10×, TQS (0–100) with hard threshold ≥ 75, circuit breakers, Top-N ranking. |
| 7 · Output | FastAPI REST + WebSocket, vanilla HTML/CSS/JS dashboard (custom canvas candlesticks), trade journal, alerts. |
| 8 · Learning | Every signal's outcome is tracked against subsequent candles; daily summary, weekly performance + calibration report (advisory threshold suggestions), journal sync. |

### Strategies

- **A · Micro-Momentum breakout** — price above/below VWAP, RVOL expansion, taker-flow imbalance,
  positive/negative CVD slope, order-book imbalance in the trade direction, enough room to the next
  S/R level.
- **B · Liquidity Sweep / fade** — a stop-run through a prior swing high/low that is reclaimed,
  confirmed by a failing CVD push and a reversal in book imbalance.

### Signal output

Each signal contains: symbol, direction, strategy, entry zone, stop loss, Target 1,
Target 2, R:R, TQS, probability, position size (USDT), leverage, MOS and a human-readable reason.
Only signals with **TQS ≥ 75** are published, ranked highest-first, capped at `OUTPUT_TOP_N` (default 5).

---

## Quick start (local, Windows / PowerShell)

> Python **3.11–3.12** is recommended (the Docker image uses 3.12). The pinned
> `requirements.txt` targets those versions; on newer interpreters install with
> relaxed pins or use the container.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env      # then edit if you want alerts / API keys

# Optional infrastructure (Redis + TimescaleDB)
docker compose up -d postgres redis

# Using an existing local PostgreSQL/Redis instead of Docker? Create the DB once:
#   createdb -U postgres crypto_scalping
# Tables are created automatically at startup; Redis is optional (in-memory fallback).


# Seed state and run a single scan (WebSocket ingestion is skipped automatically)
python main.py --once

# Full 24/7 agent + dashboard API in one process (no Redis needed)
python main.py --with-api

# Full 24/7 agent only (split mode: run uvicorn separately, needs Redis)
python main.py
```

`--with-api` serves the dashboard API on `http://localhost:8000` straight from the agent's
in-process `MarketState`, so the UI shows live data without Redis or Docker. In split mode
(agent and API as separate processes/containers) the API reads the Redis snapshots instead;
if Redis is also unavailable it falls back to the persisted PostgreSQL candles and signals,
so a plain `python main.py` + `uvicorn` pair still fills the dashboard.
The API-only process does not run market scans. Run `python main.py --with-api` for a
single-process live dashboard, or start both the agent and API with Redis in split mode.
Stored opportunities older than two scan intervals are hidden and the dashboard asks you
to restart the agent rather than presenting yesterday's prices as current.

If you prefer to run the API separately anyway:

```powershell
uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload
```

The `main:app` ASGI import also exposes this same dashboard API for compatibility.

Run the dashboard in a second terminal (no npm/build step — plain HTML/CSS/JS):

```powershell
.\start_frontend.bat
# http://127.0.0.1:5173  (static server; calls the API at http://127.0.0.1:8000)
```

Alternatively restart the API and open <http://127.0.0.1:8000/ui/> (the backend serves `frontend/`).
See `frontend/README.md` for details.

The header has a **₹ INR / $ USDT** toggle. INR is the default display currency: levels, position
sizes and chart prices are converted with a reference USD/INR rate (live hourly refresh, configurable
fallback). Order prices and sizes are still denominated in **USDT** — the raw USDT entry zone is shown under each rupee
price. Change the default with `DISPLAY_CURRENCY` / `USD_INR_RATE`.

## Phase 1 advanced scanner features

- RSI, MACD, stochastic oscillator, Bollinger Bands, and ADX are calculated in `analysis/indicators.py`.
- Market structure uses 5m, 15m, and 1h trend alignment plus ADX momentum and RSI/MACD confirmation.
- Swing support/resistance levels and confirmed candlestick patterns feed entry and invalidation levels.
- The opportunity radar combines 1m/5m/15m momentum with multi-timeframe alignment and trend indicators.
- MOS includes the structure stage: liquidity 35%, volatility 25%, derivatives 20%, and structure 20%.

## Phase 2 market intelligence

- Volume profile calculates POC, 70% value area, high-volume nodes, and low-volume gaps.
- Market regime classification identifies trending/ranging/transitional markets and volatility regimes.
- ATR thresholds adapt to each symbol's historical percentile distribution.
- Derivatives intelligence combines OI, funding dynamics, taker flow, CVD, whale clusters, and crowding.
- Historical OI and funding history are fetched through public USDⓈ-M Futures market-data endpoints;
  these do not require putting a trading secret into an MCP process. OI history is limited to the
  recent 30-day window provided by Binance.
- Binance `!forceOrder@arr` events feed live 5m/15m liquidation volume, dominant liquidated side,
  largest event, cascade score, and ATR-distance concentration clusters.
- Liquidity ranking uses universe percentile rank; the default threshold keeps the top 30% of quote-volume symbols.
- Volatility scoring uses normalized ATR (`current ATR / 30-day average ATR`); expansion above 1.20 adds bullish momentum evidence.
- Exact confluence signals require trend alignment, momentum trigger, CVD/OI derivatives confirmation, and confirmed candlestick or support/resistance price action.
- Trade plans use 1.5x ATR15m stop losses, nearest 15m structure targets, and reject setups below 1:2 risk/reward.
- Position sizing defaults to 1% account risk and supports 1-2% configured risk.
- High-RVOL momentum mode relaxes ATR and 1m price-change caps; base limits are ATR1m 2%, ATR3m 3%, and 1m move 5%.
- Historical parameter grids and walk-forward validation are available through
  `python -m backtester --symbols ETHUSDT --days 90` (or the compatibility wrapper
  `python scripts/backtester.py --symbol ETHUSDT --days 90`).

For the conservative multi-symbol walk of RVOL and 1m ATR parameters:

```powershell
python -m backtester --symbols BTCUSDT ETHUSDT SOLUSDT --days 90
python -m backtester --symbols BTCUSDT ETHUSDT SOLUSDT --days 90 --apply
```

The report is written to `reports/backtester/results.json` and CSV. Results deduct realistic
round-trip fees (0.05% per side default), entry/exit slippage (0.025% per side default) and 8-hour
funding (0.01% default), then evaluate out-of-sample and trending/sideways regimes. `--apply`
updates `MIN_RVOL` and `ATR_1M_MAX_PCT` only when a candidate has 20+ trades, profit factor
above 1.3, maximum drawdown below 15%, plus passing out-of-sample and regime checks. Use the
backtester gate **before** enabling any live execution.

Useful flags / env for a quick local run:

```powershell
$env:MAX_SYMBOLS = "40"     # seed only 40 contracts
python main.py --once --no-ws
```

A `--once` run seeds candles **and an order-book snapshot** over REST, so the four filters can be
evaluated without waiting for the WebSocket. Calm markets legitimately produce zero signals; the
filters are meant to reject most of the universe.

Some corporate networks / exchange edges only deliver the `trade` and `depth` streams. The agent
detects silent candle/funding streams and reconciles candles, order books and funding over bounded
REST calls at each scan; taker flow is derived from the taker-buy volume already present in Binance
klines. You will see `REST reconciliation: N symbols` in the log. Force that path offline with:

```powershell
python -m scripts.fallback_smoke
```

If Redis or PostgreSQL are missing the agent keeps running with in-memory fallbacks; the header shows
`mem` for that dependency.

Binance Developer Center documents REST and WebSocket market-data APIs and official SDKs, not a
generic Binance-hosted MCP URL. This project therefore uses Binance REST for OI/funding data and
its existing aggregate-trade stream for local whale detection. Binance Square sentiment is not
enabled without a documented/approved endpoint or provider.

References: [USDⓈ-M Open Interest Statistics](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Open-Interest-Statistics),
[Funding Rate History](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Funding-Rate-History),
and [Binance Python Connectors](https://github.com/binance/binance-connector-python).

This repository also provides its own **read-only MCP server** (not an official Binance-hosted
server) through `.vscode/mcp.json`. Reload VS Code after opening the workspace to expose tools for
24h ticker, klines, OI history, funding history and order book. The config uses the project's
`.venv\Scripts\python.exe` on Windows (change it to `.venv/bin/python` on macOS/Linux). The server
exposes no order, withdrawal, transfer or account tools and makes public REST requests without
sending API-key headers. You can also run it directly with `python -m mcp.server`.

---

## Docker Compose (full stack)

```powershell
Copy-Item .env.example .env
docker compose up --build
```

| Service | Port | Description |
| --- | --- | --- |
| `api` | 8000 | FastAPI REST + WebSocket + Swagger at `/docs`; dashboard at <http://localhost:8000/ui/> |
| `agent` | — | Scanner/orchestrator (`python main.py`) |
| `postgres` | 5432 | TimescaleDB (hypertables for candles & derivatives) |
| `redis` | 6379 | Live snapshots, circuit breaker state, signal pub/sub bus |

The API image serves the static `frontend/` dashboard directly at `/ui/`, so there is no separate
frontend container or Nginx proxy to build.

The agent publishes new signals to the Redis channel `signals:live`; the API process subscribes and
fans them out to every connected dashboard tab, so the containers stay decoupled.

---

## API

All JSON endpoints are under `/api`; interactive docs at `http://localhost:8000/docs`.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Process health, Redis/DB/WS status, uptime |
| GET | `/api/market/overview` | Status, universe size, BTC 1m move, circuit breaker |
| GET | `/api/market/symbols` | Symbols currently in memory |
| GET | `/api/market/fx` | USD/INR reference rate for the rupee display |
| GET | `/api/audit/latest` | Latest scan audit: funnel summary + per-symbol "why not selected?" rows |
| GET | `/api/audit/opportunities` | Latest ranked dashboard ideas, including WATCH opportunities |
| GET | `/api/audit` | Recent scan summaries (rows omitted) |
| GET | `/api/audit/{scan_id}` | One scan's audit rows |
| GET | `/api/market/scanner` | Compact legacy scanner report (scanned/liquid/passed) |
| GET | `/api/market/{symbol}` | Snapshot (price, RSI, ATR, funding, OI change, MOS…) |
| GET | `/api/market/{symbol}/candles?interval=1m\|3m\|5m\|15m\|1h\|4h&limit=200` | OHLCV for charts (served from Binance for the exact interval, so timestamps match the exchange) |
| GET | `/api/market/{symbol}/orderbook` | Top 20 bids/asks + imbalance |
| GET | `/api/signals/active` | Current active signals |
| GET | `/api/signals/history?hours=24` | Historical signals |
| GET | `/api/signals/performance?days=7` | Win rate, profit factor, PnL, counts |
| GET | `/api/signals/calibration?days=7` | Weekly calibration report + advisory threshold overrides |
| POST / GET | `/api/signals/backtest` | Backtest with realistic costs + OOS/regime validation |
| GET / POST | `/api/signals/kill-switch` | Protection status / emergency kill switch (flattens and locks 24h when execution is active) |
| GET | `/api/signals/{signal_id}` | Single signal |
| PATCH | `/api/signals/{signal_id}/status` | Update status/outcome |
| GET | `/api/journal` | Trade journal (auto-journaled signals + your manual fills) |
| POST | `/api/journal` | Log a manual execution |
| PATCH | `/api/journal/{trade_id}` | Update a journal entry |
| WS | `/ws/signals` | Live signal push |

### Scan audit ("Why not selected?")

Every scan persists one `scan_audits` row with the selection funnel and one row per symbol. Each
symbol row records the measured features (24h volume, spread, top-5 depth, 1m/5m/15m returns,
RVOL, ATR, OI change, funding), pass/fail plus reason codes for the liquidity / volatility /
derivatives / structure / MOS stages, the later gates (news, strategy, trade parameters, TQS,
risk), and whether the setup was published. The dashboard tab **Why not selected?** reads this
feed. The audit is read-only: scan thresholds are unchanged and only the weekly calibration
review should propose adjustments.

---

## Configuration

Everything is environment-driven (`.env`, see `.env.example`). Key settings:

| Variable | Default | Notes |
| --- | --- | --- |
| `BINANCE_API_KEY` / `BINANCE_API_SECRET` | empty | Optional for public data; required for testnet/live execution. Live keys: futures-only, withdrawals off, VPS static IP whitelisted |
| `EXECUTION_ENABLED` / `EXECUTION_DRY_RUN` | `false` / `true` | Opt-in isolated execution engine; dry-run validates and logs orders without sending them |
| `EXECUTION_TESTNET` / `BINANCE_TESTNET` | `true` / `false` | Non-dry-run execution defaults to testnet; when enabled these must agree. Live requires `EXECUTION_LIVE_CONFIRM=I_UNDERSTAND_LIVE_RISK` and `EXECUTION_API_KEY_HYGIENE_CONFIRMED=true` |
| `EXECUTION_AUTO_ENTRY` | `false` | Submit published signals to the execution engine automatically (opt-in) |
| `EXECUTION_MAX_OPEN_POSITIONS` / `EXECUTION_MAX_MARGIN_PER_TRADE_PCT` / `EXECUTION_MAX_DAILY_LOSS_PCT` | `2` / `10` / `2.5` | Hard-coded caps: 3 positions, 20% margin, 3% daily loss. Breach flattens, cancels orders and locks for 24h |
| `EXECUTION_RECONCILE_SECONDS` | `45` | REST reconciliation against `positionRisk`/`openOrders`; allowed range 30–60s |
| `BACKTEST_FEE_PER_SIDE_PCT` / `BACKTEST_SLIPPAGE_PCT` / `BACKTEST_FUNDING_RATE_8H_PCT` | `0.05` / `0.025` / `0.01` | Realistic cost model; `BACKTEST_OOS_SPLIT=0.70` sets in/out-of-sample split |
| `MAX_SYMBOLS` | `0` | `0` = all tradable USDT-M contracts; small values speed up tests |
| `SCAN_INTERVAL_SECONDS` | `60` | Scan loop aligns to the next 1m candle close |
| `REST_CONCURRENCY` | `12` | Parallel REST requests during seeding |
| `REST_WEIGHT_LIMIT` | `1800` | Client-side request-weight budget per minute (Binance cap 2400) |
| `SCAN_AUDIT_KEEP` | `120` | Recent scans kept for the "Why not selected?" audit (~2 hours at 1/min) |
| `ACCOUNT_BALANCE_USDT` / `AVAILABLE_MARGIN_USDT` | `10000` / `2000` | Used for position sizing |
| `RISK_PER_TRADE_PCT` | `0.5` | 0–5, validated |
| `MAX_LEVERAGE` | `10` | Hard cap; the engine also caps by stop distance |
| `OUTPUT_TOP_N` | `5` | Max ranked signals per scan |
| `WATCH_STRONG_CONFIDENCE` | `70` | Radar grade: `STRONG WATCH` at/above this confidence, otherwise `WATCH` (early idea) |
| `SCALP_LOCK_MINUTES` | `15` | Keep a scalp idea on the board for its full holding window |
| `INTRADAY_LOCK_MINUTES` | `240` | Keep an intraday idea on the board for up to 4 hours |
| `LATE_MOVE_MAX_PCT` | `2.0` | Skip/warn when the 15m move is already this large (no chasing) |
| `LATE_DISTANCE_ATR` | `2.5` | Skip/warn when price is this many 1m ATRs away from VWAP/EMA |
| `PATTERN_MIN_VOLUME_RATIO` | `1.2` | Pattern candle must trade at least this much above its recent average volume |
| `PATTERN_SR_MAX_DISTANCE_PCT` | `0.5` | Pattern must form within this % of support/resistance |
| `DISPLAY_CURRENCY` | `INR` | Dashboard display only (`INR` or `USDT`); orders stay in USDT |
| `USD_INR_RATE` | `88.0` | Fallback USD/INR rate when the live feed is offline |
| `REQUIRE_OI_DATA` | `false` | `true` = reject candidates when OI history is unavailable |
| `MIN_QUOTE_VOLUME_24H` | `10000000` | 24h quote-volume floor per contract (USDT) |
| `MAX_SPREAD_PCT` | `0.05` | Maximum bid/ask spread, in percent |
| `MIN_ORDER_BOOK_DEPTH_USDT` | `25000` | Minimum depth on **both** sides |
| `DEPTH_BAND_PCT` | `0.10` | Cumulative depth band around mid; gate uses the deeper of top-5 vs band |
| `NEWS_CHECK_ENABLED` | `true` | Set `false` for a quiet offline run |
| `CRYPTOPANIC_API_KEY`, `TWITTER_BEARER_TOKEN`, `REDDIT_*` | empty | News guard degrades gracefully without them |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | empty | Telegram alerts only for `TQS ≥ TELEGRAM_MIN_TQS` (default 85) |
| `DISCORD_WEBHOOK_URL` | empty | Discord gets every published signal |
| `EMAIL_*` | disabled | Optional SMTP summary |
| `MACRO_CALENDAR_PATH` | `config/macro_events.json` | Blackout windows before/after high-impact events |

Copy `.env.example` to `.env` and enter any private credentials there; `.env` is ignored by git.

Thresholds (MOS ≥ 70, TQS ≥ 75, R:R ≥ 1:2, min RVOL/OI change/spread, score weights) live in
`config/constants.py`. The liquidity floor can be overridden per deployment with
`MIN_QUOTE_VOLUME_24H`, `MAX_SPREAD_PCT` and `MIN_ORDER_BOOK_DEPTH_USDT` (defaults are
retail-scale: $10M / 0.05% / $25k). The "Top opportunities" panel always shows the best 5
scalps/intraday ideas ranked by confidence; the stricter gates only decide which one is
published as a READY alert. Each idea is **locked for its holding window** (15 min scalp /
4 h intraday) so it does not vanish after two scans; the stop moves to entry after target 1.
While locked, the plan levels (entry, stop, targets) stay frozen, but the live context
(current price, gate, confidence band, chart timeframe and "what to do now" advice) refreshes
every scan — so the card tells a beginner whether price is inside the entry zone, has not
reached it yet, or has already run too far to chase. The chart auto-selects 3m for scalps and
15m for intraday ideas and supports 1m/3m/5m/15m/1h/4h; candle timestamps are exchange open
times shown in your local timezone, and the chart reloads every 15 s. Symbols whose latest
candle is stale are excluded from the board; REST refresh now recovers an individual stale
symbol even while other WebSocket streams remain active.
Entries are pattern-checked (hammer, engulfing, wide-range continuation) and a pattern only
counts when the **next closed candle confirms** it, its volume is above average and it forms
within `PATTERN_SR_MAX_DISTANCE_PCT` of a support/resistance level. A **confirmed reversal
candle on the entry timeframe (3m scalp / 15m intraday) can flip the short-term side** even
when slower momentum disagrees, because that is the freshest price evidence. A pattern on the
latest closed candle that still lacks its next-candle confirmation is shown as **forming —
wait for the candle to close**, and it lowers confidence / blocks a `STRONG WATCH` instead of
being silently ignored. Ideas whose move is already extended (> `LATE_MOVE_MAX_PCT` in 15m or
too far from VWAP/EMA) are marked **late** and never shown as a strong fresh entry, with advice
to wait for a pullback. Fresh entries rank above extended ones, and every card carries a
`rank_note` explaining the order (for example why an 88-confidence extended idea sits below a
fresh 71, or why a 77-confidence WATCH sits below a 70 STRONG — grade is checked first). A locked idea only changes side when the opposite move is genuinely strong or a
reversal candle confirms (so the board does not flip LONG/SHORT every scan). The "what to do"
text names the token, the distance from the entry zone in percent, the exact zone and stop,
so two cards never share the same generic sentence. The "Why not selected?" audit marks rows
that also appear in Top opportunities as `on board` (rejected by the strict gate but still a
watch idea, not a READY alert). Each card also names the **strategy**
(trend pullback, reversal at support/resistance, breakout continuation) and a confidence band
(`High` / `Good` / `Moderate` / `Low`) with an explicit note that confidence is setup quality,
not a win probability. In a very quiet but fresh market the panel can show up to 5 ideas,
marked `WATCH` with a "market is quiet" note. It intentionally shows no trade ideas when
market data is stale.

---

## Database

The schema is created automatically at startup (`database.crud.init_db`). Alembic is also wired up:

```powershell
alembic upgrade head
alembic revision --autogenerate -m "change description"
```

Tables: `symbols_metadata`, `candles_1m`, `derivatives_metrics`, `signals_and_predictions`,
`trade_journal`, `system_logs`. `candles_1m` and `derivatives_metrics` are converted to TimescaleDB
hypertables when the extension exists; plain PostgreSQL works otherwise.

---

## Tests

```powershell
pytest -q
```

The suite covers the filters, strategy detection, prediction/R:R, sizing and leverage caps, TQS
scoring, the full synthetic scan → risk pipeline, API endpoints (with memory fallback), and
orchestrator publishing/deduplication — no live Binance connection required. `tests/conftest.py`
points `DATABASE_URL`/`REDIS_URL` at a closed port so tests always use the in-memory fallbacks and
never touch a running local database.

Offline pipeline demo:

```powershell
python -m scripts.smoke_pipeline
```

---

## Project layout

```
config/       settings, thresholds, macro calendar
data/         Binance REST/WS clients, state synchroniser, Redis mirror, type contract
filters/      liquidity, volatility, derivatives, market structure, scanner (MOS)
analysis/     indicators, order book, strategies A/B, news + macro guard
engine/       prediction, risk, scoring, paper execution, backtest engine, isolated execution
database/     SQLAlchemy models, async CRUD, Alembic migrations
api/          FastAPI app, routes, schemas, runtime bridge, WS broadcast
output/       signal formatter, alert channels (Telegram/Discord/email), operational alerts
frontend/     vanilla HTML/CSS/JS dashboard (dependency-free canvas candlesticks)
scripts/      offline pipeline smoke test, WS/liquidity diagnostics, REST fallback check
docs/         VPS deployment, API-key hygiene and live-rollout runbook
tests/        pytest suite
main.py       orchestrator + CLI (`--once`, `--no-ws`, `--with-api`)
```

---

## Operational notes & limitations

- **Execution is opt-in and off by default.** No withdrawals or transfers are supported; without
  `EXECUTION_ENABLED=true` the agent only scans, publishes signals and tracks outcomes. The
  dashboard/API still has no withdraw endpoint. See `docs/LIVE_EXECUTION.md` for the full safety model.
- **If you enable execution**, use a dedicated Binance Futures API key: futures trading enabled,
  withdrawals disabled, IP restricted to the VPS static IP. Never use a key with withdrawal or
  universal-transfer permission. Start on Binance Futures Testnet for at least 2 weeks before
  micro-capital live testing.
- Isolated live execution submits a maker-first `LIMIT`/`GTX` entry (cancel on timeout), then
  immediately places `STOP_MARKET closePosition=True` and `TAKE_PROFIT_MARKET reduceOnly=True`
  T1/T2 orders using exchange `stepSize`/`tickSize`. Fills come from the User Data Stream; REST
  reconciliation syncs manual closes/changes every 30–60s. Quantity/price precision and unique
  `newClientOrderId` values prevent `-1111` precision errors and duplicate orders on retry.
- Scalping is high risk. Never risk more than 0.5–1 % of the account per trade; the 10× cap is a
  ceiling, not a target.
- Public Binance endpoints are used for market data. Without API keys, open-interest history may be
  unavailable; set `REQUIRE_OI_DATA=true` to enforce the strict blueprint rule, or leave it `false`
  to let those candidates through with a neutral derivatives score.
- News providers are best-effort and rate-limited; a provider failure never blocks scanning.
- REST calls honour `Retry-After`, retry 429/5xx with backoff, and self-throttle to
  `REST_WEIGHT_LIMIT` per minute, so seeding the full 500+ contract universe stays inside Binance's
  request-weight budget. A `418` IP ban is treated as fatal for that request instead of being
  retried, to avoid extending the ban.
- If the dashboard shows **OFFLINE**, the API or WebSocket is down — data still refreshes by polling.
- Past performance does not guarantee future results. Backtest and forward-test before risking capital.
*** End Patch
