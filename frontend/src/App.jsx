import { useEffect, useMemo, useState } from "react";
import { ResponsiveContainer, LineChart, Line, BarChart, Bar, PieChart, Pie, Cell, XAxis, YAxis, Tooltip, CartesianGrid, Legend } from "recharts";

const COLORS = ["#ec5942", "#f0bf3d", "#36714b", "#81543a", "#91a55b", "#e68d3c", "#547b82"];
const inr = (n) => "₹" + new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 }).format(n || 0);
const short = (n) => (n >= 1e7 ? (n / 1e7).toFixed(2) + " cr" : n >= 1e5 ? (n / 1e5).toFixed(1) + " L" : n >= 1e3 ? (n / 1e3).toFixed(0) + "k" : n);
const num = (n) => new Intl.NumberFormat("en-IN").format(Math.round(n || 0));
const axisTick = { fill: "#748276", fontSize: 11 };
const tooltipStyle = { background: "#fffdf5", border: "1px solid #e8e4d4", borderRadius: 12, boxShadow: "0 8px 24px #204a3018" };

function Chips({ label, options, value, onChange }) {
  const toggle = (o) => onChange(value.includes(o) ? value.filter((v) => v !== o) : [...value, o]);
  return (
    <fieldset className="chips"><legend>{label}</legend>
      {options.map((o) => (
        <button key={o} type="button" aria-pressed={value.includes(o)} className={value.includes(o) ? "chip on" : "chip"} onClick={() => toggle(o)}>{o}</button>
      ))}
    </fieldset>
  );
}
const Card = ({ title, children, wide }) => <section className={wide ? "card wide" : "card"}><h2>{title}</h2><div className="plot">{children}</div></section>;
const Kpi = ({ label, value, sub }) => <div className="kpi"><span>{label}</span><strong>{value}</strong>{sub && <em>{sub}</em>}</div>;

export default function App() {
  const [meta, setMeta] = useState(null);
  const [f, setF] = useState({ start: "", end: "", outlet: [], grp: [], order_type: [], settlement: [] });
  const [grain, setGrain] = useState("month");
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => { fetch("/api/meta").then((r) => r.json()).then((m) => { setMeta(m); setF((p) => ({ ...p, start: m.min_date, end: m.max_date })); }).catch(() => setErr("Could not reach the API.")); }, []);

  const qs = useMemo(() => {
    const p = new URLSearchParams();
    ["start", "end"].forEach((k) => f[k] && p.set(k, f[k]));
    ["outlet", "grp", "order_type", "settlement"].forEach((k) => f[k].length && p.set(k, [...f[k]].sort().join(",")));
    return p.toString();
  }, [f]);

  useEffect(() => {
    if (!meta) return;
    const ctl = new AbortController(); setBusy(true);
    const t = setTimeout(() => fetch(`/api/dashboard?${qs}&grain=${grain}`, { signal: ctl.signal }).then((r) => r.json()).then((d) => { setData(d); setErr(""); setBusy(false); }).catch((e) => { if (e.name !== "AbortError") { setErr("Failed to load data."); setBusy(false); } }), 150);
    return () => { clearTimeout(t); ctl.abort(); };
  }, [qs, grain, meta]);

  const set = (k) => (v) => setF((p) => ({ ...p, [k]: v }));
  const reset = () => meta && setF({ start: meta.min_date, end: meta.max_date, outlet: [], grp: [], order_type: [], settlement: [] });
  const k = data?.kpis;
  const tip = { formatter: (v, n) => (n === "revenue" ? inr(v) : num(v)) };

  return (
    <main>
      <header className="topbar">
        <a className="brand" href="#overview" aria-label="Burger Town dashboard home">
          <span className="brand-mark" aria-hidden="true"><i /><i /><i /></span>
          <span className="brand-copy"><strong>Burger Town</strong><small>FRESH FOOD · FRESH NUMBERS</small></span>
        </a>
        <nav className="topnav" aria-label="Dashboard navigation"><a href="#overview">Overview</a><a href="#reports">Reports</a></nav>
        <a className="btn export-btn" href={`/api/export.csv?${qs}`}><span aria-hidden="true">↓</span> Export data</a>
      </header>
      <section className="hero" id="overview">
        <div className="hero-copy">
          <span className="eyebrow"><span className="eyebrow-dot" /> YOUR DAILY DASHBOARD</span>
          <h1>Fresh numbers.<br /><span>Big flavor.</span></h1>
          <p>A little more insight in every bite. Get the freshest view of your restaurant performance.</p>
        </div>
        <div className="hero-art" aria-hidden="true">
          <span className="hero-sun" />
          <span className="hero-leaf leaf-one" />
          <span className="hero-leaf leaf-two" />
          <span className="hero-tomato"><i /><i /></span>
          <span className="hero-sticker">MADE<br />FRESH<br /><b>DAILY</b></span>
          <span className="hero-squiggle">✳</span>
        </div>
        <div className="hero-foot"><span>BURGER TOWN <b>·</b> SALES OVERVIEW</span><span>{meta ? `${num(meta.total_records)} line items in the kitchen` : "Getting things ready..."}</span></div>
      </section>
      {err && <p role="alert" className="err">{err}</p>}
      {meta && (
        <section className="filters" aria-label="Dashboard filters">
          <div className="filter-heading">
            <div><span className="section-kicker">MAKE IT YOURS</span><h2>Find your flavor</h2></div>
            <button className="btn ghost" onClick={reset}>Reset filters <span aria-hidden="true">↺</span></button>
          </div>
          <div className="dates">
            <label>FROM<input type="date" min={meta.min_date} max={f.end || meta.max_date} value={f.start} onChange={(e) => set("start")(e.target.value)} /></label>
            <span className="date-divider" aria-hidden="true">to</span>
            <label>TO<input type="date" min={f.start || meta.min_date} max={meta.max_date} value={f.end} onChange={(e) => set("end")(e.target.value)} /></label>
          </div>
          <Chips label="Outlet" options={meta.outlet} value={f.outlet} onChange={set("outlet")} />
          <Chips label="Category" options={meta.grp} value={f.grp} onChange={set("grp")} />
          <Chips label="Order type" options={meta.order_type} value={f.order_type} onChange={set("order_type")} />
          <Chips label="Settlement" options={meta.settlement} value={f.settlement} onChange={set("settlement")} />
        </section>
      )}
      {k && (
        <section className="dashboard" id="reports" aria-label="Sales reports">
          <div className="section-heading">
            <div><span className="section-kicker">THE GOOD STUFF</span><h2>Your business, at a glance</h2></div>
            <span className={busy ? "live-status updating" : "live-status"}><i />{busy ? "Refreshing" : "Up to date"}</span>
          </div>
          <div className={busy ? "grid busy" : "grid"}>
          <div className="kpis">
            <Kpi label="Total revenue" value={inr(k.revenue)} sub="Across selected dates" />
            <Kpi label="Orders served" value={num(k.orders)} sub={`${num(k.records)} line items`} />
            <Kpi label="Average order" value={inr(k.aov)} sub="Per order" />
            <Kpi label="Items per order" value={k.items_per_order.toFixed(2)} sub={`${num(k.units)} units sold`} />
          </div>
          <Card wide title={`Revenue trend (${grain === "month" ? "monthly" : "daily"})`}>
            <div className="seg" aria-label="Revenue trend interval">{["month", "day"].map((g) => <button type="button" key={g} aria-pressed={grain === g} className={grain === g ? "on" : ""} onClick={() => setGrain(g)}>{g === "month" ? "Monthly" : "Daily"}</button>)}</div>
            <ResponsiveContainer><LineChart data={data.trend} margin={{ top: 16, right: 12, bottom: 4, left: 4 }}><CartesianGrid stroke="#e9ede3" vertical={false} /><XAxis dataKey="name" minTickGap={30} tick={axisTick} axisLine={false} tickLine={false} /><YAxis tickFormatter={short} width={60} tick={axisTick} axisLine={false} tickLine={false} /><Tooltip {...tip} contentStyle={tooltipStyle} /><Line type="monotone" dataKey="revenue" stroke="#ed5b43" dot={false} strokeWidth={3} activeDot={{ r: 5, fill: "#ed5b43", stroke: "#fffdf5", strokeWidth: 3 }} /></LineChart></ResponsiveContainer>
          </Card>
          <Card title="Revenue by outlet"><ResponsiveContainer><BarChart data={data.by_outlet} margin={{ top: 16, right: 8, bottom: 20, left: 4 }}><CartesianGrid stroke="#e9ede3" vertical={false} /><XAxis dataKey="name" interval={0} angle={-30} textAnchor="end" height={58} tick={{ ...axisTick, fontSize: 11 }} axisLine={false} tickLine={false} /><YAxis tickFormatter={short} width={60} tick={axisTick} axisLine={false} tickLine={false} /><Tooltip {...tip} contentStyle={tooltipStyle} /><Bar dataKey="revenue" fill="#f1c342" radius={[7, 7, 0, 0]} maxBarSize={54} /></BarChart></ResponsiveContainer></Card>
          <Card title="Revenue by category"><ResponsiveContainer><PieChart><Pie data={data.by_group} dataKey="revenue" nameKey="name" innerRadius="48%" outerRadius="76%" paddingAngle={3} stroke="#fffdf5" strokeWidth={3}>{data.by_group.map((_, i) => <Cell key={i} fill={COLORS[i % COLORS.length]} />)}</Pie><Tooltip {...tip} contentStyle={tooltipStyle} /><Legend wrapperStyle={{ fontSize: 12, color: "#657268" }} /></PieChart></ResponsiveContainer></Card>
          <Card title="Orders by hour of day"><ResponsiveContainer><BarChart data={data.by_hour} margin={{ top: 16, right: 8, bottom: 4, left: 4 }}><CartesianGrid stroke="#e9ede3" vertical={false} /><XAxis dataKey="name" tick={axisTick} axisLine={false} tickLine={false} /><YAxis width={50} tick={axisTick} axisLine={false} tickLine={false} /><Tooltip {...tip} contentStyle={tooltipStyle} /><Bar dataKey="orders" fill="#39764e" radius={[7, 7, 0, 0]} maxBarSize={34} /></BarChart></ResponsiveContainer></Card>
          <Card title="Order type share"><ResponsiveContainer><PieChart><Pie data={data.by_order_type} dataKey="orders" nameKey="name" outerRadius="72%" label={(e) => e.name} stroke="#fffdf5" strokeWidth={3}>{data.by_order_type.map((_, i) => <Cell key={i} fill={COLORS[i % COLORS.length]} />)}</Pie><Tooltip {...tip} contentStyle={tooltipStyle} /></PieChart></ResponsiveContainer></Card>
          <Card wide title="Top 10 items by revenue"><ResponsiveContainer><BarChart data={data.top_items} layout="vertical" margin={{ top: 12, right: 14, bottom: 4, left: 40 }}><CartesianGrid stroke="#e9ede3" horizontal={false} /><XAxis type="number" tickFormatter={short} tick={axisTick} axisLine={false} tickLine={false} /><YAxis type="category" dataKey="name" width={170} tick={axisTick} axisLine={false} tickLine={false} /><Tooltip {...tip} contentStyle={tooltipStyle} /><Bar dataKey="revenue" fill="#ec5942" radius={[0, 7, 7, 0]} maxBarSize={24} /></BarChart></ResponsiveContainer></Card>
          <Card title="Revenue by settlement"><ResponsiveContainer><BarChart data={data.by_settlement} margin={{ top: 16, right: 8, bottom: 4, left: 4 }}><CartesianGrid stroke="#e9ede3" vertical={false} /><XAxis dataKey="name" interval={0} tick={axisTick} axisLine={false} tickLine={false} /><YAxis tickFormatter={short} width={60} tick={axisTick} axisLine={false} tickLine={false} /><Tooltip {...tip} contentStyle={tooltipStyle} /><Bar dataKey="revenue" fill="#547b82" radius={[7, 7, 0, 0]} maxBarSize={54} /></BarChart></ResponsiveContainer></Card>
          </div>
        </section>
      )}
      {k && k.orders === 0 && <p className="empty">No orders match these filters. Widen the date range or clear a filter.</p>}
    </main>
  );
}
