# Live Execution Runbook (Binance USDT-M Futures)

The execution engine lives in `engine/execution.py` and is **isolated and disabled by default**.
`EXECUTION_ENABLED=false`, `EXECUTION_DRY_RUN=true`, `EXECUTION_TESTNET=true`. Importing the module
or starting the agent without explicit opt-in never sends orders.

## Safety model

- **Opt-in chain**: `EXECUTION_ENABLED=true` → dry-run (default) or testnet (`EXECUTION_TESTNET=true`)
  → live requires BOTH `EXECUTION_LIVE_CONFIRM=I_UNDERSTAND_LIVE_RISK` and
  `EXECUTION_API_KEY_HYGIENE_CONFIRMED=true`, plus `BINANCE_TESTNET=false` and
  `EXECUTION_TESTNET=false`. `validate_startup_config()` fails startup if these are inconsistent.
- **Hard-coded caps** (`config/constants.py`), enforced again in `SafetyGuard` even if env is looser:
  - max daily loss `3.0%` (default `2.5%`), max open positions `3` (default `2`),
    max margin per trade `20%` (default `10%`).
  - breach (kill switch or daily loss) cancels all open orders, flattens positions with
    `reduceOnly` market orders, and persists a **24-hour lock** in `EXECUTION_STATE_PATH`
    (`reports/execution_state.json`) so restarts cannot bypass it.
- **Precision**: exchange `exchangeInfo` `stepSize` / `tickSize` are fetched and all quantities/prices
  are rounded with `Decimal` before submission (prevents `-1111 Precision is over the maximum`).
- **Atomic bracket**: maker-first `LIMIT` + `GTX` (post-only) entry with timeout cancel (default 30s);
  immediately after a fill: `STOP_MARKET` with `closePosition=true` (no `quantity`/`reduceOnly`),
  and `TAKE_PROFIT_MARKET` T1/T2 with `reduceOnly=true` + exact rounded quantities. If the stop is
  rejected, the position is emergency-closed rather than left unprotected.
- **Idempotency**: deterministic unique `newClientOrderId` per intent/leg; retries of the same
  intent return `DUPLICATE_IGNORED` instead of placing a second order.
- **User Data Stream**: `listenKey` stream handles `ORDER_TRADE_UPDATE` and `ACCOUNT_UPDATE` for
  fills, partial fills, manual closes and balance/equity. No REST polling for fills.
- **Reconciliation**: every `EXECUTION_RECONCILE_SECONDS` (30–60s) compares local state to
  `positionRisk` and `openOrders`, adopts external/manual positions, removes closed ones, and warns
  about unprotected positions.
- **Telegram alerts**: trade fill, order rejection, WebSocket disconnect, HTTP 429/418 rate limit,
  safety lock, and reconciliation changes.

## Alerts / monitoring

Set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `.env` to receive operational alerts. Alerts are
plain-text so order IDs, error messages and symbols cannot break Markdown parsing.

## API key hygiene (mandatory before live)

Create a **dedicated** Binance Futures API key and verify all of the following in the Binance UI:

1. Futures trading enabled (USDT-M perpetuals) — spot/margin not needed.
2. Withdrawals **disabled**.
3. IP access restricted to the VPS static IP (e.g. AWS Tokyo `ap-northeast-1` or Singapore
   `ap-southeast-1` Elastic IP).
4. No universal transfer / sub-account transfer permissions.
5. Secret stored only in `.env` on the server, file mode `600`, never committed.

Set `EXECUTION_API_KEY_HYGIENE_CONFIRMED=true` only after checking all five.

## Staged rollout plan

1. **Backtest gate**: run `python -m backtester --symbols BTCUSDT ETHUSDT SOLUSDT --days 90`.
   Promote only candidates with ≥20 trades, Profit Factor > 1.3, max drawdown < 15%, plus passing
   out-of-sample (≥10 trades, PF > 1.3, DD < 15%) and trending/sideways regime checks. Costs already
   include fees (0.10% round-trip default), slippage (0.05% round-trip default) and funding.
2. **Testnet — minimum 2 weeks**: `EXECUTION_ENABLED=true`, `EXECUTION_DRY_RUN=false`,
   `EXECUTION_TESTNET=true`, `BINANCE_TESTNET=true`, `EXECUTION_AUTO_ENTRY=true`. Verify bracket
   placement, fills, partial fills, restart lock persistence, reconciliation of manual closes,
   kill switch flatten/lock, and all Telegram alerts.
3. **Live micro capital — 1 month**: set live confirmations and `EXECUTION_TESTNET=false`,
   `BINANCE_TESTNET=false`. Fund **$50–100** only and trade the minimum notional size permitted by
   the exchange filters. Keep max positions low (1–2) and margin cap at 5–10%.
4. **Scale only after 100+ live trades** show positive expectancy after fees/slippage/funding, with
   no safety violations, no orphaned positions, and drawdown within the backtested range.

## Operational emergency stop

- `POST /api/signals/kill-switch {"enabled": true}` sets the kill switch, cancels orders, flattens
  positions and starts the 24h lock.
- Restarting the process does **not** clear the lock: it is persisted at `EXECUTION_STATE_PATH`.
  `POST /api/signals/kill-switch {"enabled": false}` clears only the flag; the 24h lock remains
  until expiry. To deliberately reset after investigating, stop the agent and remove/edit
  `reports/execution_state.json` (operator action only).
- If the engine fails to start, auto-entry is disabled and a `EXECUTION STARTUP FAILED` alert is sent.

## Known constraints

- Binance forbids `reduceOnly` together with `closePosition=true`; the engine follows that rule.
- Live execution uses signed private REST endpoints plus a User Data Stream; testnet and live URLs
  differ and are selected by `EXECUTION_TESTNET` (kept consistent with `BINANCE_TESTNET`).
- Only USDT-M perpetual futures are supported. No spot, margin, options, withdrawal or transfer APIs.
