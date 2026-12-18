import React, { useCallback, useEffect, useMemo, useState } from "react";
import { getLatestScanAudit } from "../api";

export default function ScanAuditPanel({ boardSymbols = [] }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [filterMode, setFilterMode] = useState("all"); // all | board-only | off-board

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const d = await getLatestScanAudit();
      setData(d);
      setError(null);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
    const timer = window.setInterval(load, 20000);
    return () => window.clearInterval(timer);
  }, [load]);

  const boardSet = useMemo(
    () => new Set((boardSymbols || []).map((s) => String(s).toUpperCase())),
    [boardSymbols]
  );

  const rows = useMemo(() => {
    const list = (data?.rows ?? []).map((row) => ({
      ...row,
      on_board: boardSet.has(String(row.symbol ?? "").toUpperCase()),
    }));
    // Board rows sorted first, then off-board rows
    return list.sort((a, b) => {
      const aOn = a.on_board ? 0 : 1;
      const bOn = b.on_board ? 0 : 1;
      if (aOn !== bOn) return aOn - bOn;
      const aScore = a.setup_score ?? 0;
      const bScore = b.setup_score ?? 0;
      return bScore - aScore;
    });
  }, [data, boardSet]);

  const filtered = useMemo(() => {
    if (filterMode === "board-only") return rows.filter((r) => r.on_board);
    if (filterMode === "off-board") return rows.filter((r) => !r.on_board);
    return rows;
  }, [rows, filterMode]);

  const onBoardCount = rows.filter((r) => r.on_board).length;
  const offBoardCount = rows.filter((r) => !r.on_board).length;

  if (loading) {
    return (
      <section className="panel">
        <div className="panel-head">
          <div>
            <h2>Why not selected?</h2>
            <p>Per-symbol audit — why each symbol missed the Top-5 board</p>
          </div>
        </div>
        <div className="empty state">Loading audit…</div>
      </section>
    );
  }

  if (error) {
    return (
      <section className="panel">
        <div className="panel-head">
          <div>
            <h2>Why not selected?</h2>
            <p>Per-symbol audit — why each symbol missed the Top-5 board</p>
          </div>
        </div>
        <div className="banner banner-danger">Audit unavailable: {error}</div>
      </section>
    );
  }

  const summary = data.summary ?? {};
  const published = summary.published ?? 0;
  const universe = summary.universe ?? 0;
  const notes = Array.isArray(summary.notes)
    ? summary.notes
    : summary.notes
      ? [summary.notes]
      : [];

  return (
    <section className="panel">
      <div className="panel-head">
        <div>
          <h2>Why not selected?</h2>
          <p>
            Per-symbol audit — why each symbol missed the Top-5 board. Rows on the
            opportunity board appear first.
          </p>
        </div>
        <div className="segmented">
          <button
            className={filterMode === "all" ? "active" : ""}
            onClick={() => setFilterMode("all")}
          >
            All ({rows.length})
          </button>
          <button
            className={filterMode === "board-only" ? "active" : ""}
            onClick={() => setFilterMode("board-only")}
          >
            On the opportunity board ({onBoardCount})
          </button>
          <button
            className={filterMode === "off-board" ? "active" : ""}
            onClick={() => setFilterMode("off-board")}
          >
            Rejected ({offBoardCount})
          </button>
        </div>
      </div>

      {notes.length > 0 && (
        <div className="banner banner-warning">
          {notes.map((n, i) => (
            <div key={i} style={{ marginBottom: i > 0 ? 6 : 0 }}>
              {n}
            </div>
          ))}
        </div>
      )}

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Symbol</th>
              <th>Board</th>
              <th>Status</th>
              <th>Score</th>
              <th>Reason</th>
            </tr>
          </thead>
          <tbody>
            {filtered.length === 0 ? (
              <tr>
                <td colSpan={5} className="empty" style={{ padding: 16 }}>
                  No audit rows match this filter.
                </td>
              </tr>
            ) : (
              filtered.map((row) => {
                const onBoard = row.on_board;
                const reason =
                  row.final_reason ||
                  row.strategy_reason ||
                  row.news_reason ||
                  row.risk_reason ||
                  "Did not meet all gates";
                return (
                  <tr key={`${row.symbol}-${row.scan_id}`}>
                    <td>
                      <strong
                        style={{
                          color: onBoard ? "var(--green)" : "var(--muted)",
                          fontWeight: onBoard ? 700 : 400,
                        }}
                      >
                        {row.symbol?.replace("USDT", "")}
                      </strong>
                    </td>
                    <td>
                      <span
                        className={`pill ${onBoard ? "pill-ok" : "pill-danger"}`}
                        style={{ fontSize: 10, padding: "4px 8px" }}
                      >
                        {onBoard ? "● On board" : "○ Off board"}
                      </span>
                    </td>
                    <td style={{ color: "var(--muted)", fontSize: 10 }}>
                      {row.final_status ?? row.strategy_status ?? "—"}
                    </td>
                    <td style={{ color: "var(--muted)", fontSize: 10 }}>
                      {Number(row.setup_score ?? 0).toFixed(0)}
                    </td>
                    <td style={{ color: "var(--muted)", fontSize: 10, maxWidth: 260, overflow: "hidden", textOverflow: "ellipsis" }}>
                      {reason}
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      <div style={{ marginTop: 10, fontSize: 10, color: "var(--muted)" }}>
        Published {published} of {universe} scanned symbols. Board rows are sorted first.
        A symbol can be on the opportunity board even when the audit shows a rejection
        reason — this happens when the radar re-publishes a locked idea whose scan gate
        later rejected it, or when a strict gate rejects but the lock still holds.
      </div>
    </section>
  );
}
