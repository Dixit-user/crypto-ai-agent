import React from "react";
import { formatRate } from "../format";

export default function Header({
  overview,
  health,
  binanceCredentials,
  live,
  currency = "INR",
  onCurrencyChange,
  fxRate,
}) {
  const paused = overview?.circuit_breaker_paused;
  return (
    <header className="header">
      <div className="brand">
        <div className="brand-mark">⚡</div>
        <div>
          <h1>Crypto Scalping AI</h1>
          <p>Binance USDT-M · manual execution · v2.0</p>
        </div>
      </div>
      <div className="header-stats">
        <div className={`pill ${live ? "pill-live" : "pill-off"}`}>
          <span className="dot" /> {live ? "LIVE" : "OFFLINE"}
        </div>
        <div className={`pill ${paused ? "pill-danger" : "pill-ok"}`}>
          {paused ? "TRADING PAUSED" : "CIRCUIT BREAKERS CLEAR"}
        </div>
        <div
          className={`pill ${binanceCredentials?.api_key_configured ? "pill-ok" : "pill-off"}`}
          title="Configuration presence only; Binance has not been contacted to validate this key."
        >
          {binanceCredentials?.api_key_configured
            ? "API KEY SET · NOT VALIDATED"
            : "API KEY MISSING"}
        </div>
        {currency === "INR" && (
          <div className="stat">
            <span>USD / INR</span>
            <strong>{formatRate(fxRate, "INR")}</strong>
          </div>
        )}
        <div className="stat">
          <span>Universe</span>
          <strong>{overview?.total_symbols ?? 0}</strong>
        </div>
        <div className="stat">
          <span>Status</span>
          <strong>{overview?.status ?? "STARTING"}</strong>
        </div>
      </div>
    </header>
  );
}
