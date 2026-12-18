import { Suspense, lazy, memo, useCallback, useEffect, useMemo, useState } from "react";
import {
  ResponsiveContainer,
  LineChart,
  Line,
  BarChart,
  Bar,
  PieChart,
  Pie,
  Cell,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
  Legend,
} from "recharts";
import {
  apiFetch,
  apiJson,
  clearClientCache,
  getCachedDashboard,
  getCachedMeta,
  setAuthToken,
  setCachedDashboard,
  setCachedMeta,
} from "./api.js";
import AdvancedFilters from "./components/AdvancedFilters.jsx";

const AuthGate = lazy(() => import("./components/AuthGate.jsx"));
const ExportModal = lazy(() => import("./components/ExportModal.jsx"));
const UsersModal = lazy(() => import("./components/UsersModal.jsx"));

const COLORS = ["#ec5942", "#f0bf3d", "#36714b", "#81543a", "#91a55b", "#e68d3c", "#547b82"];
const inr = (n) => "₹" + new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 }).format(n || 0);
const short = (n) => (n >= 1e7 ? (n / 1e7).toFixed(2) + " cr" : n >= 1e5 ? (n / 1e5).toFixed(1) + " L" : n >= 1e3 ? (n / 1e3).toFixed(0) + "k" : n);
const num = (n) => new Intl.NumberFormat("en-IN").format(Math.round(n || 0));
const axisTick = { fill: "#748276", fontSize: 11 };
const tooltipStyle = { background: "#fffdf5", border: "1px solid #e8e4d4", borderRadius: 12, boxShadow: "0 8px 24px #204a3018" };
const tip = { formatter: (v, n) => (n === "revenue" ? inr(v) : num(v)) };

const EMPTY_FILTERS = (minDate = "", maxDate = "") => ({
  start: minDate,
  end: maxDate,
  outlet: [],
  grp: [],
  order_type: [],
  settlement: [],
  item: [],
  dow: [],
  hour_start: "",
  hour_end: "",
  min_price: "",
  max_price: "",
  min_qty: "",
  max_qty: "",
  min_order_total: "",
  max_order_total: "",
  exclude_free: false,
  q: "",
});

const Card = memo(({ title, children, wide, full }) => (
  <section className={full ? "card full" : wide ? "card wide" : "card"}>
    <h2>{title}</h2>
    <div className="plot">{children}</div>
  </section>
));

const Kpi = memo(({ label, value, sub }) => (
  <div className="kpi">
    <span>{label}</span>
    <strong>{value}</strong>
    {sub && <em>{sub}</em>}
  </div>
));

const DashboardCharts = memo(function DashboardCharts({ data, grain, onGrainChange, busy }) {
  const k = data.kpis;
  return (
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
          <div className="seg" aria-label="Revenue trend interval">
            {["month", "day"].map((g) => (
              <button type="button" key={g} aria-pressed={grain === g} className={grain === g ? "on" : ""} onClick={() => onGrainChange(g)}>
                {g === "month" ? "Monthly" : "Daily"}
              </button>
            ))}
          </div>
          <ResponsiveContainer>
            <LineChart data={data.trend} margin={{ top: 16, right: 12, bottom: 4, left: 4 }}>
              <CartesianGrid stroke="#e9ede3" vertical={false} />
              <XAxis dataKey="name" minTickGap={30} tick={axisTick} axisLine={false} tickLine={false} />
              <YAxis tickFormatter={short} width={60} tick={axisTick} axisLine={false} tickLine={false} />
              <Tooltip {...tip} contentStyle={tooltipStyle} />
              <Line type="monotone" dataKey="revenue" stroke="#ed5b43" dot={false} strokeWidth={3} activeDot={{ r: 5, fill: "#ed5b43", stroke: "#fffdf5", strokeWidth: 3 }} />
            </LineChart>
          </ResponsiveContainer>
        </Card>
        <Card title="Revenue by outlet">
          <ResponsiveContainer>
            <BarChart data={data.by_outlet} margin={{ top: 16, right: 8, bottom: 20, left: 4 }}>
              <CartesianGrid stroke="#e9ede3" vertical={false} />
              <XAxis dataKey="name" interval={0} angle={-30} textAnchor="end" height={58} tick={{ ...axisTick, fontSize: 11 }} axisLine={false} tickLine={false} />
              <YAxis tickFormatter={short} width={60} tick={axisTick} axisLine={false} tickLine={false} />
              <Tooltip {...tip} contentStyle={tooltipStyle} />
              <Bar dataKey="revenue" fill="#f1c342" radius={[7, 7, 0, 0]} maxBarSize={54} />
            </BarChart>
          </ResponsiveContainer>
        </Card>
        <Card title="Revenue by category">
          <ResponsiveContainer>
            <PieChart>
              <Pie data={data.by_group} dataKey="revenue" nameKey="name" innerRadius="48%" outerRadius="76%" paddingAngle={3} stroke="#fffdf5" strokeWidth={3}>
                {data.by_group.map((_, i) => <Cell key={i} fill={COLORS[i % COLORS.length]} />)}
              </Pie>
              <Tooltip {...tip} contentStyle={tooltipStyle} />
              <Legend wrapperStyle={{ fontSize: 12, color: "#657268" }} />
            </PieChart>
          </ResponsiveContainer>
        </Card>
        <Card title="Orders by hour of day">
          <ResponsiveContainer>
            <BarChart data={data.by_hour} margin={{ top: 16, right: 8, bottom: 4, left: 4 }}>
              <CartesianGrid stroke="#e9ede3" vertical={false} />
              <XAxis dataKey="name" tick={axisTick} axisLine={false} tickLine={false} />
              <YAxis width={50} tick={axisTick} axisLine={false} tickLine={false} />
              <Tooltip {...tip} contentStyle={tooltipStyle} />
              <Bar dataKey="orders" fill="#39764e" radius={[7, 7, 0, 0]} maxBarSize={34} />
            </BarChart>
          </ResponsiveContainer>
        </Card>
        <Card title="Order type share">
          <ResponsiveContainer>
            <PieChart>
              <Pie data={data.by_order_type} dataKey="orders" nameKey="name" outerRadius="72%" label={(e) => e.name} stroke="#fffdf5" strokeWidth={3}>
                {data.by_order_type.map((_, i) => <Cell key={i} fill={COLORS[i % COLORS.length]} />)}
              </Pie>
              <Tooltip {...tip} contentStyle={tooltipStyle} />
            </PieChart>
          </ResponsiveContainer>
        </Card>
        <Card wide title="Top 10 items by revenue">
          <ResponsiveContainer>
            <BarChart data={data.top_items} layout="vertical" margin={{ top: 12, right: 14, bottom: 4, left: 40 }}>
              <CartesianGrid stroke="#e9ede3" horizontal={false} />
              <XAxis type="number" tickFormatter={short} tick={axisTick} axisLine={false} tickLine={false} />
              <YAxis type="category" dataKey="name" width={170} tick={axisTick} axisLine={false} tickLine={false} />
              <Tooltip {...tip} contentStyle={tooltipStyle} />
              <Bar dataKey="revenue" fill="#ec5942" radius={[0, 7, 7, 0]} maxBarSize={24} />
            </BarChart>
          </ResponsiveContainer>
        </Card>
        <Card title="Revenue by settlement">
          <ResponsiveContainer>
            <BarChart data={data.by_settlement} margin={{ top: 16, right: 8, bottom: 4, left: 4 }}>
              <CartesianGrid stroke="#e9ede3" vertical={false} />
              <XAxis dataKey="name" interval={0} tick={axisTick} axisLine={false} tickLine={false} />
              <YAxis tickFormatter={short} width={60} tick={axisTick} axisLine={false} tickLine={false} />
              <Tooltip {...tip} contentStyle={tooltipStyle} />
              <Bar dataKey="revenue" fill="#547b82" radius={[7, 7, 0, 0]} maxBarSize={54} />
            </BarChart>
          </ResponsiveContainer>
        </Card>
        <Card full title="Revenue & orders by day of week">
          <ResponsiveContainer>
            <BarChart data={data.by_dow} margin={{ top: 16, right: 12, bottom: 4, left: 4 }}>
              <CartesianGrid stroke="#e9ede3" vertical={false} />
              <XAxis dataKey="name" tick={axisTick} axisLine={false} tickLine={false} />
              <YAxis tickFormatter={short} width={60} tick={axisTick} axisLine={false} tickLine={false} />
              <Tooltip {...tip} contentStyle={tooltipStyle} />
              <Bar dataKey="revenue" fill="#e68d3c" radius={[7, 7, 0, 0]} maxBarSize={58} />
            </BarChart>
          </ResponsiveContainer>
        </Card>
      </div>
    </section>
  );
});

export default function App() {
  const [authChecked, setAuthChecked] = useState(false);
  const [user, setUser] = useState(null);

  const [meta, setMeta] = useState(null);
  const [f, setF] = useState(() => EMPTY_FILTERS());
  const [presets, setPresets] = useState([]);
  const [grain, setGrain] = useState("month");
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [usersOpen, setUsersOpen] = useState(false);

  useEffect(() => {
    apiJson("/api/auth/me")
      .then((d) => setUser(d.user))
      .catch(() => setUser(null))
      .finally(() => setAuthChecked(true));
  }, []);

  useEffect(() => {
    if (!user) return;
    setErr("");
    const cachedMeta = getCachedMeta();
    const metaPromise = cachedMeta ? Promise.resolve(cachedMeta) : apiJson("/api/meta").then((m) => { setCachedMeta(m); return m; });
    Promise.all([metaPromise, apiJson("/api/presets")])
      .then(([m, pr]) => {
        setMeta(m);
        setF(EMPTY_FILTERS(m.min_date, m.max_date));
        setPresets(pr.presets || []);
      })
      .catch((e) => {
        if (e.status === 401) {
          setUser(null);
        } else {
          setErr("Could not reach the API.");
        }
      });
  }, [user]);

  const qs = useMemo(() => {
    const p = new URLSearchParams();
    ["start", "end", "hour_start", "hour_end", "min_price", "max_price", "min_qty", "max_qty", "min_order_total", "max_order_total"].forEach((k) => {
      if (f[k] !== "" && f[k] !== null && f[k] !== undefined) p.set(k, f[k]);
    });
    ["outlet", "grp", "order_type", "settlement", "item"].forEach((k) => {
      if (f[k]?.length) p.set(k, [...f[k]].sort().join(","));
    });
    if (f.dow?.length) p.set("dow", [...f.dow].sort((a, b) => a - b).join(","));
    if (f.exclude_free) p.set("exclude_free", "true");
    if (f.q?.trim()) p.set("q", f.q.trim());
    return p.toString();
  }, [f]);

  useEffect(() => {
    if (!user || !meta) return;
    const reqKey = `${qs}&grain=${grain}`;
    const cached = getCachedDashboard(reqKey);
    if (cached) {
      setData(cached);
      setErr("");
      setBusy(false);
      return;
    }

    const ctl = new AbortController();
    setBusy(true);
    const t = setTimeout(() => {
      apiFetch(`/api/dashboard?${reqKey}`, { signal: ctl.signal })
        .then(async (r) => {
          if (r.status === 401) {
            setUser(null);
            return null;
          }
          const body = await r.json().catch(() => ({}));
          if (!r.ok) throw new Error(body.detail || "Failed to load data.");
          return body;
        })
        .then((d) => {
          if (d) {
            setCachedDashboard(reqKey, d);
            setData(d);
            setErr("");
          }
          setBusy(false);
        })
        .catch((e) => {
          if (e.name !== "AbortError") {
            setErr(e.message || "Failed to load data.");
            setBusy(false);
          }
        });
    }, 150);
    return () => {
      clearTimeout(t);
      ctl.abort();
    };
  }, [qs, grain, meta, user]);

  const reset = useCallback(() => {
    if (meta) setF(EMPTY_FILTERS(meta.min_date, meta.max_date));
  }, [meta]);

  const handleSavePreset = useCallback(async (name, filters) => {
    const res = await apiJson("/api/presets", {
      method: "POST",
      body: JSON.stringify({ name, filters }),
    });
    setPresets((prev) => [res.preset, ...prev]);
  }, []);

  const handleDeletePreset = useCallback(async (id) => {
    await apiJson(`/api/presets/${id}`, { method: "DELETE" });
    setPresets((prev) => prev.filter((p) => p.id !== id));
  }, []);

  const handleLogout = useCallback(async () => {
    await apiFetch("/api/auth/logout", { method: "POST" }).catch(() => {});
    setAuthToken(null);
    clearClientCache();
    setUser(null);
    setMeta(null);
    setData(null);
    setPresets([]);
  }, []);

  if (!authChecked) {
    return (
      <main className="loading-screen">
        <p>Warming up the grill...</p>
      </main>
    );
  }

  if (!user) {
    return (
      <Suspense fallback={<main className="loading-screen"><p>Loading sign-in...</p></main>}>
        <AuthGate onAuthenticated={setUser} />
      </Suspense>
    );
  }

  const k = data?.kpis;

  return (
    <main>
      <header className="topbar">
        <a className="brand" href="#overview" aria-label="Burger Town dashboard home">
          <span className="brand-mark" aria-hidden="true"><i /><i /><i /></span>
          <span className="brand-copy"><strong>Burger Town</strong><small>FRESH FOOD · FRESH NUMBERS</small></span>
        </a>
        <nav className="topnav" aria-label="Dashboard navigation">
          <a href="#overview">Overview</a>
          <a href="#reports">Reports</a>
        </nav>
        <div className="topbar-actions">
          <span className="user-pill" title={user.email}>
            <span className="user-name">{user.name}</span>
            <span className={`role-badge role-${user.role}`}>{user.role}</span>
          </span>
          {user.role === "admin" && (
            <button type="button" className="btn ghost compact-btn" onClick={() => setUsersOpen(true)}>
              Team
            </button>
          )}
          <button type="button" className="btn export-btn" onClick={() => setExportOpen(true)}>
            <span aria-hidden="true">↓</span> Export data
          </button>
          <button type="button" className="btn ghost compact-btn" onClick={handleLogout}>
            Sign out
          </button>
        </div>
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
        <div className="hero-foot">
          <span>BURGER TOWN <b>·</b> SALES OVERVIEW</span>
          <span>{meta ? `${num(meta.total_records)} line items in the kitchen` : "Getting things ready..."}</span>
        </div>
      </section>

      {err && <p role="alert" className="err">{err}</p>}

      {meta && (
        <AdvancedFilters
          meta={meta}
          filters={f}
          setFilters={setF}
          onReset={reset}
          presets={presets}
          onSavePreset={handleSavePreset}
          onDeletePreset={handleDeletePreset}
        />
      )}

      {k && <DashboardCharts data={data} grain={grain} onGrainChange={setGrain} busy={busy} />}
      {k && k.orders === 0 && (
        <p className="empty">No orders match these filters. Widen the date range or clear a filter.</p>
      )}

      {exportOpen && (
        <Suspense fallback={null}>
          <ExportModal
            open={exportOpen}
            onClose={() => setExportOpen(false)}
            queryString={qs}
            grain={grain}
            kpis={k}
            userRole={user.role}
          />
        </Suspense>
      )}

      {usersOpen && (
        <Suspense fallback={null}>
          <UsersModal
            open={usersOpen}
            onClose={() => setUsersOpen(false)}
            currentUser={user}
          />
        </Suspense>
      )}
    </main>
  );
}
