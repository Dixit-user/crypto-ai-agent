const BASE = import.meta.env.VITE_API_BASE || "";

async function request(path, options = {}) {
  let response;
  try {
    response = await fetch(`${BASE}${path}`, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
  } catch (error) {
    throw new Error(`Backend unavailable (port 8000): ${error.message}`);
  }
  if (!response.ok) {
    const detail = await response.text();
    throw new Error(`${response.status}: ${detail.slice(0, 160)}`);
  }
  return response.json();
}

export const getHealth = () => request("/health");
export const getBinanceCredentialStatus = () => request("/api/integrations/binance/status");
export const getOverview = () => request("/api/market/overview");
export const getFx = () => request("/api/market/fx");
export const getLatestScanAudit = () => request("/api/audit/latest");
export const getLatestOpportunities = () => request("/api/audit/opportunities");
export const getActiveSignals = () => request("/api/signals/active");
export const getHistory = (hours = 24) => request(`/api/signals/history?hours=${hours}`);
export const getPerformance = (days = 7) => request(`/api/signals/performance?days=${days}`);
export const getCandles = (symbol, interval = "1m", limit = 240) =>
  request(`/api/market/${encodeURIComponent(symbol)}/candles?interval=${interval}&limit=${limit}`);
export const getJournal = () => request("/api/journal");
export const createJournal = (payload) =>
  request("/api/journal", { method: "POST", body: JSON.stringify(payload) });
export const updateJournal = (id, payload) =>
  request(`/api/journal/${id}`, { method: "PATCH", body: JSON.stringify(payload) });

// Backtest API
export const runBacktest = (symbol, days = 7) =>
  request("/api/signals/backtest", {
    method: "POST",
    body: JSON.stringify({ symbol, days }),
  });

export const getBacktest = (symbol, days = 7) =>
  request(`/api/signals/backtest/${symbol}?days=${days}`);
