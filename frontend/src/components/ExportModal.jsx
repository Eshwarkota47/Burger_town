import { useEffect, useState } from "react";
import { downloadExport } from "../api.js";

const LINE_COLS = [
  { id: "bill", label: "BillNo" },
  { id: "outlet", label: "Outlet" },
  { id: "ts", label: "Order Datetime" },
  { id: "day", label: "Date" },
  { id: "hour", label: "Hour" },
  { id: "grp", label: "Category" },
  { id: "item", label: "Item" },
  { id: "order_type", label: "Order Type" },
  { id: "settlement", label: "Settlement" },
  { id: "price", label: "Price" },
  { id: "qty", label: "Quantity" },
  { id: "revenue", label: "Revenue" },
];
const DEFAULT_LINE_COLS = ["bill", "outlet", "ts", "grp", "item", "order_type", "settlement", "price", "qty", "revenue"];

const ORDER_COLS = [
  { id: "bill", label: "BillNo" },
  { id: "outlet", label: "Outlet" },
  { id: "ts", label: "Order Datetime" },
  { id: "day", label: "Date" },
  { id: "hour", label: "Hour" },
  { id: "order_type", label: "Order Type" },
  { id: "settlement", label: "Settlement" },
  { id: "line_items", label: "Line Items" },
  { id: "total_units", label: "Total Units" },
  { id: "order_revenue", label: "Order Revenue" },
  { id: "items_summary", label: "Items Summary" },
];
const DEFAULT_ORDER_COLS = ["bill", "outlet", "ts", "order_type", "settlement", "line_items", "total_units", "order_revenue", "items_summary"];

const SCOPES = [
  { id: "lines", title: "Line Items", desc: "Every matching item row with price, quantity, and revenue." },
  { id: "orders", title: "Order Summary", desc: "Grouped per BillNo with basket size, order total, and item list." },
  { id: "summary", title: "Analytics Report", desc: "KPIs plus outlet, category, hour, day-of-week, and top item tables." },
];

const FORMATS = [
  { id: "csv", title: "CSV (.csv)", desc: "Streamed flat file for spreadsheets & BI" },
  { id: "xlsx", title: "Excel (.xlsx)", desc: "Workbook with metadata & formatted sheets" },
  { id: "json", title: "JSON (.json)", desc: "Structured payload for scripts & APIs" },
];

export default function ExportModal({ open, onClose, queryString, grain, kpis, userRole }) {
  const [scope, setScope] = useState("lines");
  const [format, setFormat] = useState("csv");
  const [lineCols, setLineCols] = useState(DEFAULT_LINE_COLS);
  const [orderCols, setOrderCols] = useState(DEFAULT_ORDER_COLS);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [doneMsg, setDoneMsg] = useState("");

  useEffect(() => {
    if (!open) return;
    setError("");
    setDoneMsg("");
    const onKey = (e) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  const canExport = userRole === "admin" || userRole === "analyst";
  const activeRegistry = scope === "orders" ? ORDER_COLS : LINE_COLS;
  const activeSelected = scope === "orders" ? orderCols : lineCols;
  const setActiveSelected = scope === "orders" ? setOrderCols : setLineCols;

  const toggleCol = (id) => {
    setActiveSelected((prev) => {
      if (prev.includes(id)) {
        return prev.length > 1 ? prev.filter((c) => c !== id) : prev;
      }
      return [...prev, id];
    });
  };

  const handleDownload = async () => {
    if (!canExport) return;
    setError("");
    setDoneMsg("");
    setBusy(true);
    try {
      const p = new URLSearchParams(queryString);
      p.set("scope", scope);
      p.set("format", format);
      p.set("grain", grain);
      if (scope !== "summary") {
        p.set("columns", activeSelected.join(","));
      }
      const filename = await downloadExport(p.toString(), `burger_town_${scope}.${format}`);
      setDoneMsg(`Downloaded ${filename}`);
    } catch (err) {
      setError(err.message || "Export failed.");
    } finally {
      setBusy(false);
    }
  };

  const num = (n) => new Intl.NumberFormat("en-IN").format(Math.round(n || 0));

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="export-modal-title"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-head">
          <div>
            <span className="section-kicker">FILTERED DATA EXPORT</span>
            <h2 id="export-modal-title">Export your slice</h2>
          </div>
          <button type="button" className="btn ghost icon-btn" aria-label="Close export dialog" onClick={onClose}>×</button>
        </div>

        <p className="modal-sub">
          Current filters match <strong>{num(kpis?.orders)} orders</strong> ({num(kpis?.records)} line items).
        </p>

        {!canExport && (
          <p role="alert" className="err">
            Your account has the <strong>viewer</strong> role. Data exports require an <strong>Analyst</strong> or <strong>Admin</strong> role.
          </p>
        )}

        <div className="modal-section">
          <span className="modal-label">1. CHOOSE EXPORT SCOPE</span>
          <div className="option-cards">
            {SCOPES.map((s) => (
              <button
                key={s.id}
                type="button"
                className={scope === s.id ? "opt-card on" : "opt-card"}
                onClick={() => setScope(s.id)}
              >
                <strong>{s.title}</strong>
                <small>{s.desc}</small>
              </button>
            ))}
          </div>
        </div>

        <div className="modal-section">
          <span className="modal-label">2. CHOOSE FILE FORMAT</span>
          <div className="option-cards">
            {FORMATS.map((f) => (
              <button
                key={f.id}
                type="button"
                className={format === f.id ? "opt-card on" : "opt-card"}
                onClick={() => setFormat(f.id)}
              >
                <strong>{f.title}</strong>
                <small>{f.desc}</small>
              </button>
            ))}
          </div>
          {format === "xlsx" && scope === "lines" && (kpis?.records || 0) > 75000 && (
            <p className="hint-note">
              Large slice ({num(kpis.records)} rows): Excel generation takes ~10–15 seconds. CSV streams almost instantly.
            </p>
          )}
        </div>

        {scope !== "summary" && (
          <div className="modal-section">
            <div className="col-head">
              <span className="modal-label">3. COLUMNS ({activeSelected.length}/{activeRegistry.length})</span>
              <div className="col-tools">
                <button type="button" className="chip" onClick={() => setActiveSelected(activeRegistry.map((c) => c.id))}>All</button>
                <button type="button" className="chip" onClick={() => setActiveSelected(scope === "orders" ? DEFAULT_ORDER_COLS : DEFAULT_LINE_COLS)}>Default</button>
              </div>
            </div>
            <div className="col-grid">
              {activeRegistry.map((col) => {
                const on = activeSelected.includes(col.id);
                return (
                  <button
                    key={col.id}
                    type="button"
                    aria-pressed={on}
                    className={on ? "chip on" : "chip"}
                    onClick={() => toggleCol(col.id)}
                  >
                    {col.label}
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {error && <p role="alert" className="err">{error}</p>}
        {doneMsg && <p className="ok-msg">{doneMsg}</p>}

        <div className="modal-foot">
          <button type="button" className="btn ghost" onClick={onClose}>Close</button>
          <button
            type="button"
            className="btn export-btn"
            disabled={busy || !canExport || (kpis?.records || 0) === 0}
            onClick={handleDownload}
          >
            {busy ? "Preparing file..." : `Download ${format.toUpperCase()}`}
          </button>
        </div>
      </div>
    </div>
  );
}
