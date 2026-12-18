import React from "react";
import { FALLBACK_USD_INR_RATE, formatMoney, formatPrice } from "../format";

const rrValue = (value) => {
  if (typeof value === "string") return Number(value.split(":").pop());
  return Number(value ?? 0);
};

function Item({ label, value, tone }) {
  return (
    <div className="detail-item">
      <span>{label}</span>
      <strong className={tone}>{value}</strong>
    </div>
  );
}

export default function OpportunityDetail({
  opportunity,
  currency = "INR",
  rate = FALLBACK_USD_INR_RATE,
}) {
  if (!opportunity) return null;
  const long = opportunity.direction === "LONG";
  const ready = opportunity.tier === "READY";
  const entryZone = opportunity.entry_zone || {};
  const zoneMin = entryZone.min ?? opportunity.entry;
  const zoneMax = entryZone.max ?? opportunity.entry;
  const validUntil = opportunity.valid_until ? new Date(opportunity.valid_until) : null;
  const minutesLeft = validUntil
    ? Math.max(0, Math.round((validUntil.getTime() - Date.now()) / 60000))
    : null;

  let statusText = "—";
  if (opportunity.status === "T1_HIT") {
    statusText = "T1 hit · stop at entry · runner";
  } else if (opportunity.locked) {
    const untilText = validUntil
      ? ` (until ${validUntil.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })})`
      : "";
    statusText = `Locked · ${minutesLeft ?? 0}m left${untilText}`;
  }

  return (
    <section className="panel detail-panel">
      <div className="panel-head">
        <div>
          <h2>
            {opportunity.token || opportunity.symbol?.replace("USDT", "")}{" "}
            <span className={`tag ${long ? "tag-long" : "tag-short"}`}>
              {long ? "BUY / LONG ↑" : "SELL / SHORT ↓"}
            </span>
            <span className="tag tag-muted">{opportunity.horizon || "SCALP"}</span>
          </h2>
          <p>
            {opportunity.horizon_note || "Ranked idea"} · {currency} display (orders in USDT)
          </p>
        </div>
        <span className={`tag ${ready ? "tag-long" : "tag-muted"}`}>
          {opportunity.grade_label || (ready ? "READY ALERT" : "WATCH")}
        </span>
      </div>

      <div className="detail-grid">
        <Item label="Entry zone" value={`${formatPrice(zoneMin, currency, rate)} – ${formatPrice(zoneMax, currency, rate)}`} />
        <Item label="Stop loss" value={formatPrice(opportunity.stop_loss, currency, rate)} tone="down" />
        <Item label="Target 1" value={formatPrice(opportunity.target_1, currency, rate)} tone="up" />
        <Item label="Target 2" value={formatPrice(opportunity.target_2, currency, rate)} tone="up" />
        <Item label="Reward : risk" value={`T1 1:${Number(opportunity.target_1_rr ?? rrValue(opportunity.risk_reward)).toFixed(0)} · T2 1:${Number(opportunity.target_2_rr ?? 3).toFixed(0)}`} />
        <Item label="Confidence" value={`${opportunity.confidence ?? 0}/100${opportunity.confidence_label ? ` · ${opportunity.confidence_label}` : ""}`} />
        <Item label="Strategy" value={opportunity.strategy || "—"} />
        <Item label="Rank" value={opportunity.rank ? `#${opportunity.rank}` : "—"} />
        <Item label="Chart" value={opportunity.chart_interval || "3m"} />
        <Item label="Valid" value={statusText} />
        <Item label="Risk / trade" value={formatMoney(opportunity.risk_usdt, currency, rate)} />
        <Item label="24h volume" value={formatMoney(opportunity.quote_volume_24h, currency, rate)} />
      </div>

      <p className={`detail-reason ${ready ? "up" : "watch-strong"}`}>
        {opportunity.action_advice || opportunity.direction_note || ""}
      </p>
      {opportunity.pattern_note && <p className="detail-reason muted">{opportunity.pattern_note}</p>}
      {opportunity.late_entry && (
        <p className="detail-reason down">
          Late entry: price already moved {opportunity.late_move_pct}% in 15m. Wait for a pullback/retest instead of chasing.
        </p>
      )}
      <p className="detail-reason">{opportunity.summary || opportunity.action}</p>
      {opportunity.gate && !ready && (
        <p className="detail-reason muted">Why not an alert yet: {opportunity.gate}</p>
      )}
    </section>
  );
}
