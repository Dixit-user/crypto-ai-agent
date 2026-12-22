import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import * as api from "./api";
import Header from "./components/Header.jsx";
import PriceChart from "./components/PriceChart.jsx";
import OpportunityCard from "./components/OpportunityCard.jsx";
import OpportunityDetail from "./components/OpportunityDetail.jsx";
import ScanAuditPanel from "./components/ScanAuditPanel.jsx";
import { FALLBACK_USD_INR_RATE, formatMoney, formatPrice } from "./format";

export default function App() {
  const [overview, setOverview] = useState(null);
  const [health, setHealth] = useState(null);
  const [binanceCredentials, setBinanceCredentials] = useState(null);
  const [opportunities, setOpportunities] = useState([]);
  const [selectedSymbol, setSelectedSymbol] = useState("");
  const [interval, setIntervalValue] = useState("3m");
  const [currency, setCurrency] = useState("USDT");
  const [fxRate, setFxRate] = useState(FALLBACK_USD_INR_RATE);
  const [live, setLive] = useState(false);
  const [backtestResults, setBacktestResults] = useState(null);
  const [backtestLoading, setBacktestLoading] = useState(false);
  const [backtestError, setBacktestError] = useState(null);
  const [selectedBacktestSymbol, setSelectedBacktestSymbol] = useState("");
  const socketRef = useRef(null);
  const [backendConnected, setBackendConnected] = useState(null);

  const loadAll = useCallback(async () => {
    const [ovRes, hRes, credentialsRes, opportunitiesRes, fxRes] = await Promise.allSettled([
      api.getOverview(),
      api.getHealth(),
      api.getBinanceCredentialStatus(),
      api.getLatestOpportunities(),
      api.getFx(),
    ]);
    if (ovRes.status === "fulfilled") setOverview(ovRes.value);
    if (hRes.status === "fulfilled") {
      setHealth(hRes.value);
      setBackendConnected(true);
    } else {
      setBackendConnected(false);
    }
    if (credentialsRes.status === "fulfilled") setBinanceCredentials(credentialsRes.value);
    if (opportunitiesRes.status === "fulfilled") {
      setOpportunities(opportunitiesRes.value.opportunities ?? []);
    }
    if (fxRes.status === "fulfilled" && fxRes.value?.rate) setFxRate(fxRes.value.rate);
  }, []);

  useEffect(() => {
    loadAll();
    const timer = window.setInterval(loadAll, 20000);
    return () => window.clearInterval(timer);
  }, [loadAll]);

  useEffect(() => {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    let closed = false;
    let retryDelay = 1000;
    let retryTimer = null;
    const connect = () => {
      if (closed) return;
      const socket = new WebSocket(`${proto}//${window.location.host}/ws/signals`);
      socketRef.current = socket;
      socket.onopen = () => {
        setLive(true);
        retryDelay = 1000;
      };
      socket.onclose = () => {
        setLive(false);
        if (!closed) {
          retryTimer = window.setTimeout(connect, retryDelay);
          retryDelay = Math.min(retryDelay * 2, 30000);
        }
      };
      socket.onerror = () => socket.close();
      socket.onmessage = (event) => {
        try {
          const signal = JSON.parse(event.data);
          setOpportunities((prev) => {
            const rest = prev.filter((i) => i.symbol !== signal.symbol);
            return [signal, ...rest].slice(0, 5);
          });
          window.setTimeout(loadAll, 1200);
        } catch {}
      };
    };
    connect();
    return () => {
      closed = true;
      if (retryTimer) window.clearTimeout(retryTimer);
      socketRef.current?.close();
    };
  }, [loadAll]);

  const activeSymbol = useMemo(() => {
    if (selectedSymbol && opportunities.some((o) => o.symbol === selectedSymbol)) {
      return selectedSymbol;
    }
    return opportunities[0]?.symbol || "";
  }, [selectedSymbol, opportunities]);

  const selected = opportunities.find((o) => o.symbol === activeSymbol) ?? null;

  const runBacktest = async (symbol, days = 7) => {
    setBacktestLoading(true);
    setBacktestError(null);
    try {
      const result = await api.runBacktest(symbol, days);
      setBacktestResults(result);
      setSelectedBacktestSymbol(symbol);
    } catch (err) {
      setBacktestError(err.message || "Backtest failed");
      setBacktestResults(null);
    } finally {
      setBacktestLoading(false);
    }
  };

  return (
    <div className="app">
      {backendConnected === false && (
        <div className="banner banner-danger" role="alert">
          Backend unavailable. Start the API on port 8000, then refresh this dashboard.
        </div>
      )}
      <Header
        overview={overview}
        health={health}
        binanceCredentials={binanceCredentials}
        live={live}
        currency={currency}
        onCurrencyChange={setCurrency}
        fxRate={fxRate}
      />

      <main className="layout">
        <section className="signals-column">
          <div className="section-head">
            <div>
              <h2>Top opportunities</h2>
              <p>
                Best {overview?.output_top_n ?? 5} right now · scalps &amp; intraday · ranked by confidence
                {overview?.timestamp ? ` · updated ${new Date(overview.timestamp).toLocaleTimeString()}` : ""}
              </p>
            </div>
            <button className="ghost-button" onClick={loadAll}>Refresh</button>
          </div>

          {opportunities.length > 0 ? (
            <div className="signal-list">
              {opportunities.map((item) => (
                <OpportunityCard
                  key={item.symbol}
                  item={item}
                  selected={item.symbol === activeSymbol}
                  onSelect={setSelectedSymbol}
                  currency={currency}
                  rate={fxRate}
                />
              ))}
            </div>
          ) : (
            <div className="empty state">
              <div className="empty-icon">📡</div>
              <h3>Scanning the market…</h3>
              <p>No ranked ideas yet. The agent is downloading candles and order books.</p>
              <p className="muted">
                Market: {overview?.status || "Starting"} · Symbols scanned: {overview?.total_symbols ?? 0}
              </p>
            </div>
          )}
        </section>

        <section className="workspace">
          <PriceChart symbol={activeSymbol} interval={interval} onIntervalChange={setIntervalValue} currency={currency} rate={fxRate} />

          {selected ? (
            <OpportunityDetail opportunity={selected} currency={currency} rate={fxRate} />
          ) : (
            <div className="empty">
              <div className="empty-icon">📊</div>
              <h3>Select an opportunity</h3>
              <p>Click on any signal above to see entry, stop, targets and pattern details.</p>
            </div>
          )}

          <div className="backtest-section">
            <div className="panel-head">
              <div>
                <h2>Backtest Results</h2>
                <p>Run historical Binance USDT-M futures backtests on past data.</p>
              </div>
              <div className="backtest-controls">
                <select
                  value={selectedBacktestSymbol || activeSymbol || ""}
                  onChange={(e) => setSelectedBacktestSymbol(e.target.value)}
                  disabled={backtestLoading}
                >
                  <option value="">Select symbol...</option>
                  {opportunities.map((item) => (
                    <option key={item.symbol} value={item.symbol}>
                      {item.token || item.symbol}
                    </option>
                  ))}
                </select>
                <button
                  className="primary-button"
                  onClick={() => runBacktest(selectedBacktestSymbol || activeSymbol, 7)}
                  disabled={backtestLoading || (!selectedBacktestSymbol && !activeSymbol)}
                >
                  {backtestLoading ? "Running backtest..." : "Run Backtest"}
                </button>
              </div>
            </div>

            {backtestError && (
              <div className="alert">{backtestError}</div>
            )}

            {backtestResults && (
              <div className="backtest-result">
                <div className="backtest-header">
                  <div>
                    <h3>{backtestResults.symbol} · {backtestResults.market_type}</h3>
                    <span className="muted">
                      {backtestResults.period_start} → {backtestResults.period_end}
                    </span>
                  </div>
                </div>

                <div className="metric-grid">
                  <div className="metric">
                    <span>Win Rate</span>
                    <strong className={backtestResults.win_rate_pct >= 50 ? "up" : "down"}>
                      {backtestResults.win_rate_pct}%
                    </strong>
                  </div>
                  <div className="metric">
                    <span>Total PnL</span>
                    <strong className={backtestResults.total_pnl_pct >= 0 ? "up" : "down"}>
                      {backtestResults.total_pnl_pct}%
                    </strong>
                  </div>
                  <div className="metric">
                    <span>Profit Factor</span>
                    <strong>{backtestResults.profit_factor}</strong>
                  </div>
                  <div className="metric">
                    <span>Max Drawdown</span>
                    <strong className="down">{backtestResults.max_drawdown_pct}%</strong>
                  </div>
                  <div className="metric">
                    <span>Fill Rate</span>
                    <strong>{backtestResults.fill_rate_pct}%</strong>
                  </div>
                  <div className="metric">
                    <span>Avg Hold</span>
                    <strong>{backtestResults.average_hold_minutes}m</strong>
                  </div>
                </div>

                {backtestResults.trades && backtestResults.trades.length > 0 && (
                  <div className="backtest-trades">
                    <h4>Trades ({backtestResults.filled_trades})</h4>
                    <table>
                      <thead>
                        <tr>
                          <th>Direction</th>
                          <th>Entry</th>
                          <th>Exit</th>
                          <th>PnL %</th>
                          <th>Outcome</th>
                          <th>Hold Time</th>
                        </tr>
                      </thead>
                      <tbody>
                        {backtestResults.trades.map((t) => (
                          <tr key={`${t.entry_time}-${t.exit_time}`}>
                            <td>{t.direction}</td>
                            <td>{t.entry_price}</td>
                            <td>{t.exit_price}</td>
                            <td className={t.pnl_pct >= 0 ? "up" : "down"}>
                              {t.pnl_pct}%
                            </td>
                            <td>{t.exit_reason}</td>
                            <td>{t.duration_minutes}m</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            )}

            <ScanAuditPanel boardSymbols={opportunities.map((o) => o.symbol)} />
          </div>
        </section>
      </main>

      <footer className="footer">
        <span>Manual execution only — this agent never places orders.</span>
        <span>Scalping is high risk. Risk 0.5–1.0% per trade.</span>
        <span>{overview?.circuit_breaker_paused ? "⚠️ Circuit breaker paused" : "Circuit breakers clear"}</span>
      </footer>
    </div>
  );
}