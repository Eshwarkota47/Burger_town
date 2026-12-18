import { useState } from "react";
import { apiJson, setAuthToken } from "../api.js";

const DEMO_USERS = [
  { label: "Analyst", email: "analyst@burgertown.in", password: "FreshNumbers!2026", hint: "Filter, save presets & export" },
  { label: "Admin", email: "admin@burgertown.in", password: "BurgerAdmin!2026", hint: "Full access + team roles" },
  { label: "Viewer", email: "viewer@burgertown.in", password: "ViewerTaste!2026", hint: "Read-only dashboard access" },
];

export default function AuthGate({ onAuthenticated }) {
  const [mode, setMode] = useState("login");
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [showPw, setShowPw] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const submit = async (e) => {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      const endpoint = mode === "login" ? "/api/auth/login" : "/api/auth/register";
      const payload = mode === "login" ? { email, password } : { email, name, password };
      const data = await apiJson(endpoint, { method: "POST", body: JSON.stringify(payload) });
      setAuthToken(data.token);
      onAuthenticated(data.user);
    } catch (err) {
      setError(err.message || "Authentication failed.");
    } finally {
      setBusy(false);
    }
  };

  const quickDemo = async (demo) => {
    setError("");
    setBusy(true);
    try {
      const data = await apiJson("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ email: demo.email, password: demo.password }),
      });
      setAuthToken(data.token);
      onAuthenticated(data.user);
    } catch (err) {
      setError(err.message || "Demo sign-in failed.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="auth-shell">
      <section className="auth-hero">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true"><i /><i /><i /></span>
          <span className="brand-copy"><strong>Burger Town</strong><small>FRESH FOOD · FRESH NUMBERS</small></span>
        </div>
        <span className="eyebrow"><span className="eyebrow-dot" /> KITCHEN ANALYTICS PORTAL</span>
        <h1>Fresh numbers.<br /><span>Big flavor.</span></h1>
        <p>Sign in to slice 300,000+ line items across 6 outlets, build saved filter views, and export custom CSV, Excel, or JSON reports.</p>
        <ul className="auth-highlights">
          <li><strong>Advanced filtering:</strong> dayparts, day-of-week, item search, order value &amp; price ranges</li>
          <li><strong>Flexible exports:</strong> line items, order summaries, or multi-sheet Excel workbooks</li>
          <li><strong>Role-based access:</strong> Admin, Analyst, and Viewer permissions</li>
        </ul>
      </section>

      <section className="auth-card" aria-label="Authentication">
        <div className="auth-tabs" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={mode === "login"}
            className={mode === "login" ? "on" : ""}
            onClick={() => { setMode("login"); setError(""); }}
          >
            Sign in
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "register"}
            className={mode === "register" ? "on" : ""}
            onClick={() => { setMode("register"); setError(""); }}
          >
            Create account
          </button>
        </div>

        <form onSubmit={submit} className="auth-form">
          {mode === "register" && (
            <label className="field">
              <span>FULL NAME</span>
              <input
                type="text"
                required
                minLength={2}
                placeholder="e.g. Ananya Rao"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </label>
          )}
          <label className="field">
            <span>WORK EMAIL</span>
            <input
              type="email"
              required
              placeholder="you@burgertown.in"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </label>
          <label className="field">
            <span>PASSWORD</span>
            <div className="pw-wrap">
              <input
                type={showPw ? "text" : "password"}
                required
                minLength={mode === "register" ? 8 : 1}
                placeholder={mode === "register" ? "At least 8 characters" : "Enter password"}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
              <button type="button" className="pw-toggle" onClick={() => setShowPw((v) => !v)}>
                {showPw ? "Hide" : "Show"}
              </button>
            </div>
          </label>

          {error && <p role="alert" className="err">{error}</p>}

          <button type="submit" className="btn auth-submit" disabled={busy}>
            {busy ? "Signing in..." : mode === "login" ? "Sign in to dashboard" : "Create Analyst account"}
          </button>
        </form>

        <div className="demo-box">
          <span className="demo-title">ONE-CLICK DEMO ACCESS</span>
          <div className="demo-grid">
            {DEMO_USERS.map((d) => (
              <button key={d.label} type="button" className="demo-btn" disabled={busy} onClick={() => quickDemo(d)}>
                <strong>{d.label}</strong>
                <small>{d.hint}</small>
              </button>
            ))}
          </div>
        </div>
      </section>
    </main>
  );
}
