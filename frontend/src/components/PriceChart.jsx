import React, { useEffect, useRef, useState } from "react";
import { createChart } from "lightweight-charts";
import { getCandles } from "../api";
import { FALLBACK_USD_INR_RATE, formatPrice } from "../format";

const LOCAL_TZ = Intl.DateTimeFormat().resolvedOptions().timeZone;
const TIME_FMT = new Intl.DateTimeFormat(undefined, {
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
  timeZone: LOCAL_TZ,
});
const DATE_FMT = new Intl.DateTimeFormat(undefined, {
  day: "2-digit",
  month: "short",
  timeZone: LOCAL_TZ,
});
const DATE_TIME_FMT = new Intl.DateTimeFormat(undefined, {
  day: "2-digit",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
  timeZone: LOCAL_TZ,
});

const axisTime = (time, tickMarkType) => {
  const date = new Date(time * 1000);
  // Year=0, Month=1, DayOfMonth=2, Time=3, TimeWithSeconds=4
  return tickMarkType <= 2 ? DATE_FMT.format(date) : TIME_FMT.format(date);
};

export default function PriceChart({
  symbol,
  interval,
  onIntervalChange,
  currency = "INR",
  rate = FALLBACK_USD_INR_RATE,
}) {
  const containerRef = useRef(null);
  const chartRef = useRef(null);
  const candleRef = useRef(null);
  const volumeRef = useRef(null);
  const fittedKeyRef = useRef("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [updatedAt, setUpdatedAt] = useState(null);

  useEffect(() => {
    if (!containerRef.current) return undefined;
    const chart = createChart(containerRef.current, {
      layout: {
        background: { color: "transparent" },
        textColor: "#94a3b8",
        fontSize: 11,
      },
      localization: {
        timeZone: LOCAL_TZ,
        timeFormatter: (time) => DATE_TIME_FMT.format(new Date(time * 1000)),
      },
      grid: {
        vertLines: { color: "rgba(148,163,184,0.08)" },
        horzLines: { color: "rgba(148,163,184,0.08)" },
      },
      rightPriceScale: { borderColor: "rgba(148,163,184,0.15)" },
      timeScale: {
        borderColor: "rgba(148,163,184,0.15)",
        timeVisible: true,
        secondsVisible: false,
        tickMarkFormatter: axisTime,
      },
      crosshair: { mode: 0 },
      autoSize: true,
    });
    chartRef.current = chart;
    candleRef.current = chart.addCandlestickSeries({
      upColor: "#22c55e",
      downColor: "#ef4444",
      borderUpColor: "#22c55e",
      borderDownColor: "#ef4444",
      wickUpColor: "#22c55e",
      wickDownColor: "#ef4444",
    });
    volumeRef.current = chart.addHistogramSeries({
      priceFormat: { type: "volume" },
      priceScaleId: "",
    });
    volumeRef.current.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    return () => {
      chart.remove();
      chartRef.current = null;
      candleRef.current = null;
      volumeRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (!candleRef.current) return;
    candleRef.current.applyOptions({
      priceFormat: {
        type: "custom",
        formatter: (value) => formatPrice(value, currency, rate),
        minMove: 0.00000001,
      },
    });
  }, [currency, rate]);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      if (!symbol || !candleRef.current) return;
      if (fittedKeyRef.current !== `${symbol}:${interval}`) setLoading(true);
      setError("");
      try {
        const candles = await getCandles(symbol, interval, 240);
        if (cancelled || !candleRef.current) return;
        candleRef.current.setData(
          candles.map((c) => ({
            time: Math.floor(c.time / 1000),
            open: c.open,
            high: c.high,
            low: c.low,
            close: c.close,
          }))
        );
        volumeRef.current?.setData(
          candles.map((c) => ({
            time: Math.floor(c.time / 1000),
            value: c.volume,
            color: c.close >= c.open ? "rgba(34,197,94,0.35)" : "rgba(239,68,68,0.35)",
          }))
        );
        const key = `${symbol}:${interval}`;
        // Fit once per symbol/timeframe; later refresh must not reset the zoom.
        if (fittedKeyRef.current !== key) {
          fittedKeyRef.current = key;
          chartRef.current?.timeScale().fitContent();
        }
        setUpdatedAt(new Date());
      } catch (err) {
        if (!cancelled) setError(err.message || "Could not load candles");
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    load();
    const timer = setInterval(load, 15_000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [symbol, interval]);

  return (
    <section className="panel chart-panel">
      <div className="panel-head">
        <div>
          <h2>{symbol || "Select a signal"}</h2>
          <p>
            Live {interval} candles with volume from Binance USDT-M futures · prices in {currency}
            {currency === "INR" ? " (orders stay in USDT)" : ""} · times in your local
            timezone ({LOCAL_TZ}) · refreshes every 15s
            {updatedAt ? ` · updated ${updatedAt.toLocaleTimeString()}` : ""}
          </p>
        </div>
        <div className="segmented">
          {["1m", "3m", "5m", "15m", "1h", "4h"].map((value) => (
            <button
              key={value}
              className={interval === value ? "active" : ""}
              onClick={() => onIntervalChange(value)}
            >
              {value}
            </button>
          ))}
        </div>
      </div>
      {error && <div className="alert">{error}</div>}
      {loading && <div className="chart-loading">Loading…</div>}
      <div className="chart" ref={containerRef} />
    </section>
  );
}
