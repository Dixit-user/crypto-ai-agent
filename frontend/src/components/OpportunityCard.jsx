import React from "react";
import { FALLBACK_USD_INR_RATE, formatMoney, formatPrice } from "../format";

const pct = (value, digits = 2) => {
  const n = Number(value ?? 0);
  return `${n >= 0 ? "+" : ""}${n.toFixed(digits)}%`;
};

const rrValue = (value) => {
  if (typeof value === "string") return Number(value.split(":").pop());
  return Number(value ?? 0);
};

export default function OpportunityCard({
  item,
  selected,
  onSelect,
  currency = "INR",
  rate = FALLBACK_USD_INR_RATE,
}) {
  const long = item.direction === "LONG";
  const ready = item.tier === "READY";
  const confidence = Number(item.confidence ?? item.tqs_score ?? 0);
  const entry = Number(item.entry ?? item.entry_zone?.min ?? item.last_price ?? 0);
  const stop = Number(item.stop_loss ?? 0);
  const t1 = Number(item.target_1 ?? 0);
  const t2 = Number(item.target_2 ?? 0);
  const move = (target) => (entry ? ((target - entry) / entry) * 100 * (long ? 1 : -1) : 0);

  return (
    <article
      className={`opportunity-card ${long ? "long" : "short"} ${selected ? "selected" : ""}`}
      onClick={() => onSelect(item.symbol)}
    >
      <div className="opportunity-head">
        <div>
          <div className="symbol-row">
            <h3>{item.token || item.symbol?.replace("USDT", "")}</h3>
            <span className={`tag ${long ? "tag-long" : "tag-short"}`}>
              {long ? "BUY / LONG ↑" : "SELL / SHORT ↓"}
            </span>
            <span className={`tag ${item.tier === "READY" ? "tag-long" : "tag-muted"}`}>
              {item.tier === "READY" ? "READY ALERT" : item.grade_label || "WATCH"}
            </span>
          </div>
          <p className="signal-reason">
            {item.action_advice || item.summary || item.reasoning || `${long ? "Buy" : "Sell"} ${item.symbol} near ${entry}`}
          </p>
          {item.action_advice && <p className={`action-advice ${ready ? "good" : "wait"}`}>{item.action_advice}</p>}
        </div>
        <div className="confidence">
          <span>CONFIDENCE</span>
          <strong>{confidence}</strong>
          <div className="confidence-bar">
            <i style={{ width: `${Math.min(100, Math.max(0, confidence))}%` }} />
          </div>
          <small>
            {item.confidence_label ? `${item.confidence_label} · ` : ""}
            {item.holding_time || "3 – 15 minutes"}
          </small>
        </div>
      </div>

      <div className="levels">
        <div>
          <span>Entry zone</span>
          <strong className="tone-neutral">{formatPrice(entry, currency, rate)}</strong>
          {currency === "INR" && <small className="alt-price">{Number(entry).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 6 })} USDT</small>}
        </div>
        <div>
          <span>Stop loss</span>
          <strong className="tone-down">{formatPrice(stop, currency, rate)}</strong>
          {currency === "INR" && <small className="alt-price">{Number(stop).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 6 })} USDT</small>}
        </div>
        <div>
          <span>Target 1</span>
          <strong className="tone-up">{formatPrice(t1, currency, rate)}</strong>
          {currency === "INR" && <small className="alt-price">{Number(t1).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 6 })} USDT</small>}
        </div>
        <div>
          <span>Target 2</span>
          <strong className="tone-up">{formatPrice(t2, currency, rate)}</strong>
          {currency === "INR" && <small className="alt-price">{Number(t2).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 6 })} USDT</small>}
        </div>
      </div>

      <div className="opportunity-meta">
        <span className="meta-chip">Reward: T1 1:{Number(item.target_1_rr ?? rrValue(item.risk_reward)).toFixed(0)} · T2 1:{Number(item.target_2_rr ?? 3).toFixed(0)}</span>
        <span className="meta-chip">Risk {formatMoney(item.risk_usdt, currency, rate)}</span>
        {item.rank_note && <span className="meta-chip muted">{item.rank_note}</span>}
        {item.late_entry && <span className="meta-chip chip-warn">Late move — wait for pullback</span>}
        {item.pattern_confirms && <span className="meta-chip">Pattern: {item.pattern_label} ({item.entry_timeframe}) confirmed</span>}
        {!item.pattern_confirms && item.pattern_pending && <span className="meta-chip chip-warn">Pattern forming: {item.pattern_label} — wait for candle close</span>}
      </div>
    </article>
  );
}
