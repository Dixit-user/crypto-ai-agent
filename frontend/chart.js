/* Dependency-free candlestick + volume chart for the Crypto Scalping AI dashboard. */
(function () {
  "use strict";

  const UP = "#22c55e";
  const DOWN = "#ef4444";
  const CYAN = "#22d3ee";

  function clamp(v, lo, hi) {
    return Math.min(hi, Math.max(lo, v));
  }

  function wrapText(ctx, text, maxWidth) {
    const words = String(text).split(" ");
    const lines = [];
    let line = "";
    for (const word of words) {
      const next = line ? line + " " + word : word;
      if (ctx.measureText(next).width > maxWidth && line) {
        lines.push(line);
        line = word;
      } else {
        line = next;
      }
    }
    if (line) lines.push(line);
    return lines;
  }

  class CandleChart {
    constructor(canvas, tooltipEl, options) {
      this.canvas = canvas;
      this.ctx = canvas.getContext("2d");
      this.tooltip = tooltipEl;
      this.formatPrice = (options && options.formatPrice) || ((v) => String(v));
      this.formatVolume = (options && options.formatVolume) || ((v) => String(v));
      this.candles = [];
      this.overlays = null;
      this.loading = false;
      this.error = "";
      this.emptyText = "No candle data yet";
      this.hover = null;
      this.layout = null;
      this.step = 1;
      this.cssW = 0;
      this.cssH = 0;
      this.dpr = 1;

      this._onMove = (e) => this.handleMove(e);
      this._onLeave = () => {
        this.hover = null;
        this.hideTooltip();
        this.draw();
      };
      this.canvas.addEventListener("mousemove", this._onMove);
      this.canvas.addEventListener("mouseleave", this._onLeave);

      if (typeof ResizeObserver !== "undefined") {
        this._ro = new ResizeObserver(() => this.resize());
        this._ro.observe(this.canvas.parentElement);
      } else {
        window.addEventListener("resize", () => this.resize());
      }
      this.resize();
    }

    setFormatter(fn) {
      this.formatPrice = fn;
      this.draw();
    }

    setLoading(loading, text) {
      this.loading = !!loading;
      if (text) this.emptyText = text;
      this.error = "";
      this.candles = [];
      this.overlays = null;
      this.hideTooltip();
      this.draw();
    }

    setError(message) {
      this.error = message || "Could not load candles";
      this.loading = false;
      this.draw();
    }

    showState(text) {
      this.candles = [];
      this.overlays = null;
      this.loading = false;
      this.error = "";
      this.emptyText = text;
      this.hideTooltip();
      this.draw();
    }

    setData(candles, overlays) {
      this.candles = (Array.isArray(candles) ? candles : [])
        .map((c) => ({
          time: Number(c.time),
          open: Number(c.open),
          high: Number(c.high),
          low: Number(c.low),
          close: Number(c.close),
          volume: Number(c.volume || 0),
        }))
        .filter(
          (c) =>
            Number.isFinite(c.time) &&
            [c.open, c.high, c.low, c.close].every(Number.isFinite)
        )
        .sort((a, b) => a.time - b.time);
      this.overlays = overlays || null;
      this.loading = false;
      this.error = "";
      this.hover = null;
      this.hideTooltip();
      this.draw();
    }

    setOverlays(overlays) {
      this.overlays = overlays || null;
      this.draw();
    }

    resize() {
      const parent = this.canvas.parentElement;
      if (!parent) return;
      const w = Math.max(220, Math.round(parent.clientWidth));
      const h = Math.max(240, Math.round(parent.clientHeight));
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      if (
        this.cssW === w &&
        this.cssH === h &&
        this.canvas.width === Math.round(w * dpr)
      ) {
        return;
      }
      this.cssW = w;
      this.cssH = h;
      this.dpr = dpr;
      this.canvas.width = Math.round(w * dpr);
      this.canvas.height = Math.round(h * dpr);
      this.canvas.style.width = w + "px";
      this.canvas.style.height = h + "px";
      this.draw();
    }

    computeLayout() {
      const W = this.cssW || 600;
      const H = this.cssH || 400;
      const axisRight = 88;
      const axisBottom = 26;
      const left = 6;
      const right = Math.max(left + 60, W - axisRight);
      const top = 12;
      const bottom = Math.max(top + 80, H - axisBottom);
      const priceBottom = top + (bottom - top) * 0.76;
      return { W, H, left, right, top, bottom, priceBottom, axisRight, axisBottom };
    }

    handleMove(e) {
      if (!this.candles.length || !this.layout) return;
      const rect = this.canvas.getBoundingClientRect();
      const x = e.clientX - rect.left;
      const y = e.clientY - rect.top;
      const L = this.layout;
      if (x < L.left || x > L.right || y < L.top || y > L.bottom) {
        if (this.hover) {
          this.hover = null;
          this.hideTooltip();
          this.draw();
        }
        return;
      }
      const idx = clamp(
        Math.floor((x - L.left) / this.step),
        0,
        this.candles.length - 1
      );
      this.hover = { x, y, idx };
      this.draw();
      this.renderTooltip(rect, x, y, idx);
    }

    hideTooltip() {
      if (this.tooltip) this.tooltip.hidden = true;
    }

    renderTooltip(rect, x, y, idx) {
      if (!this.tooltip) return;
      const c = this.candles[idx];
      const prev = idx > 0 ? this.candles[idx - 1] : null;
      const change =
        prev && prev.close ? ((c.close - prev.close) / prev.close) * 100 : null;
      const when = new Date(c.time);
      const timeText = when.toLocaleString([], {
        day: "2-digit",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      });
      const row = (label, value, cls) =>
        `<div class="tt-row"><span>${label}</span><b${cls ? ` class="${cls}"` : ""}>${value}</b></div>`;
      this.tooltip.innerHTML =
        `<div class="tt-time">${timeText}</div>` +
        row("O", this.formatPrice(c.open)) +
        row("H", this.formatPrice(c.high)) +
        row("L", this.formatPrice(c.low)) +
        row("C", this.formatPrice(c.close), c.close >= c.open ? "up" : "down") +
        (change != null
          ? row(
              "Chg",
              `${change >= 0 ? "+" : ""}${change.toFixed(2)}%`,
              change >= 0 ? "up" : "down"
            )
          : "") +
        row("Vol", this.formatVolume(c.volume));
      this.tooltip.hidden = false;
      const ttW = this.tooltip.offsetWidth || 170;
      const ttH = this.tooltip.offsetHeight || 140;
      let left = x + 16;
      if (left + ttW > rect.width - 8) left = x - ttW - 16;
      left = clamp(left, 8, Math.max(8, rect.width - ttW - 8));
      let top = y - ttH / 2;
      top = clamp(top, 8, Math.max(8, rect.height - ttH - 8));
      this.tooltip.style.left = `${left}px`;
      this.tooltip.style.top = `${top}px`;
    }

    formatAxisTime(ms, isFirst) {
      const d = new Date(ms);
      const clock = d.toLocaleTimeString([], {
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      });
      if (isFirst) {
        return (
          d.toLocaleDateString([], { day: "2-digit", month: "short" }) +
          " " +
          clock
        );
      }
      return clock;
    }

    draw() {
      const ctx = this.ctx;
      if (!ctx || !this.cssW || !this.cssH) return;
      const L = this.computeLayout();
      this.layout = L;
      const { W, H, left, right, top, bottom, priceBottom } = L;
      ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
      ctx.clearRect(0, 0, W, H);

      if (!this.candles.length) {
        const msg = this.error || (this.loading ? "Loading candles…" : this.emptyText);
        ctx.font = "12px 'Segoe UI', system-ui, sans-serif";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillStyle = this.error ? "#fca5a5" : "#8b9bb4";
        const lines = wrapText(ctx, msg, Math.max(120, W - 60));
        const startY = H / 2 - ((lines.length - 1) * 18) / 2;
        lines.forEach((line, i) => ctx.fillText(line, W / 2, startY + i * 18));
        ctx.textAlign = "left";
        return;
      }

      const candles = this.candles;
      const n = candles.length;
      this.step = (right - left) / n;
      const xFor = (i) => left + (i + 0.5) * this.step;
      const bodyW = clamp(this.step * 0.68, 1, 14);

      let pMin = Infinity;
      let pMax = -Infinity;
      for (const c of candles) {
        if (c.low < pMin) pMin = c.low;
        if (c.high > pMax) pMax = c.high;
      }
      const ov = this.overlays;
      let oMin = pMin;
      let oMax = pMax;
      if (ov) {
        for (const key of ["entryMin", "entryMax", "stop", "t1", "t2"]) {
          const v = Number(ov[key]);
          if (Number.isFinite(v) && v > 0) {
            if (v < oMin) oMin = v;
            if (v > oMax) oMax = v;
          }
        }
      }
      const span = Math.max(oMax - oMin, Math.abs(oMax) * 0.0005, 1e-12);
      const pad = span * 0.06;
      const yMin = oMin - pad;
      const yMax = oMax + pad;
      const yFor = (p) =>
        priceBottom - ((p - yMin) / (yMax - yMin)) * (priceBottom - top);

      /* horizontal grid + price axis */
      ctx.font = "10px 'Segoe UI', system-ui, sans-serif";
      ctx.textBaseline = "middle";
      ctx.textAlign = "left";
      const ticks = 5;
      for (let i = 0; i <= ticks; i++) {
        const p = yMin + ((yMax - yMin) * i) / ticks;
        const y = Math.round(yFor(p)) + 0.5;
        ctx.strokeStyle = "rgba(148,163,184,0.10)";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(left, y);
        ctx.lineTo(right, y);
        ctx.stroke();
        ctx.fillStyle = "#8b9bb4";
        ctx.fillText(this.formatPrice(p), right + 8, y);
      }

      /* vertical grid + time axis */
      const tickCount = Math.min(6, n);
      for (let t = 0; t < tickCount; t++) {
        const idx =
          tickCount === 1
            ? 0
            : Math.round((t / (tickCount - 1)) * (n - 1));
        const x = xFor(idx);
        ctx.strokeStyle = "rgba(148,163,184,0.07)";
        ctx.beginPath();
        ctx.moveTo(Math.round(x) + 0.5, top);
        ctx.lineTo(Math.round(x) + 0.5, bottom);
        ctx.stroke();
        ctx.fillStyle = "#8b9bb4";
        ctx.textAlign = t === 0 ? "left" : t === tickCount - 1 ? "right" : "center";
        ctx.fillText(this.formatAxisTime(candles[idx].time, t === 0), x, bottom + 14);
      }

      /* volume */
      const volTop = priceBottom + 10;
      const volBottom = bottom;
      let volMax = 0;
      for (const c of candles) if (c.volume > volMax) volMax = c.volume;
      if (volMax <= 0) volMax = 1;
      for (let i = 0; i < n; i++) {
        const c = candles[i];
        const h = Math.max(0.5, (c.volume / volMax) * (volBottom - volTop));
        const x = xFor(i);
        ctx.fillStyle =
          c.close >= c.open ? "rgba(34,197,94,0.30)" : "rgba(239,68,68,0.30)";
        ctx.fillRect(x - bodyW / 2, volBottom - h, bodyW, h);
      }

      /* entry zone band */
      if (ov && Number(ov.entryMin) > 0) {
        const a = yFor(Math.max(Number(ov.entryMin), Number(ov.entryMax)));
        const b = yFor(Math.min(Number(ov.entryMin), Number(ov.entryMax)));
        ctx.fillStyle = "rgba(34,211,238,0.10)";
        ctx.fillRect(left, a, right - left, Math.max(1, b - a));
      }

      /* candles */
      for (let i = 0; i < n; i++) {
        const c = candles[i];
        const up = c.close >= c.open;
        const color = up ? UP : DOWN;
        const cx = xFor(i);
        const wx = Math.round(cx) + 0.5;
        ctx.strokeStyle = color;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(wx, yFor(c.high));
        ctx.lineTo(wx, yFor(c.low));
        ctx.stroke();
        const yO = yFor(c.open);
        const yC = yFor(c.close);
        const bodyTop = Math.min(yO, yC);
        const bodyH = Math.max(1, Math.abs(yC - yO));
        ctx.fillStyle = color;
        ctx.fillRect(cx - bodyW / 2, bodyTop, bodyW, bodyH);
      }

      /* plan overlays */
      if (ov) {
        ctx.font = "10px 'Segoe UI', system-ui, sans-serif";
        ctx.textAlign = "left";
        ctx.textBaseline = "middle";
        const lines = [
          { key: "t2", color: UP, label: "T2" },
          { key: "t1", color: UP, label: "T1" },
          { key: "stop", color: DOWN, label: "SL" },
        ];
        const labeled = [];
        for (const ln of lines) {
          const v = Number(ov[ln.key]);
          if (!Number.isFinite(v) || v <= 0) continue;
          const y = Math.round(yFor(v)) + 0.5;
          ctx.save();
          ctx.setLineDash([5, 4]);
          ctx.strokeStyle = ln.color;
          ctx.globalAlpha = 0.85;
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(left, y);
          ctx.lineTo(right, y);
          ctx.stroke();
          ctx.restore();
          labeled.push({ ln, y });
        }
        if (ov.entryMin > 0) {
          const mid = (Number(ov.entryMin) + Number(ov.entryMax)) / 2;
          labeled.push({
            ln: { color: CYAN, label: "ENTRY", value: mid },
            y: yFor(mid),
            skipLine: true,
          });
        }
        for (const item of labeled) {
          const v = item.ln.value != null ? item.ln.value : Number(ov[item.ln.key]);
          const txt = `${item.ln.label} ${this.formatPrice(v)}`;
          const tw = ctx.measureText(txt).width + 10;
          let ly = item.y - 17;
          if (ly < top + 1) ly = item.y + 3;
          if (ly > priceBottom - 16) ly = item.y - 17;
          ctx.fillStyle = "rgba(8,11,17,0.82)";
          ctx.fillRect(left + 2, ly, tw, 15);
          ctx.fillStyle = item.ln.color;
          ctx.fillText(txt, left + 7, ly + 8);
        }
      }

      /* last price marker */
      const last = candles[n - 1];
      const lastY = yFor(last.close);
      const lastColor = last.close >= last.open ? UP : DOWN;
      ctx.save();
      ctx.strokeStyle = lastColor;
      ctx.globalAlpha = 0.55;
      ctx.setLineDash([2, 3]);
      ctx.beginPath();
      ctx.moveTo(left, lastY);
      ctx.lineTo(right, lastY);
      ctx.stroke();
      ctx.restore();
      const badgeH = 17;
      const by = clamp(lastY - badgeH / 2, top, bottom - badgeH);
      ctx.fillStyle = lastColor;
      ctx.fillRect(right + 1, by, Math.max(40, W - right - 2), badgeH);
      ctx.fillStyle = "#041016";
      ctx.font = "bold 10px 'Segoe UI', system-ui, sans-serif";
      ctx.textAlign = "left";
      ctx.fillText(this.formatPrice(last.close), right + 5, by + badgeH / 2 + 0.5);

      /* crosshair */
      if (this.hover) {
        const hx = Math.round(xFor(this.hover.idx)) + 0.5;
        ctx.save();
        ctx.strokeStyle = "rgba(148,163,184,0.45)";
        ctx.setLineDash([3, 3]);
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(hx, top);
        ctx.lineTo(hx, bottom);
        ctx.stroke();
        ctx.beginPath();
        ctx.moveTo(left, this.hover.y);
        ctx.lineTo(right, this.hover.y);
        ctx.stroke();
        ctx.restore();
        /* price tag for crosshair on right axis */
        const hoverPrice = yMin + ((priceBottom - this.hover.y) / (priceBottom - top)) * (yMax - yMin);
        ctx.fillStyle = "#1e293b";
        const tagW = Math.max(40, W - right - 2);
        const ty = clamp(this.hover.y - badgeH / 2, top, bottom - badgeH);
        ctx.fillRect(right + 1, ty, tagW, badgeH);
        ctx.fillStyle = "#cbd5e1";
        ctx.font = "10px 'Segoe UI', system-ui, sans-serif";
        ctx.fillText(this.formatPrice(hoverPrice), right + 5, ty + badgeH / 2 + 0.5);
      }
    }
  }

  window.CandleChart = CandleChart;
})();
