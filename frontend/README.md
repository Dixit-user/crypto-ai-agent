# Crypto Scalping AI — Futures Dashboard (Vanilla HTML/CSS/JS)

Zero-build frontend for the Binance **USDT-M perpetual futures** scalping + intraday board.
No React, no npm, no external CDN. Charts are drawn with a small custom canvas engine (`chart.js`).

## Run

1. Start the backend API (from project root, port 8000):
   ```powershell
   .venv\Scripts\python.exe -m uvicorn api.main:app --host 127.0.0.1 --port 8000
   ```
   Or run the full agent + API stack: `python main.py --with-api`.
2. Open one of:
   - Static server (recommended): double-click `start_frontend.bat`, then open <http://127.0.0.1:5173>.
     Or manually: `python -m http.server 5173 --bind 127.0.0.1 --directory frontend`
   - Backend mount: restart the API, then open <http://127.0.0.1:8000/ui/>.
   - Direct file open also works: open `frontend/index.html` (it defaults to `http://127.0.0.1:8000`).

The frontend resolves the API base automatically:
- Same origin when served from port `8000` (e.g. `/ui/`).
- `http://127.0.0.1:8000` otherwise (including `file://` and the static 5173 server).
- Optional overrides: `?api=http://host:port` query string or `localStorage["csai.api_base"]`.

## What it shows

- **Top-5 opportunity board** (USDT-M futures only): LONG/SHORT, READY ALERT vs WATCH/STRONG WATCH,
  entry zone, stop loss, T1/T2 with R:R, strategy, holding time, confidence bar, risk size,
  pattern/late-entry context, guidance, and lock countdown.
- **Idea sources**: live radar (`/api/audit/opportunities`) → latest scan snapshot
  (`/api/audit/latest` summary, including stale snapshots) → active signals fallback
  (`/api/signals/active`). Previous board is kept on transient errors.
- **Price chart**: live Binance futures candles for `1m | 3m | 5m | 15m | 1h | 4h`, volume,
  entry zone, SL/T1/T2 overlays, crosshair tooltip, and 15s auto-refresh.
- **Trade plan**: full levels, risk/size, expected hold, move stats, funding/OI, evidence,
  late-entry warning, and why it is not an alert yet.
- **Scan audit**: funnel from universe → published, per-symbol table with
  `● On board` rows first and `○ Rejected` rows with the final failed gate, status counts,
  top rejection reasons, search, All/On board/Rejected filters, and progressive "Show more".
- **Backtest** (POST `/api/signals/backtest`; requires the agent runtime, shows a clear error otherwise).
- **Header**: WebSocket status, scan status, circuit breakers, API key presence, universe count,
  BTC 1m move, last scan, live USD/INR rate, and INR/USDT display toggle.
- **Banners**: backend offline, circuit-breaker pause, stale scan snapshot.

All order levels are computed in USDT; INR is display-only and uses `/api/market/fx` (fallback ₹88/USDT).
Manual execution only — the dashboard never places orders and holds no spot trading logic.

## Files

- `index.html` — app shell
- `styles.css` — dark responsive theme
- `app.js` — API calls, rendering, filters/search, currency toggle, WebSocket, timers
- `chart.js` — dependency-free canvas candlestick + volume chart
