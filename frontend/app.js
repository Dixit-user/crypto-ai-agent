(function () {
  "use strict";

  const REFRESH_MS = 20000;
  const CHART_REFRESH_MS = 15000;
  const AUDIT_INITIAL_ROWS = 60;
  const FX_FALLBACK = 88.0;
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  function resolveApiBase() {
    try {
      const params = new URLSearchParams(window.location.search);
      const fromQuery = params.get("api");
      if (fromQuery) return fromQuery.replace(/\/+$/, "");
      const saved = window.localStorage.getItem("csai.api_base");
      if (saved) return String(saved).replace(/\/+$/, "");
    } catch (err) {
      /* storage may be blocked */
    }
    if (window.location.protocol.startsWith("http") && window.location.port === "8000") {
      return "";
    }
    return "http://127.0.0.1:8000";
  }

  const API_BASE = resolveApiBase();

  const state = {
    overview: null,
    health: null,
    credentials: null,
    fxRate: FX_FALLBACK,
    fxSource: "",
    fxUpdatedAt: null,
    opportunities: [],
    boardSource: "",
    boardUpdatedAt: null,
    selectedSymbol: "",
    interval: "3m",
    currency: "INR",
    latestAudit: null,
    auditError: null,
    auditLoading: true,
    auditStale: false,
    auditFilter: "all",
    auditSearch: "",
    auditLimit: AUDIT_INITIAL_ROWS,
    marketStale: false,
    connection: { backend: null, ws: false, lastRefresh: null, refreshing: false },
    nextRefreshAt: Date.now() + REFRESH_MS,
    nextChartAt: Date.now() + CHART_REFRESH_MS,
    candles: { symbol: "", interval: "", loading: false, error: "", updatedAt: null, data: [] },
    chartRequest: 0,
    backtest: { loading: false, result: null, error: "" },
    chart: null,
  };

  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    }[ch]));
  }

  function num(value, fallback) {
    const n = Number(value);
    return Number.isFinite(n) ? n : fallback === undefined ? 0 : fallback;
  }

  function clampNum(value, lo, hi) {
    return Math.min(hi, Math.max(lo, value));
  }

  function toDate(value) {
    if (!value) return null;
    if (value instanceof Date) return isNaN(value.getTime()) ? null : value;
    let text = String(value);
    if (/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?$/.test(text)) {
      text = text.replace(" ", "T") + "Z";
    }
    const d = new Date(text);
    return isNaN(d.getTime()) ? null : d;
  }

  function apiUrl(path) {
    return API_BASE + path;
  }

  async function api(path, options, timeoutMs) {
    const opts = options || {};
    const ctrl = new AbortController();
    const timer = window.setTimeout(() => ctrl.abort(), timeoutMs || 20000);
    try {
      const response = await fetch(apiUrl(path), {
        headers: { "Content-Type": "application/json" },
        ...opts,
        signal: ctrl.signal,
      });
      if (!response.ok) {
        let detail = "";
        try {
          const data = await response.json();
          detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail != null ? data.detail : data);
        } catch (err) {
          detail = await response.text().catch(() => "");
        }
        throw new Error(response.status + ": " + String(detail).slice(0, 200));
      }
      return await response.json();
    } catch (err) {
      if (err && err.name === "AbortError") throw new Error("Request timed out");
      if (err instanceof TypeError) {
        throw new Error("Backend unavailable (" + (API_BASE || window.location.origin) + ")");
      }
      throw err;
    } finally {
      window.clearTimeout(timer);
    }
  }

  /* ---------------- Formatting ---------------- */

  function normalizeCurrency(value) {
    return String(value || "INR").toUpperCase() === "USDT" ? "USDT" : "INR";
  }

  function priceDigits(abs, inr) {
    if (!Number.isFinite(abs) || abs === 0) return 2;
    if (inr) {
      if (abs >= 100) return 2;
      if (abs >= 1) return 4;
      if (abs >= 0.01) return 5;
      if (abs >= 0.0001) return 6;
      return 8;
    }
    if (abs >= 1000) return 2;
    if (abs >= 1) return 4;
    if (abs >= 0.01) return 5;
    if (abs >= 0.0001) return 6;
    return 8;
  }

  function fmtVal(value) {
    const raw = Number(value);
    if (!Number.isFinite(raw)) return "—";
    const inr = state.currency === "INR";
    const amount = inr ? raw * state.fxRate : raw;
    const digits = priceDigits(Math.abs(amount), inr);
    const locale = inr ? "en-IN" : "en-US";
    const text = amount.toLocaleString(locale, {
      minimumFractionDigits: Math.min(digits, 2),
      maximumFractionDigits: digits,
    });
    return inr ? "₹" + text : text;
  }

  function fmtPrice(value) {
    const raw = Number(value);
    if (!Number.isFinite(raw)) return "—";
    const base = fmtVal(raw);
    return state.currency === "USDT" ? base + " USDT" : base;
  }

  function fmtRawNum(value) {
    const n = Number(value);
    if (!Number.isFinite(n)) return "—";
    const abs = Math.abs(n);
    let digits = 2;
    if (abs > 0 && abs < 0.0001) digits = 10;
    else if (abs < 0.01) digits = 8;
    else if (abs < 1) digits = 6;
    else if (abs < 100) digits = 4;
    return n.toLocaleString("en-US", { maximumFractionDigits: digits });
  }

  function fmtCompactNumber(value) {
    const n = Number(value);
    if (!Number.isFinite(n)) return "0";
    const abs = Math.abs(n);
    if (abs >= 1e9) return (n / 1e9).toFixed(2) + "B";
    if (abs >= 1e6) return (n / 1e6).toFixed(2) + "M";
    if (abs >= 1e3) return (n / 1e3).toFixed(1) + "K";
    if (abs >= 1) return n.toFixed(2).replace(/\.?0+$/, "");
    if (abs === 0) return "0";
    return Number(n.toPrecision(3)).toString();
  }

  function fmtCompactUSD(value) {
    const n = Number(value);
    if (!Number.isFinite(n)) return "—";
    return "$" + fmtCompactNumber(n).replace(/^-/, "");
  }

  function fmtMoney(usdt) {
    const raw = Number(usdt);
    if (!Number.isFinite(raw)) return "—";
    if (state.currency === "INR") {
      return "₹" + Math.round(raw * state.fxRate).toLocaleString("en-IN");
    }
    if (Math.abs(raw) >= 1000) return fmtCompactNumber(raw) + " USDT";
    return raw.toLocaleString("en-US", { maximumFractionDigits: 2 }) + " USDT";
  }

  function fmtSignPct(value, digits) {
    const n = Number(value);
    if (!Number.isFinite(n)) return "—";
    const d = digits === undefined ? 2 : digits;
    return (n >= 0 ? "+" : "") + n.toFixed(d) + "%";
  }

  function fmtPctPlain(value, digits) {
    const n = Number(value);
    if (!Number.isFinite(n)) return "—";
    return n.toFixed(digits === undefined ? 2 : digits) + "%";
  }

  function fmtFixed(value, digits) {
    const n = Number(value);
    return Number.isFinite(n) ? n.toFixed(digits === undefined ? 2 : digits) : "—";
  }

  function fmtClock(value) {
    const d = toDate(value);
    if (!d) return "—";
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
  }

  function fmtDateTime(value) {
    const d = toDate(value);
    if (!d) return "—";
    return d.toLocaleString([], {
      day: "2-digit",
      month: "short",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
  }

  function fmtAgo(value) {
    const d = toDate(value);
    if (!d) return "—";
    const sec = Math.max(0, Math.round((Date.now() - d.getTime()) / 1000));
    if (sec < 60) return sec + "s ago";
    const min = Math.floor(sec / 60);
    if (min < 60) return min + "m ago";
    const hrs = Math.floor(min / 60);
    if (hrs < 24) return hrs + "h " + (min % 60) + "m ago";
    const days = Math.floor(hrs / 24);
    return days + "d " + (hrs % 24) + "h ago";
  }

  function fmtRemaining(ms) {
    if (!Number.isFinite(ms) || ms <= 0) return "0m";
    const totalSec = Math.floor(ms / 1000);
    const min = Math.floor(totalSec / 60);
    const sec = totalSec % 60;
    if (min >= 60) {
      const hrs = Math.floor(min / 60);
      return hrs + "h " + (min % 60) + "m";
    }
    return min + "m " + String(sec).padStart(2, "0") + "s";
  }

  function confidenceBand(score) {
    if (score >= 85) return "High";
    if (score >= 70) return "Good";
    if (score >= 55) return "Moderate";
    return "Speculative";
  }

  function numericRR(value) {
    if (typeof value === "string") {
      const part = value.split(":").pop();
      const n = Number(part);
      return Number.isFinite(n) ? n : 0;
    }
    const n = Number(value);
    return Number.isFinite(n) ? n : 0;
  }

  /* ---------------- Idea normalization ---------------- */

  function normalizeIdea(raw) {
    const src = raw && typeof raw === "object" ? raw : {};
    const item = Object.assign({}, src);
    const symbol = String(src.symbol || "").trim().toUpperCase();
    item.symbol = symbol;
    item.token = String(src.token || symbol.replace(/USDT$/, "") || symbol);
    const rawDir = String(src.direction || "").trim().toUpperCase();
    item.direction = rawDir === "SHORT" || rawDir === "SELL" ? "SHORT" : "LONG";
    item.direction_plain = src.direction_plain || (item.direction === "LONG" ? "UP" : "DOWN");

    const ez = src.entry_zone && typeof src.entry_zone === "object" ? src.entry_zone : {};
    let zMin = num(ez.min != null ? ez.min : ez.max != null ? ez.max : src.entry != null ? src.entry : src.entry_zone_min, 0);
    let zMax = num(ez.max != null ? ez.max : ez.min != null ? ez.min : src.entry != null ? src.entry : src.entry_zone_max, 0);
    if (!(zMin > 0) && num(src.entry, 0) > 0) {
      zMin = num(src.entry);
      zMax = num(src.entry);
    }
    if (!(zMax > 0)) zMax = zMin;
    if (!(zMin > 0)) zMin = zMax;
    const entry = num(src.entry, 0) > 0 ? num(src.entry) : (zMin + zMax) / 2;
    item.entry = entry;
    item.entry_zone = { min: Math.min(zMin, zMax), max: Math.max(zMin, zMax) };

    item.stop_loss = num(src.stop_loss, 0);
    item.target_1 = num(src.target_1, 0);
    item.target_2 = num(src.target_2, 0);
    item.risk_reward = numericRR(src.risk_reward);
    item.risk_usdt = num(src.risk_usdt, 0);
    item.position_size_usdt = num(src.position_size_usdt, 0);
    item.quantity = num(src.quantity, 0);
    const risk = Math.abs(entry - item.stop_loss);
    item.target_1_rr = num(
      src.target_1_rr,
      risk > 0 && item.target_1 ? Math.abs(item.target_1 - entry) / risk : item.risk_reward || 0
    );
    item.target_2_rr = num(
      src.target_2_rr,
      risk > 0 && item.target_2 ? Math.abs(item.target_2 - entry) / risk : 3
    );

    const conf = src.confidence != null ? src.confidence
      : src.score != null ? src.score
      : src.tqs_score != null ? src.tqs_score
      : src.probability_pct != null ? src.probability_pct : 0;
    item.confidence = Math.round(num(conf, 0));
    item.score = Math.round(num(src.score != null ? src.score : item.confidence, item.confidence));
    item.confidence_label = src.confidence_label || "";
    item.tier = String(src.tier || (src.published ? "READY" : "WATCH")).toUpperCase();
    item.grade = src.grade || (item.tier === "READY" ? "READY" : "EARLY");
    item.grade_label = src.grade_label || (item.tier === "READY" ? "READY ALERT" : "WATCH");
    item.horizon = String(src.horizon || (src.horizon_note && /intraday/i.test(src.horizon_note) ? "INTRADAY" : "SCALP")).toUpperCase();
    item.holding_time = src.holding_time || (item.horizon === "INTRADAY" ? "1 – 4 hours" : "5 – 20 minutes");
    item.horizon_note = src.horizon_note || ((item.horizon === "INTRADAY" ? "Intraday" : "Scalp") + " · expected hold " + item.holding_time);
    item.strategy = src.strategy || src.strategy_type || "";
    item.reasons = Array.isArray(src.reasons) ? src.reasons.filter(Boolean).map(String) : [];
    item.rank = num(src.rank, 0) || 0;
    item.locked = typeof src.locked === "boolean" ? src.locked : Boolean(src.valid_until);
    item.status = String(src.status || "ACTIVE").toUpperCase();
    item.valid_until = src.valid_until || null;
    item.locked_at = src.locked_at || null;
    item.first_seen = src.first_seen || null;
    item.age_minutes = num(src.age_minutes, 0);
    item.pattern = src.pattern && typeof src.pattern === "object" ? src.pattern : null;
    item.pattern_label = src.pattern_label || (item.pattern && item.pattern.label) || "";
    item.pattern_note = src.pattern_note || "";
    item.pattern_confirms = Boolean(src.pattern_confirms || (item.pattern && item.pattern.confirmed));
    item.pattern_pending = src.pattern_pending || null;
    item.pattern_confirmation = src.pattern_confirmation || "";
    item.pattern_invalidation = src.pattern_invalidation != null ? src.pattern_invalidation : null;
    item.quote_volume_24h = num(src.quote_volume_24h, 0);
    item.spread_pct = num(src.spread_pct, 0);
    item.rvol = num(src.rvol, 0);
    item.atr_1m_pct = num(src.atr_1m_pct, 0);
    item.return_1m_pct = num(src.return_1m_pct, 0);
    item.return_5m_pct = num(src.return_5m_pct, 0);
    item.return_15m_pct = num(src.return_15m_pct, 0);
    item.funding_rate = src.funding_rate != null ? num(src.funding_rate, 0) : null;
    item.oi_change_pct = src.oi_change_pct != null ? num(src.oi_change_pct, 0) : null;
    item.last_price = num(src.last_price != null ? src.last_price : entry, entry);
    item.entry_timeframe = src.entry_timeframe || src.chart_interval || "3m";
    item.chart_interval = src.chart_interval || item.entry_timeframe;
    item.late_entry = Boolean(src.late_entry);
    item.late_move_pct = src.late_move_pct != null ? num(src.late_move_pct, 0) : null;
    item.late_distance_atr = src.late_distance_atr != null ? num(src.late_distance_atr, 0) : null;
    item.gate = src.gate || "";
    item.guidance = src.guidance || "";
    item.action_advice = src.action_advice || "";
    item.direction_note = src.direction_note || "";
    item.rank_note = src.rank_note || "";
    item.summary = src.summary || "";
    item.reasoning = src.reasoning || "";
    item.probability_note = src.probability_note || "";
    item.action = src.action || "";
    item.mos = src.mos != null ? num(src.mos, 0) : null;
    return item;
  }

  function signalToIdea(sig) {
    const source = sig || {};
    const zone = source.entry_zone || {};
    const zMin = num(zone.min, 0);
    const zMax = num(zone.max, 0);
    const entry = zMin && zMax ? (zMin + zMax) / 2 : num(source.entry, zMin || zMax);
    return normalizeIdea({
      ...source,
      entry: entry,
      entry_zone: { min: zMin || entry, max: zMax || entry },
      strategy: source.strategy_type || source.strategy || "",
      confidence: source.tqs_score != null ? source.tqs_score : source.confidence,
      action_advice: source.reasoning || source.action_advice || "",
      summary: source.reasoning || source.summary || "",
      horizon: source.horizon || "SCALP",
      tier: source.tier || "WATCH",
      status: source.status || "ACTIVE",
    });
  }

  function dedupeIdeas(ideas) {
    const seen = new Set();
    const out = [];
    for (const item of ideas) {
      if (!item || !item.symbol || seen.has(item.symbol)) continue;
      seen.add(item.symbol);
      out.push(item);
    }
    return out;
  }

  function sortAndLimit(rawIdeas, limit) {
    const normalized = dedupeIdeas(rawIdeas.map(normalizeIdea).filter((x) => x.symbol));
    normalized.sort((a, b) => {
      const ar = Number.isFinite(Number(a.rank)) && Number(a.rank) > 0 ? Number(a.rank) : 999;
      const br = Number.isFinite(Number(b.rank)) && Number(b.rank) > 0 ? Number(b.rank) : 999;
      if (ar !== br) return ar - br;
      return (b.confidence || 0) - (a.confidence || 0);
    });
    return normalized.slice(0, Math.max(1, limit || 5));
  }

  function getSelectedIdea() {
    return state.opportunities.find((o) => o.symbol === state.selectedSymbol) || state.opportunities[0] || null;
  }

  function favorableMovePct(level, idea) {
    const entry = Number(idea.entry);
    const lvl = Number(level);
    if (!entry || !Number.isFinite(lvl) || !lvl) return null;
    return (((lvl - entry) / entry) * 100) * (idea.direction === "LONG" ? 1 : -1);
  }

  function windowLabel(idea) {
    return String(idea.horizon || "").toUpperCase() === "INTRADAY" ? "intraday" : "15m scalp";
  }

  function statusTextForIdea(idea, longForm) {
    const status = String(idea.status || "").toUpperCase();
    if (status === "T1_HIT") return "T1 hit · stop at entry · runner";
    if (status === "T2_HIT") return "T2 hit · target reached";
    if (status.indexOf("STOP") !== -1) return "Stopped out";
    if (status.indexOf("EXPIRED") !== -1) return "Expired";
    const until = toDate(idea.valid_until);
    if (until) {
      const left = until.getTime() - Date.now();
      if (left > 0) {
        if (longForm) {
          return (idea.locked ? "Plan locked" : "Valid") + " for the " + windowLabel(idea) +
            " window · " + fmtRemaining(left) + " left (until " + fmtClock(until) + ")";
        }
        return (idea.locked ? "Locked" : "Valid") + " · " + Math.max(1, Math.round(left / 60000)) + "m left";
      }
      return longForm
        ? "Plan window ended (" + fmtClock(until) + ") — refreshing on next scan"
        : "Lock expired";
    }
    if (idea.locked) return longForm ? "Plan locked · awaiting window" : "Locked";
    return longForm ? "Active idea · not locked" : "Active idea";
  }

  function patternText(idea) {
    const p = idea.pattern;
    if (p) {
      const tf = p.timeframe || idea.entry_timeframe || "";
      const confirm = p.confirmation_note || (p.confirmed ? "confirmed" : "forming");
      const strength = p.strength != null ? " · strength " + Number(p.strength).toFixed(2) : "";
      return (p.label || idea.pattern_label || p.name || "Pattern") + (tf ? " (" + tf + ")" : "") + " · " + confirm + strength;
    }
    return idea.pattern_note || idea.pattern_label || "No confirmed pattern";
  }

  /* ---------------- Header, banners, footer, countdowns ---------------- */

  function renderHeader() {
    const el = $("#header-stats");
    if (!el) return;
    const o = state.overview || {};
    const paused = Boolean(o.circuit_breaker_paused);
    const marketStatus = String(
      state.connection.backend === false ? "OFFLINE" : o.status || (state.opportunities.length ? "STALE" : "STARTING")
    ).toUpperCase();
    const statusClass = marketStatus === "RUNNING" ? "pill-ok" : marketStatus === "STARTING" ? "pill-warn" : "pill-danger";
    const apiKeyOk = Boolean(state.credentials && state.credentials.api_key_configured);
    const btc = num(o.btc_change_1m_pct, 0);
    const lastScan = o.last_scan_at;
    el.innerHTML =
      '<div class="pill ' + (state.connection.ws ? "pill-live" : "pill-off") + '" title="WebSocket stream /ws/signals"><span class="dot"></span>' +
      (state.connection.ws ? "LIVE" : "WS OFFLINE") + "</div>" +
      '<div class="pill ' + statusClass + '" title="Market scan status">' + esc(marketStatus) + "</div>" +
      '<div class="pill ' + (paused ? "pill-danger" : "pill-ok") + '" title="' + esc(o.circuit_breaker_reason || "Circuit breaker state") + '">' +
      (paused ? "TRADING PAUSED" : "CIRCUIT BREAKERS CLEAR") + "</div>" +
      '<div class="pill ' + (apiKeyOk ? "pill-ok-dim" : "pill-danger") + '" title="' +
      (apiKeyOk ? "Binance API key present in configuration (presence only, not validated)." : "No Binance API key configured.") + '">' +
      (apiKeyOk ? "API KEY SET" : "API KEY MISSING") + "</div>" +
      '<div class="stat"><span>Universe</span><strong>' + esc(o.total_symbols != null ? o.total_symbols : "—") + "</strong></div>" +
      '<div class="stat"><span>On board</span><strong>' + state.opportunities.length + "</strong></div>" +
      '<div class="stat"><span>BTC 1m</span><strong class="' + (btc > 0 ? "up" : btc < 0 ? "down" : "") + '">' + esc(fmtSignPct(btc)) + "</strong></div>" +
      '<div class="stat"><span>Last scan</span><strong title="' + esc(lastScan || "") + '">' + (lastScan ? esc(fmtAgo(lastScan)) : "—") + "</strong></div>" +
      '<div class="stat"><span>USD / INR</span><strong>₹' + num(state.fxRate, FX_FALLBACK).toFixed(2) + "</strong></div>" +
      '<div class="header-actions"><div class="segmented" role="group" aria-label="Display currency">' +
      '<button type="button" data-currency="INR" class="' + (state.currency === "INR" ? "active" : "") + '">INR ₹</button>' +
      '<button type="button" data-currency="USDT" class="' + (state.currency === "USDT" ? "active" : "") + '">USDT</button>' +
      "</div></div>";
  }

  function renderBanners() {
    const el = $("#global-banners");
    if (!el) return;
    const banners = [];
    if (state.connection.backend === false) {
      banners.push({
        type: "danger",
        html:
          "<strong>Backend unavailable.</strong> Could not reach <code>" + esc(API_BASE || window.location.origin) +
          "</code>. Start the API (<code>python main.py --with-api</code>) or serve it with <code>uvicorn api.main:app --port 8000</code>, then retry. " +
          '<button type="button" class="link-button" data-action="retry">Retry now</button>',
      });
    }
    const o = state.overview;
    if (o && o.circuit_breaker_paused) {
      banners.push({
        type: "danger",
        html: "<strong>Circuit breaker paused trading.</strong> " + esc(o.circuit_breaker_reason || "Risk limits triggered."),
      });
    }
    if (state.marketStale && state.connection.backend !== false) {
      const audit = state.latestAudit;
      const last = (o && o.last_scan_at) || (audit && audit.last_scan_at);
      const msg = (audit && audit.message) || (o && o.circuit_breaker_reason) || "The agent is not scanning right now.";
      banners.push({
        type: "warning",
        html:
          "<strong>Scan data is stale" + (last ? " (last scan " + esc(fmtAgo(last)) + ")" : "") + ".</strong> " +
          esc(msg) + " Showing the last known board below. " +
          '<button type="button" class="link-button" data-action="retry">Retry</button>',
      });
    }
    if (!banners.length) {
      el.hidden = true;
      el.innerHTML = "";
      return;
    }
    el.hidden = false;
    el.innerHTML = banners.map((b) => '<div class="banner banner-' + b.type + '">' + b.html + "</div>").join("");
  }

  function renderFooter() {
    const el = $("#footer");
    if (!el) return;
    const o = state.overview || {};
    const paused = Boolean(o.circuit_breaker_paused);
    el.innerHTML =
      "<span>Manual execution only — this dashboard never places orders.</span>" +
      "<span>Scalping and intraday futures are high risk. Risk 0.5–1.0% of equity per trade.</span>" +
      "<span>" + (paused ? "⚠️ Circuit breaker paused" : "Circuit breakers clear") +
      " · API: " + esc(API_BASE || window.location.origin) +
      " · USD/INR ₹" + num(state.fxRate, FX_FALLBACK).toFixed(2) +
      (state.fxSource ? " (" + esc(state.fxSource) + ")" : "") + "</span>";
  }

  function updateCountdowns() {
    $$("[data-lock-symbol]").forEach((el) => {
      const symbol = el.getAttribute("data-lock-symbol");
      const idea = state.opportunities.find((o) => o.symbol === symbol);
      if (!idea) return;
      const text = statusTextForIdea(idea, el.getAttribute("data-lock-style") === "long");
      if (el.textContent !== text) el.textContent = text;
    });
    const cd = $("#refresh-countdown");
    if (cd) {
      if (state.connection.refreshing) cd.textContent = "Refreshing…";
      else {
        const left = Math.max(0, Math.ceil((state.nextRefreshAt - Date.now()) / 1000));
        cd.textContent = "Auto-refresh in " + left + "s";
      }
    }
  }

  function updateIntervalButtons() {
    $$("#interval-buttons button").forEach((btn) => {
      btn.classList.toggle("active", btn.getAttribute("data-interval") === state.interval);
    });
  }

  /* ---------------- Board ---------------- */

  function cardHtml(idea, index) {
    const long = idea.direction === "LONG";
    const ready = idea.tier === "READY";
    const strongWatch = !ready && (idea.grade === "STRONG" || /strong/i.test(idea.grade_label || ""));
    const selected = idea.symbol === state.selectedSymbol;
    const confidence = clampNum(Math.round(num(idea.confidence, 0)), 0, 100);
    const zone = idea.entry_zone || {};
    const zoneMin = zone.min != null ? zone.min : idea.entry;
    const zoneMax = zone.max != null ? zone.max : idea.entry;
    const tierLabel = ready ? "READY ALERT" : idea.grade_label || "WATCH";
    const tierClass = ready ? "tag-ready" : strongWatch ? "tag-strong" : "tag-watch";
    const sMove = favorableMovePct(idea.stop_loss, idea);
    const t1Move = favorableMovePct(idea.target_1, idea);
    const t2Move = favorableMovePct(idea.target_2, idea);
    const entrySub =
      state.currency === "INR"
        ? fmtRawNum(zoneMin) + " – " + fmtRawNum(zoneMax) + " USDT"
        : fmtRawNum(zoneMin) + " – " + fmtRawNum(zoneMax) + " zone";
    const advice = idea.action_advice || idea.guidance || idea.summary || idea.reasoning || "";
    const gate = !ready && idea.gate ? idea.gate : "";
    const chips = [];
    chips.push('<span class="meta-chip">R:R T1 1:' + fmtFixed(idea.target_1_rr, 1) + " · T2 1:" + fmtFixed(idea.target_2_rr, 1) + "</span>");
    if (idea.risk_usdt > 0) chips.push('<span class="meta-chip">Risk ' + esc(fmtMoney(idea.risk_usdt)) + "</span>");
    if (idea.strategy) chips.push('<span class="meta-chip">' + esc(idea.strategy) + "</span>");
    if (idea.pattern_confirms && idea.pattern_label) {
      chips.push('<span class="meta-chip chip-ok">' + esc(idea.pattern_label) + " confirmed (" + esc(idea.entry_timeframe) + ")</span>");
    } else if (idea.pattern_pending && idea.pattern_label) {
      chips.push('<span class="meta-chip chip-warn">' + esc(idea.pattern_label) + " forming — wait for close</span>");
    }
    if (idea.late_entry) chips.push('<span class="meta-chip chip-warn">Late move — wait for pullback</span>');
    if (idea.rank_note) chips.push('<span class="meta-chip">' + esc(idea.rank_note) + "</span>");
    const holdLine = idea.confidence_label || confidenceBand(confidence);
    return (
      '<article class="opportunity-card ' + (long ? "long" : "short") + " " + (selected ? "selected" : "") + '"' +
      ' data-symbol="' + esc(idea.symbol) + '" tabindex="0" role="button" aria-pressed="' + (selected ? "true" : "false") + '"' +
      ' aria-label="' + esc(idea.token + " " + (long ? "long" : "short") + " idea, confidence " + confidence) + '">' +
      '<div class="card-top">' +
      '<div class="card-id"><span class="rank-badge">#' + esc(idea.rank || index + 1) + "</span>" +
      '<div class="card-title-wrap"><div class="symbol-line">' +
      "<h3>" + esc(idea.token) + "<small>/USDT</small></h3>" +
      '<span class="tag ' + (long ? "tag-long" : "tag-short") + '">' + (long ? "LONG ↑" : "SHORT ↓") + "</span>" +
      '<span class="tag ' + tierClass + '">' + esc(tierLabel) + "</span></div>" +
      '<div class="sub-line"><span class="mini-chip">' + esc(idea.horizon) + "</span>" +
      '<span class="mini-chip">' + esc(idea.chart_interval) + "</span>" +
      '<span class="mini-chip" data-lock-symbol="' + esc(idea.symbol) + '">' + esc(statusTextForIdea(idea, false)) + "</span></div>" +
      "</div></div>" +
      '<div class="score-box"><span>Confidence</span><strong>' + confidence + "<small>/100</small></strong>" +
      '<div class="conf-bar"><i style="width:' + confidence + '%"></i></div>' +
      "<small>" + esc(holdLine) + (idea.holding_time ? " · " + esc(idea.holding_time) : "") + "</small></div>" +
      "</div>" +
      '<div class="levels">' +
      '<div class="level-cell"><span>Entry zone</span><strong class="tone-neutral">' + esc(fmtVal(idea.entry)) + "</strong><small>" + esc(entrySub) + "</small></div>" +
      '<div class="level-cell"><span>Stop loss</span><strong class="tone-down">' + esc(fmtVal(idea.stop_loss)) + "</strong>" +
      '<small class="tone-down">' + (sMove == null ? "—" : esc(fmtSignPct(sMove))) + "</small></div>" +
      '<div class="level-cell"><span>Target 1 · 1:' + esc(fmtFixed(idea.target_1_rr, 1)) + '</span><strong class="tone-up">' + esc(fmtVal(idea.target_1)) + "</strong>" +
      '<small class="tone-up">' + (t1Move == null ? "—" : esc(fmtSignPct(t1Move))) + "</small></div>" +
      '<div class="level-cell"><span>Target 2 · 1:' + esc(fmtFixed(idea.target_2_rr, 1)) + '</span><strong class="tone-up">' + esc(fmtVal(idea.target_2)) + "</strong>" +
      '<small class="tone-up">' + (t2Move == null ? "—" : esc(fmtSignPct(t2Move))) + "</small></div>" +
      "</div>" +
      (advice ? '<p class="advice ' + (ready ? "advice-ready" : "advice-watch") + '" title="' + esc(advice) + '">' + esc(advice) + "</p>" : "") +
      (chips.length ? '<div class="card-meta">' + chips.join("") + "</div>" : "") +
      (gate ? '<p class="gate-line"><span>Why not an alert yet:</span> ' + esc(gate) + "</p>" : "") +
      "</article>"
    );
  }

  function renderBoard() {
    const list = $("#signal-list");
    if (!list) return;
    const subtitle = $("#board-subtitle");
    const topN = Number((state.overview && state.overview.output_top_n) || 5) || 5;
    const topLabel = $("#top-n-label");
    if (topLabel) topLabel.textContent = String(topN);
    const col = $(".signals-column");
    const scrollTop = col ? col.scrollTop : 0;

    if (!state.opportunities.length) {
      if (state.connection.backend === null) {
        list.innerHTML = '<div class="skeleton-card"></div><div class="skeleton-card"></div><div class="skeleton-card"></div>';
        if (subtitle) subtitle.textContent = "Loading the ranked opportunity board…";
      } else if (state.connection.backend === false) {
        list.innerHTML =
          '<div class="empty-state"><span class="empty-icon">📡</span><h3>Backend offline</h3>' +
          "Could not load opportunities. Start the API on port 8000 and press Refresh.</div>";
        if (subtitle) subtitle.textContent = "Waiting for the backend API…";
      } else {
        list.innerHTML =
          '<div class="empty-state"><span class="empty-icon">📡</span><h3>No ranked ideas yet</h3>' +
          "The scanner is seeding candles/order books, or the market is quiet. The board populates after the first scan.</div>";
        if (subtitle) subtitle.textContent = "Waiting for the first completed scan…";
      }
      return;
    }

    if (subtitle) {
      let text = "Best " + topN + " right now · scalps + intraday · ranked by confidence";
      if (state.boardSource) text += " · source: " + state.boardSource;
      if (state.boardUpdatedAt) text += " · updated " + fmtClock(state.boardUpdatedAt);
      if (state.marketStale) text += " · stale snapshot (agent offline)";
      subtitle.textContent = text;
    }
    list.innerHTML = state.opportunities.map((idea, index) => cardHtml(idea, index)).join("");
    if (col) col.scrollTop = scrollTop;
  }

  /* ---------------- Detail panel ---------------- */

  function renderDetail() {
    const el = $("#detail-panel");
    if (!el) return;
    const idea = getSelectedIdea();
    if (!idea) {
      el.innerHTML =
        '<div class="panel-head"><div><h2>Trade plan</h2><p>Entry, stop loss, targets and why this idea is ranked here.</p></div></div>' +
        '<div class="empty-state"><span class="empty-icon">📊</span><h3>Select an opportunity</h3>' +
        "Pick a card from the Top-5 board to see the full plan, guidance and reasoning.</div>";
      return;
    }
    const long = idea.direction === "LONG";
    const ready = idea.tier === "READY";
    const strongWatch = !ready && (idea.grade === "STRONG" || /strong/i.test(idea.grade_label || ""));
    const tierLabel = ready ? "READY ALERT" : idea.grade_label || "WATCH";
    const tierClass = ready ? "tag-ready" : strongWatch ? "tag-strong" : "tag-watch";
    const confidence = clampNum(Math.round(num(idea.confidence, 0)), 0, 100);
    const zone = idea.entry_zone || {};
    const zoneMin = zone.min != null ? zone.min : idea.entry;
    const zoneMax = zone.max != null ? zone.max : idea.entry;
    const inr = state.currency === "INR";
    const alt = (v) => (inr ? '<small class="alt-line">' + esc(fmtRawNum(v)) + " USDT</small>" : "");

    const items = [
      {
        label: "Entry zone",
        value: fmtVal(zoneMin) + " – " + fmtVal(zoneMax),
        cls: "span-2 tone-neutral",
        extra: inr ? '<small class="alt-line">' + esc(fmtRawNum(zoneMin)) + " – " + esc(fmtRawNum(zoneMax)) + " USDT</small>" : "",
      },
      { label: "Stop loss", value: fmtVal(idea.stop_loss), cls: "tone-down", extra: alt(idea.stop_loss) },
      { label: "Target 1", value: fmtVal(idea.target_1), cls: "tone-up", extra: alt(idea.target_1) },
      { label: "Target 2", value: fmtVal(idea.target_2), cls: "tone-up", extra: alt(idea.target_2) },
      {
        label: "Reward : risk",
        value: "T1 1:" + fmtFixed(idea.target_1_rr, 1) + " · T2 1:" + fmtFixed(idea.target_2_rr, 1),
      },
      { label: "Risk per trade", value: idea.risk_usdt ? fmtMoney(idea.risk_usdt) : "—" },
      { label: "Position size", value: idea.position_size_usdt ? fmtMoney(idea.position_size_usdt) : "—" },
      { label: "Expected hold", value: idea.holding_time || "—" },
      {
        label: "Confidence",
        value: confidence + "/100" + (idea.confidence_label ? " · " + idea.confidence_label : ""),
      },
      { label: "Strategy", value: idea.strategy || "—", cls: "span-2" },
      { label: "Chart / entry TF", value: (idea.chart_interval || "3m") + " chart · " + (idea.entry_timeframe || "3m") + " entry" },
      { label: "Rank", value: idea.rank ? "#" + idea.rank : "—" },
      { label: "24h volume", value: idea.quote_volume_24h ? fmtCompactUSD(idea.quote_volume_24h) : "—" },
      { label: "RVOL", value: idea.rvol ? num(idea.rvol).toFixed(2) + "x" : "—" },
      { label: "Spread", value: fmtPctPlain(idea.spread_pct, 3) },
      { label: "ATR (1m)", value: idea.atr_1m_pct ? fmtPctPlain(idea.atr_1m_pct, 2) : "—" },
      {
        label: "Move 1m / 5m / 15m",
        value: fmtSignPct(idea.return_1m_pct) + " / " + fmtSignPct(idea.return_5m_pct) + " / " + fmtSignPct(idea.return_15m_pct),
        cls: "span-2",
      },
      {
        label: "Funding / OI change",
        value:
          (idea.funding_rate != null ? (num(idea.funding_rate) * 100).toFixed(4) + "%" : "—") +
          " / " +
          (idea.oi_change_pct != null ? fmtSignPct(idea.oi_change_pct) : "—"),
      },
      { label: "Pattern", value: patternText(idea), cls: "span-2" },
    ];

    const gridHtml = items
      .map(
        (it) =>
          '<div class="detail-item ' + (it.cls || "") + '"><span>' + esc(it.label) + "</span>" +
          "<strong>" + esc(it.value) + "</strong>" + (it.extra || "") + "</div>"
      )
      .join("");

    const advice = idea.action_advice || idea.summary || idea.reasoning || idea.guidance || "";
    const flows = [];
    if (advice) {
      flows.push(
        '<div class="flow-box flow-wide ' + (ready ? "flow-ready" : "flow-watch") + '">' +
          '<span class="flow-title">What to do</span><p>' + esc(advice) + "</p></div>"
      );
    }
    if (idea.direction_note) {
      flows.push(
        '<div class="flow-box flow-wide"><span class="flow-title">Why this direction</span><p>' + esc(idea.direction_note) + "</p></div>"
      );
    }
    if (idea.late_entry) {
      let text = "Price already moved " + num(idea.late_move_pct).toFixed(2) + "% in 15m";
      if (idea.late_distance_atr) text += " (" + num(idea.late_distance_atr).toFixed(1) + " ATR from VWAP/EMA)";
      text += ". Don't chase — wait for a pullback/retest before entering.";
      flows.push('<div class="flow-box flow-wide flow-danger"><span class="flow-title">Late entry warning</span><p>' + esc(text) + "</p></div>");
    }
    if (idea.rank_note) {
      flows.push('<div class="flow-box flow-wide"><span class="flow-title">Why this rank</span><p>' + esc(idea.rank_note) + "</p></div>");
    }
    if (idea.gate && !ready) {
      flows.push('<div class="flow-box flow-wide flow-muted"><span class="flow-title">Why not an alert yet</span><p>' + esc(idea.gate) + "</p></div>");
    } else if (!idea.gate && !ready && idea.guidance) {
      flows.push('<div class="flow-box flow-wide flow-muted"><span class="flow-title">Note</span><p>' + esc(idea.guidance) + "</p></div>");
    }
    if (idea.pattern_note && idea.pattern) {
      flows.push('<div class="flow-box flow-wide"><span class="flow-title">Pattern detail</span><p>' + esc(idea.pattern_note) + "</p></div>");
    }
    if (idea.reasons && idea.reasons.length) {
      flows.push(
        '<div class="flow-box flow-wide"><span class="flow-title">Evidence</span><div class="reason-chips">' +
          idea.reasons.map((r) => '<span class="reason-chip">' + esc(r) + "</span>").join("") +
          "</div></div>"
      );
    }
    flows.push(
      '<p class="fine-print">' +
        esc(idea.probability_note || "Confidence is a setup-quality score (0–100), not a promise or a win probability.") +
        " Manual execution only — verify the plan on your own chart before placing any order.</p>"
    );

    const metaLine = [];
    if (idea.locked_at) metaLine.push("Locked since " + fmtDateTime(idea.locked_at));
    if (idea.first_seen && idea.first_seen !== idea.locked_at) metaLine.push("first seen " + fmtDateTime(idea.first_seen));
    if (idea.age_minutes) metaLine.push(num(idea.age_minutes).toFixed(1) + "m old");

    el.innerHTML =
      '<div class="panel-head detail-head">' +
      '<div><h2>' + esc(idea.token) + ' <span class="head-sym">' + esc(idea.symbol) + "</span>" +
      '<span class="tag ' + (long ? "tag-long" : "tag-short") + '">' + (long ? "LONG ↑" : "SHORT ↓") + "</span>" +
      '<span class="tag ' + tierClass + '">' + esc(tierLabel) + "</span>" +
      '<span class="tag tag-muted">' + esc(idea.horizon) + "</span></h2>" +
      "<p>" + esc(idea.horizon_note || "") + (idea.horizon_note ? " · " : "") +
      (state.currency === "INR" ? "displayed in INR (order levels stay USDT)" : "displayed in USDT") +
      (idea.summary ? " · " + esc(idea.summary) : "") + "</p></div>" +
      '<div class="detail-status"><div class="status-line" data-lock-symbol="' + esc(idea.symbol) + '" data-lock-style="long">' +
      esc(statusTextForIdea(idea, true)) + "</div>" +
      (metaLine.length ? '<div class="status-sub">' + esc(metaLine.join(" · ")) + "</div>" : "") +
      "</div></div>" +
      '<div class="detail-grid">' + gridHtml + "</div>" +
      '<div class="detail-flow">' + flows.join("") + "</div>";
  }

  /* ---------------- Chart wiring ---------------- */

  function renderChartHeader() {
    const titleEl = $("#chart-title");
    const subEl = $("#chart-subtitle");
    if (!titleEl || !subEl) return;
    const idea = getSelectedIdea();
    if (!idea) {
      titleEl.textContent = "Price chart";
      subEl.textContent = "Select an opportunity to load live Binance USDT-M futures candles.";
      return;
    }
    const long = idea.direction === "LONG";
    const ready = idea.tier === "READY";
    const strong = !ready && /strong/i.test(idea.grade_label || "");
    titleEl.innerHTML =
      esc(idea.symbol) +
      ' <span class="tag ' + (long ? "tag-long" : "tag-short") + '">' + (long ? "LONG ↑" : "SHORT ↓") + "</span>" +
      ' <span class="tag ' + (ready ? "tag-ready" : strong ? "tag-strong" : "tag-muted") + '">' +
      esc(idea.grade_label || (ready ? "READY ALERT" : "WATCH")) + "</span>" +
      ' <span class="tag tag-muted">' + esc(idea.horizon || "SCALP") + "</span>";
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "local";
    const money = state.currency === "INR" ? "displayed in INR (order levels stay USDT)" : "prices in USDT";
    let statusText;
    if (state.candles.loading) statusText = "Loading " + state.interval + " candles…";
    else if (state.candles.error) statusText = "Candle feed error: " + state.candles.error;
    else if (state.candles.updatedAt) statusText = "updated " + fmtClock(state.candles.updatedAt);
    else statusText = "live";
    subEl.textContent =
      state.interval + " candles from Binance USDT-M futures · " + money + " · times in " + tz + " · " + statusText + " · auto-refresh 15s";
  }

  function buildOverlays(idea) {
    if (!idea) return null;
    const zone = idea.entry_zone || {};
    return {
      entryMin: num(zone.min, 0),
      entryMax: num(zone.max, 0),
      stop: num(idea.stop_loss, 0),
      t1: num(idea.target_1, 0),
      t2: num(idea.target_2, 0),
    };
  }

  function syncChartSelection() {
    if (!state.chart) return;
    const idea = getSelectedIdea();
    if (!idea) {
      state.candles = { symbol: "", interval: "", loading: false, error: "", updatedAt: null, data: [] };
      state.chart.showState("Select an opportunity above to load candles");
      renderChartHeader();
      return;
    }
    const same = state.candles.symbol === idea.symbol && state.candles.interval === state.interval;
    if (!same) {
      loadChart({ silent: false });
    } else {
      state.chart.setFormatter(fmtVal);
      state.chart.setOverlays(buildOverlays(idea));
      renderChartHeader();
    }
  }

  async function loadChart(options) {
    const opts = options || {};
    if (!state.chart) return;
    const idea = getSelectedIdea();
    if (!idea) {
      state.chart.showState("Select an opportunity above to load candles");
      renderChartHeader();
      return;
    }
    const symbol = idea.symbol;
    const interval = state.interval;
    const reqToken = ++state.chartRequest;
    state.nextChartAt = Date.now() + CHART_REFRESH_MS;
    state.candles.loading = true;
    state.candles.error = "";
    state.candles.symbol = symbol;
    state.candles.interval = interval;
    if (!opts.silent) {
      state.candles.data = [];
      state.chart.setFormatter(fmtVal);
      state.chart.setLoading(true, "Loading " + symbol + " " + interval + " candles…");
    }
    renderChartHeader();
    try {
      const data = await api(
        "/api/market/" + encodeURIComponent(symbol) + "/candles?interval=" + encodeURIComponent(interval) + "&limit=240",
        {},
        15000
      );
      if (reqToken !== state.chartRequest) return;
      const candles = Array.isArray(data) ? data : [];
      state.candles.loading = false;
      state.candles.error = "";
      state.candles.updatedAt = new Date();
      state.candles.data = candles;
      state.chart.setFormatter(fmtVal);
      if (!candles.length) {
        state.chart.showState("No candle data available for " + symbol + " " + interval + " yet");
      } else {
        state.chart.setData(candles, buildOverlays(idea));
      }
      renderChartHeader();
    } catch (err) {
      if (reqToken !== state.chartRequest) return;
      state.candles.loading = false;
      state.candles.error = (err && err.message) || "Could not load candles";
      if (!(state.candles.data.length && state.candles.symbol === symbol && state.candles.interval === interval)) {
        state.chart.setError(state.candles.error);
      }
      renderChartHeader();
    }
  }

  /* ---------------- Data refresh ---------------- */

  async function refreshAll(force) {
    if (state.connection.refreshing) return;
    state.connection.refreshing = true;
    state.nextRefreshAt = Date.now() + REFRESH_MS;
    const results = await Promise.allSettled([
      api("/health", {}, 8000),
      api("/api/market/overview", {}, 12000),
      api("/api/integrations/binance/status", {}, 8000),
      api("/api/audit/opportunities", {}, 15000),
      api("/api/audit/latest", {}, 25000),
    ]);
    const healthR = results[0];
    const overviewR = results[1];
    const credsR = results[2];
    const oppsR = results[3];
    const auditR = results[4];

    if (healthR.status === "fulfilled") {
      state.health = healthR.value;
      state.connection.backend = true;
    } else {
      state.connection.backend = false;
    }
    if (overviewR.status === "fulfilled") state.overview = overviewR.value;
    if (credsR.status === "fulfilled") state.credentials = credsR.value;

    let auditVal = null;
    if (auditR.status === "fulfilled") {
      auditVal = auditR.value;
      state.latestAudit = auditVal;
      state.auditError = null;
    } else if (!state.latestAudit) {
      state.auditError = (auditR.reason && auditR.reason.message) || "Audit request failed";
    }
    state.auditLoading = false;

    const freshOpps = oppsR.status === "fulfilled" && oppsR.value ? oppsR.value.opportunities || [] : [];
    const latestIdeas = auditVal && auditVal.summary ? auditVal.summary.opportunities || [] : [];
    let board = [];
    let source = "";
    if (freshOpps.length) {
      board = freshOpps;
      source = "live radar";
    } else if (latestIdeas.length) {
      board = latestIdeas;
      source = "last scan snapshot";
    }
    if (!board.length) {
      try {
        const active = await api("/api/signals/active", {}, 10000);
        const mapped = (active.signals || []).map(signalToIdea).filter((x) => x.symbol);
        board = dedupeIdeas(mapped);
        if (board.length) source = "active signals";
      } catch (err) {
        /* keep previous board below */
      }
    }

    const prevHasData = state.opportunities.length > 0;
    const auditStale = auditVal
      ? Boolean(auditVal.stale)
      : Boolean(oppsR.status === "fulfilled" && oppsR.value && oppsR.value.stale);
    state.auditStale = auditStale;
    const ovStatus = state.overview && state.overview.status ? String(state.overview.status).toUpperCase() : "";
    state.marketStale = Boolean((ovStatus && ovStatus !== "RUNNING") || auditStale);

    if (board.length) {
      const topN = Number((state.overview && state.overview.output_top_n) || 5) || 5;
      state.opportunities = sortAndLimit(board, topN);
      state.boardSource = source;
      state.boardUpdatedAt = new Date();
    } else if (!(prevHasData && state.marketStale)) {
      state.opportunities = [];
      state.boardSource = "";
    }

    if (!state.opportunities.some((o) => o.symbol === state.selectedSymbol)) {
      state.selectedSymbol = state.opportunities[0] ? state.opportunities[0].symbol : "";
    }

    state.connection.refreshing = false;
    state.connection.lastRefresh = new Date();

    renderHeader();
    renderBanners();
    renderBoard();
    renderDetail();
    renderAudit();
    renderBacktest();
    renderFooter();
    updateCountdowns();
    syncChartSelection();

    if (force) fetchFx();
  }

  async function fetchFx() {
    try {
      const fx = await api("/api/market/fx", {}, 12000);
      const rate = num(fx && fx.rate, 0);
      if (!(rate > 0)) return;
      const changed = Math.abs(rate - state.fxRate) > 0.0001;
      state.fxRate = rate;
      state.fxSource = (fx && fx.source) || "";
      state.fxUpdatedAt = (fx && fx.updated_at) || null;
      if (changed) {
        renderHeader();
        renderBoard();
        renderDetail();
        renderAudit();
        renderBacktest();
        renderFooter();
        updateCountdowns();
        if (state.chart) state.chart.setFormatter(fmtVal);
      }
    } catch (err) {
      /* keep fallback rate */
    }
  }

  /* ---------------- WebSocket stream ---------------- */

  let wsRetry = 1000;
  let wsSocket = null;

  function wsUrl() {
    if (API_BASE) return API_BASE.replace(/^http/i, "ws") + "/ws/signals";
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    return proto + "//" + window.location.host + "/ws/signals";
  }

  function scheduleWs() {
    window.setTimeout(connectSocket, wsRetry);
    wsRetry = Math.min(wsRetry * 2, 30000);
  }

  function connectSocket() {
    if (!("WebSocket" in window)) return;
    let socket;
    try {
      socket = new WebSocket(wsUrl());
    } catch (err) {
      scheduleWs();
      return;
    }
    wsSocket = socket;
    socket.onopen = () => {
      state.connection.ws = true;
      wsRetry = 1000;
      renderHeader();
    };
    socket.onclose = () => {
      state.connection.ws = false;
      renderHeader();
      if (wsSocket === socket) scheduleWs();
    };
    socket.onerror = () => {
      try {
        socket.close();
      } catch (err) {
        /* ignore */
      }
    };
    socket.onmessage = (event) => {
      try {
        const payload = JSON.parse(event.data);
        if (payload && payload.symbol) {
          const idea = signalToIdea(payload);
          const exists = state.opportunities.some((o) => o.symbol === idea.symbol);
          if (!exists && state.opportunities.length < 5) {
            state.opportunities = state.opportunities.concat([idea]).slice(0, 5);
            if (!state.selectedSymbol) state.selectedSymbol = idea.symbol;
            renderBoard();
            renderDetail();
            syncChartSelection();
          }
        }
      } catch (err) {
        /* ignore malformed pushes */
      }
      window.setTimeout(() => refreshAll(false), 1500);
    };
  }

  function startTimers() {
    window.setInterval(() => {
      updateCountdowns();
      if (document.hidden) return;
      if (!state.connection.refreshing && Date.now() >= state.nextRefreshAt) {
        refreshAll(false);
      }
      if (Date.now() >= state.nextChartAt && getSelectedIdea() && !state.candles.loading) {
        state.nextChartAt = Date.now() + CHART_REFRESH_MS;
        loadChart({ silent: true });
      }
    }, 1000);
    window.addEventListener("resize", () => {
      if (state.chart) state.chart.resize();
    });
  }


  /* ---------------- Audit panel ---------------- */

  function rowIsOnBoard(row, boardMap) {
    const symbol = String(row && row.symbol || "").toUpperCase();
    return Boolean(row && (row.on_board || row.published)) || boardMap.has(symbol);
  }

  function auditRowReason(row) {
    if (row.final_reason) return String(row.final_reason);
    const stages = row.stages && typeof row.stages === "object" ? row.stages : {};
    const parts = [];
    for (const key of Object.keys(stages)) {
      const st = stages[key];
      if (st && st.pass === false && st.reason) parts.push(String(st.reason));
    }
    if (parts.length) return parts.join(" · ");
    if (row.strategy_reason) return String(row.strategy_reason);
    if (row.final_reason_code) return String(row.final_reason_code);
    return row.published ? "Passed all gates — published" : "—";
  }

  function renderAudit() {
    const el = $("#audit-panel");
    if (!el) return;
    const active = document.activeElement;
    const wasSearch = active && active.id === "audit-search";
    const selStart = wasSearch && active.setSelectionRange ? active.selectionStart : null;
    const selEnd = wasSearch && active.setSelectionRange ? active.selectionEnd : null;

    const audit = state.latestAudit;
    const summary = audit && audit.summary && typeof audit.summary === "object" ? audit.summary : {};
    const allRows = audit && Array.isArray(audit.rows) ? audit.rows : [];
    const boardMap = new Map(state.opportunities.map((o, i) => [o.symbol, i]));
    let headerHtml =
      '<div class="panel-head"><div><h2>Scan audit · why each symbol was rejected</h2>' +
      "<p>Every scanned USDT-M perpetual, stage funnel, and the exact gate that filtered it out.</p></div>";

    if (!audit && state.auditLoading) {
      headerHtml += '<div class="audit-freshness"><span class="pill pill-warn">LOADING AUDIT</span></div></div>';
      el.innerHTML = headerHtml + '<div class="empty-state">Loading the latest scan audit…</div>';
      return;
    }
    if (!audit) {
      headerHtml += '<div class="audit-freshness"><span class="pill pill-off">AUDIT UNAVAILABLE</span></div></div>';
      el.innerHTML =
        headerHtml +
        '<div class="empty-state"><span class="empty-icon">🧾</span><h3>No audit data</h3>' +
        esc(state.auditError || "The latest scan audit could not be loaded from the backend.") +
        "</div>";
      return;
    }
    if (audit.available === false) {
      headerHtml += '<div class="audit-freshness"><span class="pill pill-warn">NO SCAN YET</span></div></div>';
      el.innerHTML =
        headerHtml +
        '<div class="empty-state"><span class="empty-icon">🧾</span><h3>No scan has been recorded</h3>' +
        "The audit table appears after the agent completes its first futures scan.</div>";
      return;
    }

    const scanTime = audit.last_scan_at || audit.timestamp || summary.timestamp || null;
    const stale = Boolean(audit.stale) || state.auditStale;
    let freshHtml =
      '<span class="pill ' + (stale ? "pill-warn" : "pill-ok") + '">' +
      (stale ? "STALE SNAPSHOT" : "FRESH SCAN") + "</span>" +
      (scanTime
        ? '<span class="small muted" title="' + esc(String(scanTime)) + '">last scan ' + esc(fmtAgo(scanTime)) + " (" + esc(fmtDateTime(scanTime)) + ")</span>"
        : "");
    if (audit.age_seconds != null && stale) {
      freshHtml += '<span class="small muted">age ' + esc(fmtRemaining(num(audit.age_seconds) * 1000)) + "</span>";
    }
    headerHtml += '<div class="audit-freshness">' + freshHtml + "</div></div>";

    /* ---- summary ---- */
    const funnel = summary.funnel && typeof summary.funnel === "object" ? summary.funnel : {};
    const funnelOrder = ["universe", "liquidity", "volatility", "derivatives", "structure", "mos", "shortlisted", "published"];
    const funnelLabels = {
      universe: "Universe",
      liquidity: "Liquidity",
      volatility: "Volatility",
      derivatives: "Derivatives",
      structure: "Structure",
      mos: "MOS",
      shortlisted: "Shortlist",
      published: "Published",
    };
    const keys = funnelOrder.filter((k) => k in funnel).concat(
      Object.keys(funnel).filter((k) => !funnelOrder.includes(k))
    );
    const funnelHtml = keys.length
      ? keys
          .map((key, i) => {
            const val = num(funnel[key], 0);
            const hot = key === "published" ? val > 0 : val > 0 && (i === 0 || num(funnel[keys[i - 1]], 0) !== val);
            return (
              (i ? '<span class="funnel-arrow">→</span>' : "") +
              '<span class="funnel-step' + (hot ? " hot" : "") + '">' +
              esc(funnelLabels[key] || key) + " <b>" + esc(String(val)) + "</b></span>"
            );
          })
          .join("")
      : '<span class="small muted">No funnel data in this snapshot.</span>';

    const statusCounts = summary.status_counts && typeof summary.status_counts === "object" ? summary.status_counts : {};
    const stagesPass = summary.stage_pass && typeof summary.stage_pass === "object" ? summary.stage_pass : {};
    const passBits = [];
    for (const [k, v] of Object.entries(stagesPass)) {
      passBits.push('<span class="audit-mini">' + esc(k) + "<b>" + esc(String(v)) + "</b></span>");
    }
    if (summary.oi_gate_bypassed != null) {
      passBits.push('<span class="audit-mini">OI gate bypassed<b>' + esc(String(summary.oi_gate_bypassed)) + "</b></span>");
    }
    for (const [k, v] of Object.entries(statusCounts)) {
      if (k === "PUBLISHED") continue;
      passBits.push('<span class="audit-mini">' + esc(String(k).replace(/^REJECTED_/, "")) + "<b>" + esc(String(v)) + "</b></span>");
    }

    const rejects = Array.isArray(summary.top_reject_reasons) ? summary.top_reject_reasons : [];
    const rejectHtml = rejects.length
      ? '<div class="reject-chips">' +
        rejects
          .slice(0, 8)
          .map(
            (r) =>
              '<span class="reject-chip">' + esc(String(r.code || r.reason || "UNKNOWN")) +
              " × " + esc(String(r.count != null ? r.count : "")) + "</span>"
          )
          .join("") +
        "</div>"
      : "";
    const notes = [];
    if (stale && audit.message) notes.push(String(audit.message));
    if (summary.notes) notes.push(String(summary.notes));

    const summaryHtml =
      '<div class="audit-summary"><div class="funnel">' + funnelHtml + "</div>" +
      (passBits.length ? '<div class="audit-stats">' + passBits.join("") + "</div>" : "") +
      rejectHtml +
      (notes.length ? '<div class="audit-notes">' + notes.map((n) => esc(n)).join("<br>") + "</div>" : "") +
      "</div>";

    /* ---- rows + controls ---- */
    const decorated = allRows
      .filter((r) => r && r.symbol)
      .map((r) => {
        const sym = String(r.symbol).toUpperCase();
        const onBoard = rowIsOnBoard(r, boardMap);
        const stageReasons = [];
        const stages = r.stages && typeof r.stages === "object" ? r.stages : {};
        for (const key of Object.keys(stages)) {
          const st = stages[key];
          if (st && st.pass === false && st.reason) stageReasons.push(String(st.reason));
        }
        const reason = auditRowReason(r);
        const status = String(r.final_status || (onBoard ? "PUBLISHED" : "REJECTED")).toUpperCase();
        const score = r.tqs_value != null ? r.tqs_value : r.setup_score != null ? r.setup_score : r.mos;
        return {
          raw: r,
          symbol: sym,
          onBoard,
          boardRank: boardMap.has(sym) ? boardMap.get(sym) : 999,
          status,
          reason,
          score,
          marketRank: num(r.market_rank, 999999),
          haystack: [
            sym,
            status,
            reason,
            r.final_reason_code || "",
            r.strategy_reason || "",
            r.strategy_type || "",
            r.direction || "",
            stageReasons.join(" "),
            Object.values(stages)
              .map((st) => (st && st.code) || "")
              .join(" "),
          ]
            .join(" ")
            .toLowerCase(),
        };
      });

    decorated.sort((a, b) => {
      if (a.onBoard !== b.onBoard) return a.onBoard ? -1 : 1;
      if (a.onBoard && b.onBoard && a.boardRank !== b.boardRank) return a.boardRank - b.boardRank;
      if (a.marketRank !== b.marketRank) return a.marketRank - b.marketRank;
      return a.symbol.localeCompare(b.symbol);
    });

    const boardCount = decorated.filter((r) => r.onBoard).length;
    const rejectedCount = decorated.length - boardCount;
    const filter = state.auditFilter;
    const query = state.auditSearch.trim().toLowerCase();
    const filtered = decorated.filter((r) => {
      if (filter === "board" && !r.onBoard) return false;
      if (filter === "rejected" && r.onBoard) return false;
      if (query && r.haystack.indexOf(query) === -1) return false;
      return true;
    });
    const limit = Math.max(20, state.auditLimit || AUDIT_INITIAL_ROWS);
    const visible = filtered.slice(0, limit);

    const filterBtn = (key, label, count) =>
      '<button type="button" data-audit-filter="' + key + '" class="' + (filter === key ? "active" : "") + '">' +
      esc(label) + " (" + count + ")</button>";

    const controlHtml =
      '<div class="audit-controls">' +
      '<div class="segmented" role="group" aria-label="Audit row filter">' +
      filterBtn("all", "All rows", decorated.length) +
      filterBtn("board", "● On board", boardCount) +
      filterBtn("rejected", "○ Rejected", rejectedCount) +
      "</div>" +
      '<div class="search-box"><input id="audit-search" type="search" placeholder="Search symbol, reason, gate code…" ' +
      'value="' + esc(state.auditSearch) + '" aria-label="Search audit rows" autocomplete="off" /></div>' +
      "</div>";

    let tableHtml;
    if (!decorated.length) {
      tableHtml =
        '<div class="empty-state" style="margin-top:10px">The latest scan snapshot has no per-symbol rows.</div>';
    } else if (!filtered.length) {
      tableHtml =
        '<div class="empty-state" style="margin-top:10px">No symbols match this filter/search. ' +
        '<button type="button" class="link-button" data-audit-filter="all">Clear filter</button></div>';
    } else {
      const rowsHtml = visible
        .map((r) => {
          const raw = r.raw;
          const metrics = [];
          if (raw.spread_pct != null) metrics.push("Spr " + fmtPctPlain(raw.spread_pct, 3));
          if (raw.quote_volume_24h != null) metrics.push("Vol " + fmtCompactUSD(raw.quote_volume_24h));
          if (raw.rvol != null) metrics.push("RVOL " + num(raw.rvol).toFixed(2) + "x");
          if (raw.return_15m_pct != null) metrics.push("15m " + fmtSignPct(raw.return_15m_pct));
          if (raw.direction) metrics.push(String(raw.direction));
          return (
            '<tr class="' + (r.onBoard ? "is-board" : "") + '">' +
            '<td class="col-sym"><strong>' + esc(r.symbol) + "</strong>" +
            (raw.published ? ' <span class="small muted">published</span>' : "") + "</td>" +
            '<td class="col-board"><span class="pill-sm ' + (r.onBoard ? "pill-ok" : "pill-danger") + '">' +
            (r.onBoard ? "● On board" : "○ Rejected") + "</span></td>" +
            '<td class="col-status">' + esc(r.status) + "</td>" +
            '<td class="col-score">' + (r.score != null ? esc(num(r.score).toFixed(1)) : "—") + "</td>" +
            '<td class="col-metrics"><span class="small muted">' + esc(metrics.join(" · ") || "—") + "</span></td>" +
            '<td class="col-reason">' + esc(r.reason) + "</td>" +
            "</tr>"
          );
        })
        .join("");

      tableHtml =
        '<div class="table-wrap"><table class="audit-table"><thead><tr>' +
        "<th>Symbol</th><th>Board</th><th>Final status</th><th>Score</th><th>Metrics</th>" +
        "<th>Final reason / failed gate</th>" +
        "</tr></thead><tbody>" + rowsHtml + "</tbody></table></div>" +
        '<div class="audit-more-row small muted">Showing ' + visible.length + " of " + filtered.length +
        " matching rows (of " + decorated.length + " scanned, board rows first)" +
        (filtered.length > visible.length
          ? ' · <button type="button" class="link-button" data-audit-more>Show ' +
            Math.min(60, filtered.length - visible.length) + " more</button>"
          : "") +
        "</div>";
    }

    const auditNote =
      '<p class="audit-note">' +
      (summary.thresholds && typeof summary.thresholds === "object"
        ? "Thresholds: " +
          esc(
            Object.entries(summary.thresholds)
              .slice(0, 12)
              .map(([k, v]) => k + "=" + (Array.isArray(v) ? "[" + v.join(", ") + "]" : String(v)))
              .join(" · ")
          ) +
          ". "
        : "") +
      "Board rows are listed first with ●; every other scanned symbol is ○ rejected with its first failed gate.</p>";

    el.innerHTML =
      headerHtml + summaryHtml + controlHtml + tableHtml + auditNote;

    if (wasSearch) {
      const input = $("#audit-search");
      if (input) {
        input.focus();
        if (selStart != null && selEnd != null) {
          try {
            input.setSelectionRange(selStart, selEnd);
          } catch (err) {
            /* search inputs may not support selection in some browsers */
          }
        }
      }
    }
  }

  /* ---------------- Backtest panel ---------------- */

  function renderBacktest() {
    const el = $("#backtest-result");
    if (!el) return;
    const bt = state.backtest;
    if (bt.loading) {
      el.innerHTML =
        '<div class="empty-state">Running walk-forward futures backtest… this can take a few seconds while 1m klines are fetched.</div>';
      return;
    }
    if (bt.error) {
      el.innerHTML =
        '<div class="banner banner-danger"><strong>Backtest unavailable.</strong> ' + esc(bt.error) + "</div>";
      return;
    }
    const r = bt.result;
    if (!r) {
      el.innerHTML = "";
      return;
    }
    if (r.error) {
      el.innerHTML = '<div class="banner banner-warning"><strong>Backtest could not run.</strong> ' + esc(r.error) + "</div>";
      return;
    }
    const trades = Array.isArray(r.trades) ? r.trades : [];
    const metric = (label, value, cls) =>
      '<div class="metric"><span>' + esc(label) + '</span><strong class="' + (cls || "") + '">' + esc(value) + "</strong></div>";
    const pnl = num(r.net_pnl_usdt, 0);
    const pnlPct = num(r.total_pnl_pct, 0);
    const metrics = [
      metric("Trades", String(r.total_trades != null ? r.total_trades : r.filled_trades != null ? r.filled_trades : trades.length)),
      metric("Win rate", r.win_rate_pct != null ? fmtPctPlain(r.win_rate_pct, 1) : "—", num(r.win_rate_pct, 0) >= 50 ? "up" : "down"),
      metric("Profit factor", r.profit_factor != null ? num(r.profit_factor).toFixed(2) : "—", num(r.profit_factor, 0) >= 1 ? "up" : "down"),
      metric("Net P&L", r.net_pnl_usdt != null ? fmtMoney(r.net_pnl_usdt) : "—", pnl >= 0 ? "up" : "down"),
      metric("Return", r.total_pnl_pct != null ? fmtSignPct(pnlPct, 2) : "—", pnlPct >= 0 ? "up" : "down"),
      metric("Max drawdown", r.max_drawdown_pct != null ? fmtPctPlain(r.max_drawdown_pct, 2) : "—", "down"),
      metric("Avg R", r.average_r_multiple != null ? num(r.average_r_multiple).toFixed(2) + "R" : "—"),
      metric("Avg hold", r.average_hold_minutes != null ? num(r.average_hold_minutes).toFixed(1) + "m" : "—"),
      metric("Fill rate", r.fill_rate_pct != null ? fmtPctPlain(r.fill_rate_pct, 1) : "—"),
      metric("Expectancy", r.expectancy_usdt != null ? fmtMoney(r.expectancy_usdt) : "—"),
      metric("Signals", String(r.total_signals != null ? r.total_signals : "—")),
      metric("Fees", r.total_fees_usdt != null ? fmtMoney(r.total_fees_usdt) : "—"),
    ].join("");

    let tradesHtml = "";
    if (trades.length) {
      const shown = trades.slice(0, 25);
      tradesHtml =
        '<div class="table-wrap"><table class="trades-table"><thead><tr>' +
        "<th>#</th><th>Time</th><th>Dir</th><th>Strategy</th><th>Entry</th><th>Exit</th><th>Outcome</th><th>Net PnL</th><th>Pct</th><th>Hold</th>" +
        "</tr></thead><tbody>" +
        shown
          .map((t, i) => {
            const entryT = t.entry_time || t.timestamp || null;
            const dir = String(t.direction || "").toUpperCase();
            const out = String(t.outcome || "—").toUpperCase();
            const pnlVal = num(t.net_pnl_usdt, 0);
            return (
              "<tr><td>" + (i + 1) + "</td>" +
              "<td>" + esc(entryT ? fmtDateTime(entryT) : "—") + "</td>" +
              '<td class="' + (dir === "LONG" ? "up" : dir === "SHORT" ? "down" : "") + '">' + esc(dir || "—") + "</td>" +
              "<td>" + esc(t.strategy_type || "—") + "</td>" +
              "<td>" + esc(t.entry_price != null ? fmtRawNum(t.entry_price) : "—") + "</td>" +
              "<td>" + esc(t.exit_price != null ? fmtRawNum(t.exit_price) : "—") + "</td>" +
              "<td>" + esc(out) + "</td>" +
              '<td class="' + (pnlVal >= 0 ? "up" : "down") + '">' + esc(t.net_pnl_usdt != null ? fmtMoney(t.net_pnl_usdt) : "—") + "</td>" +
              '<td class="' + (num(t.pnl_pct, 0) >= 0 ? "up" : "down") + '">' + esc(t.pnl_pct != null ? fmtSignPct(t.pnl_pct, 2) : "—") + "</td>" +
              "<td>" + esc(t.duration_minutes != null ? num(t.duration_minutes).toFixed(0) + "m" : "—") + "</td></tr>"
            );
          })
          .join("") +
        "</tbody></table></div>" +
        (trades.length > shown.length
          ? '<p class="small muted" style="margin-top:6px">Showing first ' + shown.length + " of " + trades.length + " trades.</p>"
          : "");
    }

    el.innerHTML =
      '<div class="bt-head"><h3>' + esc(r.symbol || "") +
      ' <span class="tag tag-muted">' + esc(String(r.strategy_type || "futures backtest").toUpperCase()) + "</span>" +
      '<span class="tag tag-long">NO ORDERS · RESEARCH</span></h3>' +
      (r.period_start || r.period_end
        ? '<span class="small muted">' + esc(fmtDateTime(r.period_start)) + " → " + esc(fmtDateTime(r.period_end)) + "</span>"
        : "") +
      "</div>" +
      '<div class="metric-grid">' + metrics + "</div>" +
      tradesHtml;
  }

  /* ---------------- Events + init ---------------- */

  function selectSymbol(symbol) {
    const sym = String(symbol || "").toUpperCase();
    if (!state.opportunities.some((o) => o.symbol === sym)) return;
    state.selectedSymbol = sym;
    renderBoard();
    renderDetail();
    syncChartSelection();
  }

  function bindEvents() {
    document.addEventListener("click", (event) => {
      const target = event.target;
      if (!(target instanceof Element)) return;

      const actionEl = target.closest("[data-action]");
      if (actionEl) {
        const action = actionEl.getAttribute("data-action");
        if (action === "retry") {
          if (state.connection.refreshing) return;
          state.nextRefreshAt = Date.now();
          refreshAll(true);
          return;
        }
      }

      const curBtn = target.closest("[data-currency]");
      if (curBtn) {
        const next = normalizeCurrency(curBtn.getAttribute("data-currency"));
        if (next !== state.currency) {
          state.currency = next;
          try {
            window.localStorage.setItem("csai.currency", next);
          } catch (err) {
            /* storage blocked */
          }
          renderHeader();
          renderBoard();
          renderDetail();
          renderAudit();
          renderBacktest();
          renderFooter();
          renderChartHeader();
          if (state.chart) state.chart.setFormatter(fmtVal);
          updateCountdowns();
        }
        return;
      }

      const card = target.closest(".opportunity-card[data-symbol]");
      if (card) {
        selectSymbol(card.getAttribute("data-symbol"));
        return;
      }

      const intervalBtn = target.closest("#interval-buttons [data-interval]");
      if (intervalBtn) {
        const nextInterval = intervalBtn.getAttribute("data-interval") || "3m";
        if (nextInterval !== state.interval) {
          state.interval = nextInterval;
          updateIntervalButtons();
          loadChart({ silent: false });
        }
        return;
      }

      const filterBtn = target.closest("[data-audit-filter]");
      if (filterBtn) {
        state.auditFilter = filterBtn.getAttribute("data-audit-filter") || "all";
        state.auditLimit = AUDIT_INITIAL_ROWS;
        renderAudit();
        return;
      }

      const moreBtn = target.closest("[data-audit-more]");
      if (moreBtn) {
        state.auditLimit = (state.auditLimit || AUDIT_INITIAL_ROWS) + 60;
        renderAudit();
        return;
      }

      const refreshBtn = target.closest("#refresh-btn");
      if (refreshBtn) {
        refreshAll(true);
      }
    });

    document.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      const target = event.target;
      if (!(target instanceof Element)) return;
      const card = target.closest(".opportunity-card[data-symbol]");
      if (card) {
        event.preventDefault();
        selectSymbol(card.getAttribute("data-symbol"));
      }
    });

    const auditPanel = $("#audit-panel");
    if (auditPanel) {
      auditPanel.addEventListener("input", (event) => {
        const target = event.target;
        if (target && target.id === "audit-search") {
          state.auditSearch = target.value || "";
          state.auditLimit = AUDIT_INITIAL_ROWS;
          renderAudit();
        }
      });
    }

    const form = $("#backtest-form");
    if (form) {
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (state.backtest.loading) return;
        const symbolInput = $("#backtest-symbol");
        const daysInput = $("#backtest-days");
        const symbol = String((symbolInput && symbolInput.value) || "").trim().toUpperCase();
        const days = num(daysInput && daysInput.value, 7);
        if (!symbol) {
          state.backtest = { loading: false, result: null, error: "Enter a futures symbol such as BTCUSDT." };
          renderBacktest();
          return;
        }
        state.backtest = { loading: true, result: null, error: "" };
        renderBacktest();
        const btn = $("#backtest-run");
        if (btn) btn.disabled = true;
        try {
          const result = await api(
            "/api/signals/backtest",
            { method: "POST", body: JSON.stringify({ symbol, days }) },
            90000
          );
          state.backtest = { loading: false, result, error: "" };
        } catch (err) {
          state.backtest = {
            loading: false,
            result: null,
            error: (err && err.message) || "Backtest request failed",
          };
        } finally {
          if (btn) btn.disabled = false;
          renderBacktest();
        }
      });
    }

    document.addEventListener("visibilitychange", () => {
      if (!document.hidden && !state.connection.refreshing && Date.now() >= state.nextRefreshAt) {
        refreshAll(false);
      }
    });
  }

  function init() {
    try {
      const savedCurrency = window.localStorage.getItem("csai.currency");
      if (savedCurrency) state.currency = normalizeCurrency(savedCurrency);
    } catch (err) {
      /* storage blocked */
    }

    const canvas = $("#price-chart");
    const tooltip = $("#chart-tooltip");
    if (canvas && tooltip && typeof window.CandleChart === "function") {
      state.chart = new window.CandleChart(canvas, tooltip, {
        formatPrice: fmtVal,
        formatVolume: (v) => fmtCompactNumber(v),
      });
      state.chart.showState("Select an opportunity to load candles");
    }

    updateIntervalButtons();
    bindEvents();

    renderHeader();
    renderBanners();
    renderBoard();
    renderDetail();
    renderAudit();
    renderBacktest();
    renderFooter();
    renderChartHeader();

    connectSocket();
    startTimers();
    refreshAll(true);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
