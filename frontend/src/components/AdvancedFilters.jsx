import { useMemo, useState } from "react";

const DOW_OPTIONS = [
  { id: 0, label: "Mon" },
  { id: 1, label: "Tue" },
  { id: 2, label: "Wed" },
  { id: 3, label: "Thu" },
  { id: 4, label: "Fri" },
  { id: 5, label: "Sat" },
  { id: 6, label: "Sun" },
];

const DAYPARTS = [
  { label: "All hours", start: "", end: "" },
  { label: "Lunch (11–15)", start: "11", end: "15" },
  { label: "Snacks (15–18)", start: "15", end: "18" },
  { label: "Dinner (18–23)", start: "18", end: "23" },
];

function shiftDate(isoDate, deltaDays, minBound) {
  const [y, m, d] = isoDate.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d + deltaDays));
  const shifted = dt.toISOString().slice(0, 10);
  return minBound && shifted < minBound ? minBound : shifted;
}

function Chips({ label, options, value, onChange }) {
  const toggle = (o) => onChange(value.includes(o) ? value.filter((v) => v !== o) : [...value, o]);
  return (
    <fieldset className="chips">
      <legend>{label}</legend>
      {options.map((o) => (
        <button
          key={o}
          type="button"
          aria-pressed={value.includes(o)}
          className={value.includes(o) ? "chip on" : "chip"}
          onClick={() => toggle(o)}
        >
          {o}
        </button>
      ))}
    </fieldset>
  );
}

export default function AdvancedFilters({
  meta,
  filters,
  setFilters,
  onReset,
  presets,
  onSavePreset,
  onDeletePreset,
}) {
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [itemSearch, setItemSearch] = useState("");
  const [savingPreset, setSavingPreset] = useState(false);
  const [presetName, setPresetName] = useState("");
  const [presetBusy, setPresetBusy] = useState(false);

  const set = (k) => (v) => setFilters((p) => ({ ...p, [k]: v }));

  const hours = useMemo(() => {
    const out = [];
    for (let h = meta.min_hour; h <= meta.max_hour; h++) out.push(h);
    return out;
  }, [meta.min_hour, meta.max_hour]);

  const filteredItems = useMemo(() => {
    const needle = itemSearch.trim().toLowerCase();
    if (!needle) return meta.item;
    return meta.item.filter((it) => it.toLowerCase().includes(needle));
  }, [meta.item, itemSearch]);

  const advancedCount = useMemo(() => {
    let n = 0;
    if (filters.q.trim()) n++;
    if (filters.dow.length) n++;
    if (filters.hour_start !== "" || filters.hour_end !== "") n++;
    if (filters.item.length) n++;
    if (filters.min_price !== "" || filters.max_price !== "") n++;
    if (filters.min_qty !== "" || filters.max_qty !== "") n++;
    if (filters.min_order_total !== "" || filters.max_order_total !== "") n++;
    if (filters.exclude_free) n++;
    return n;
  }, [filters]);

  const applyDatePreset = (days) => {
    if (days === "all") {
      setFilters((p) => ({ ...p, start: meta.min_date, end: meta.max_date }));
      return;
    }
    if (days === "latest_month") {
      const [y, m] = meta.max_date.split("-").map(Number);
      // Use previous full calendar month when max_date is mid-month
      const dt = new Date(Date.UTC(y, m - 2, 1));
      const endDt = new Date(Date.UTC(y, m - 1, 0));
      setFilters((p) => ({
        ...p,
        start: dt.toISOString().slice(0, 10),
        end: endDt.toISOString().slice(0, 10),
      }));
      return;
    }
    setFilters((p) => ({
      ...p,
      start: shiftDate(meta.max_date, -(days - 1), meta.min_date),
      end: meta.max_date,
    }));
  };

  const toggleDow = (id) => {
    setFilters((p) => ({
      ...p,
      dow: p.dow.includes(id) ? p.dow.filter((d) => d !== id) : [...p.dow, id],
    }));
  };

  const toggleItem = (name) => {
    setFilters((p) => ({
      ...p,
      item: p.item.includes(name) ? p.item.filter((x) => x !== name) : [...p.item, name],
    }));
  };

  const handleSavePreset = async (e) => {
    e.preventDefault();
    if (!presetName.trim()) return;
    setPresetBusy(true);
    try {
      await onSavePreset(presetName.trim(), filters);
      setPresetName("");
      setSavingPreset(false);
    } finally {
      setPresetBusy(false);
    }
  };

  const activeTags = useMemo(() => {
    const tags = [];
    if (filters.q.trim()) tags.push({ label: `Search: "${filters.q.trim()}"`, clear: () => set("q")("") });
    if (filters.dow.length) {
      const names = [...filters.dow].sort((a, b) => a - b).map((d) => DOW_OPTIONS[d]?.label).join(", ");
      tags.push({ label: `Days: ${names}`, clear: () => set("dow")([]) });
    }
    if (filters.hour_start !== "" || filters.hour_end !== "") {
      tags.push({
        label: `Hours: ${filters.hour_start || meta.min_hour}:00–${filters.hour_end || meta.max_hour}:59`,
        clear: () => setFilters((p) => ({ ...p, hour_start: "", hour_end: "" })),
      });
    }
    if (filters.item.length) {
      tags.push({ label: `${filters.item.length} item(s) selected`, clear: () => set("item")([]) });
    }
    if (filters.min_price !== "" || filters.max_price !== "") {
      tags.push({
        label: `Price: ₹${filters.min_price || 0}–₹${filters.max_price || meta.max_price}`,
        clear: () => setFilters((p) => ({ ...p, min_price: "", max_price: "" })),
      });
    }
    if (filters.min_qty !== "" || filters.max_qty !== "") {
      tags.push({
        label: `Qty: ${filters.min_qty || 1}–${filters.max_qty || meta.max_qty}`,
        clear: () => setFilters((p) => ({ ...p, min_qty: "", max_qty: "" })),
      });
    }
    if (filters.min_order_total !== "" || filters.max_order_total !== "") {
      tags.push({
        label: `Order total: ₹${filters.min_order_total || 0}–${filters.max_order_total ? "₹" + filters.max_order_total : "∞"}`,
        clear: () => setFilters((p) => ({ ...p, min_order_total: "", max_order_total: "" })),
      });
    }
    if (filters.exclude_free) {
      tags.push({ label: "Paid items only (> ₹0)", clear: () => set("exclude_free")(false) });
    }
    return tags;
  }, [filters, meta]);

  return (
    <section className="filters" aria-label="Dashboard filters">
      <div className="filter-heading">
        <div>
          <span className="section-kicker">MAKE IT YOURS</span>
          <h2>Find your flavor</h2>
        </div>
        <div className="filter-actions">
          <button
            type="button"
            className={showAdvanced ? "btn ghost active-toggle" : "btn ghost"}
            aria-expanded={showAdvanced}
            onClick={() => setShowAdvanced((v) => !v)}
          >
            Advanced filters {advancedCount > 0 && <span className="badge">{advancedCount}</span>}
          </button>
          <button
            type="button"
            className="btn ghost"
            onClick={() => setSavingPreset((v) => !v)}
          >
            Save view
          </button>
          <button type="button" className="btn ghost" onClick={onReset}>
            Reset <span aria-hidden="true">↺</span>
          </button>
        </div>
      </div>

      {savingPreset && (
        <form className="preset-form" onSubmit={handleSavePreset}>
          <input
            type="text"
            maxLength={60}
            placeholder="Name this filter view (e.g. Weekend Delivery Combos)"
            value={presetName}
            onChange={(e) => setPresetName(e.target.value)}
            required
          />
          <button type="submit" className="btn" disabled={presetBusy}>
            {presetBusy ? "Saving..." : "Save preset"}
          </button>
          <button type="button" className="btn ghost" onClick={() => setSavingPreset(false)}>
            Cancel
          </button>
        </form>
      )}

      {presets.length > 0 && (
        <div className="preset-bar">
          <span className="preset-label">SAVED VIEWS</span>
          <div className="preset-list">
            {presets.map((pr) => (
              <span key={pr.id} className="preset-pill">
                <button type="button" className="preset-load" onClick={() => setFilters((p) => ({ ...p, ...pr.filters }))}>
                  {pr.name}
                </button>
                <button
                  type="button"
                  className="preset-del"
                  aria-label={`Delete saved view ${pr.name}`}
                  onClick={() => onDeletePreset(pr.id)}
                >
                  ×
                </button>
              </span>
            ))}
          </div>
        </div>
      )}

      <div className="dates-row">
        <div className="dates">
          <label>
            FROM
            <input
              type="date"
              min={meta.min_date}
              max={filters.end || meta.max_date}
              value={filters.start}
              onChange={(e) => set("start")(e.target.value)}
            />
          </label>
          <span className="date-divider" aria-hidden="true">to</span>
          <label>
            TO
            <input
              type="date"
              min={filters.start || meta.min_date}
              max={meta.max_date}
              value={filters.end}
              onChange={(e) => set("end")(e.target.value)}
            />
          </label>
        </div>

        <div className="date-presets" role="group" aria-label="Quick date presets">
          <button type="button" className="chip" onClick={() => applyDatePreset(7)}>Last 7d</button>
          <button type="button" className="chip" onClick={() => applyDatePreset(30)}>Last 30d</button>
          <button type="button" className="chip" onClick={() => applyDatePreset(90)}>Last 90d</button>
          <button type="button" className="chip" onClick={() => applyDatePreset("latest_month")}>Last full month</button>
          <button type="button" className="chip" onClick={() => applyDatePreset("all")}>All time</button>
        </div>
      </div>

      <Chips label="Outlet" options={meta.outlet} value={filters.outlet} onChange={set("outlet")} />
      <Chips label="Category" options={meta.grp} value={filters.grp} onChange={set("grp")} />
      <Chips label="Order type" options={meta.order_type} value={filters.order_type} onChange={set("order_type")} />
      <Chips label="Settlement" options={meta.settlement} value={filters.settlement} onChange={set("settlement")} />

      {showAdvanced && (
        <div className="adv-panel">
          <div className="adv-grid">
            <label className="adv-field">
              <span>SEARCH ITEM, CATEGORY OR BILL #</span>
              <input
                type="search"
                placeholder="e.g. Double Chicken, Combos, 105432..."
                value={filters.q}
                onChange={(e) => set("q")(e.target.value)}
              />
            </label>

            <div className="adv-field">
              <span>HOUR OF DAY &amp; DAYPARTS</span>
              <div className="adv-inline">
                <select
                  aria-label="Start hour"
                  value={filters.hour_start}
                  onChange={(e) => set("hour_start")(e.target.value)}
                >
                  <option value="">From ({meta.min_hour}:00)</option>
                  {hours.map((h) => (
                    <option key={h} value={String(h)}>{String(h).padStart(2, "0")}:00</option>
                  ))}
                </select>
                <span className="adv-sep">to</span>
                <select
                  aria-label="End hour"
                  value={filters.hour_end}
                  onChange={(e) => set("hour_end")(e.target.value)}
                >
                  <option value="">To ({meta.max_hour}:59)</option>
                  {hours.map((h) => (
                    <option key={h} value={String(h)}>{String(h).padStart(2, "0")}:59</option>
                  ))}
                </select>
              </div>
              <div className="mini-chips">
                {DAYPARTS.map((dp) => {
                  const active = filters.hour_start === dp.start && filters.hour_end === dp.end;
                  return (
                    <button
                      key={dp.label}
                      type="button"
                      className={active && dp.start ? "chip on" : "chip"}
                      onClick={() => setFilters((p) => ({ ...p, hour_start: dp.start, hour_end: dp.end }))}
                    >
                      {dp.label}
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="adv-field">
              <span>DAY OF WEEK</span>
              <div className="mini-chips">
                {DOW_OPTIONS.map((d) => (
                  <button
                    key={d.id}
                    type="button"
                    aria-pressed={filters.dow.includes(d.id)}
                    className={filters.dow.includes(d.id) ? "chip on" : "chip"}
                    onClick={() => toggleDow(d.id)}
                  >
                    {d.label}
                  </button>
                ))}
                <button type="button" className="chip" onClick={() => set("dow")([0, 1, 2, 3, 4])}>Weekdays</button>
                <button type="button" className="chip" onClick={() => set("dow")([5, 6])}>Weekends</button>
              </div>
            </div>

            <div className="adv-field">
              <span>ITEM PRICE RANGE (₹)</span>
              <div className="adv-inline">
                <input
                  type="number"
                  min="0"
                  placeholder={`Min (${meta.min_price})`}
                  value={filters.min_price}
                  onChange={(e) => set("min_price")(e.target.value)}
                />
                <span className="adv-sep">–</span>
                <input
                  type="number"
                  min="0"
                  placeholder={`Max (${meta.max_price})`}
                  value={filters.max_price}
                  onChange={(e) => set("max_price")(e.target.value)}
                />
              </div>
              <label className="check-inline">
                <input
                  type="checkbox"
                  checked={filters.exclude_free}
                  onChange={(e) => set("exclude_free")(e.target.checked)}
                />
                Exclude free ₹0 dips/extras
              </label>
            </div>

            <div className="adv-field">
              <span>LINE QUANTITY (UNITS)</span>
              <div className="adv-inline">
                <input
                  type="number"
                  min="1"
                  max={meta.max_qty}
                  placeholder={`Min (${meta.min_qty})`}
                  value={filters.min_qty}
                  onChange={(e) => set("min_qty")(e.target.value)}
                />
                <span className="adv-sep">–</span>
                <input
                  type="number"
                  min="1"
                  max={meta.max_qty}
                  placeholder={`Max (${meta.max_qty})`}
                  value={filters.max_qty}
                  onChange={(e) => set("max_qty")(e.target.value)}
                />
              </div>
            </div>

            <div className="adv-field">
              <span>ORDER TOTAL VALUE (₹)</span>
              <div className="adv-inline">
                <input
                  type="number"
                  min="0"
                  placeholder="Min order ₹"
                  value={filters.min_order_total}
                  onChange={(e) => set("min_order_total")(e.target.value)}
                />
                <span className="adv-sep">–</span>
                <input
                  type="number"
                  min="0"
                  placeholder="Max order ₹"
                  value={filters.max_order_total}
                  onChange={(e) => set("max_order_total")(e.target.value)}
                />
              </div>
            </div>
          </div>

          <div className="item-picker">
            <div className="item-picker-head">
              <span>SPECIFIC MENU ITEMS ({filters.item.length} SELECTED OF {meta.item.length})</span>
              <div className="item-picker-tools">
                <input
                  type="search"
                  placeholder="Filter menu items..."
                  value={itemSearch}
                  onChange={(e) => setItemSearch(e.target.value)}
                />
                {filters.item.length > 0 && (
                  <button type="button" className="chip" onClick={() => set("item")([])}>Clear items</button>
                )}
              </div>
            </div>
            <div className="item-grid">
              {filteredItems.map((it) => {
                const on = filters.item.includes(it);
                return (
                  <button
                    key={it}
                    type="button"
                    aria-pressed={on}
                    className={on ? "chip on" : "chip"}
                    onClick={() => toggleItem(it)}
                  >
                    {it}
                  </button>
                );
              })}
            </div>
          </div>
        </div>
      )}

      {activeTags.length > 0 && (
        <div className="active-tags" aria-label="Active advanced filters">
          <span>ACTIVE:</span>
          {activeTags.map((t) => (
            <button key={t.label} type="button" className="active-tag" onClick={t.clear}>
              {t.label} <span aria-hidden="true">×</span>
            </button>
          ))}
        </div>
      )}
    </section>
  );
}
