let authToken = null;
const DASHBOARD_CACHE_LIMIT = 64;
const dashboardCache = new Map();
let metaCache = null;

export function setAuthToken(token) {
  authToken = token || null;
}

export function getCachedDashboard(key) {
  if (!dashboardCache.has(key)) return null;
  const val = dashboardCache.get(key);
  // Refresh LRU order
  dashboardCache.delete(key);
  dashboardCache.set(key, val);
  return val;
}

export function setCachedDashboard(key, val) {
  if (dashboardCache.has(key)) dashboardCache.delete(key);
  dashboardCache.set(key, val);
  while (dashboardCache.size > DASHBOARD_CACHE_LIMIT) {
    const oldest = dashboardCache.keys().next().value;
    dashboardCache.delete(oldest);
  }
}

export function getCachedMeta() {
  return metaCache;
}

export function setCachedMeta(val) {
  metaCache = val;
}

export function clearClientCache() {
  dashboardCache.clear();
  metaCache = null;
}

export async function apiFetch(url, options = {}) {
  const headers = new Headers(options.headers || {});
  if (authToken && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${authToken}`);
  }
  const res = await fetch(url, {
    credentials: "include",
    ...options,
    headers,
  });
  return res;
}

export async function apiJson(url, options = {}) {
  const headers = new Headers(options.headers || {});
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const res = await apiFetch(url, { ...options, headers });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.detail || `Request failed (${res.status})`);
    err.status = res.status;
    throw err;
  }
  return data;
}

export async function downloadExport(queryString, fallbackName) {
  const res = await apiFetch(`/api/export?${queryString}`);
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error(data.detail || `Export failed (${res.status})`);
  }
  const disp = res.headers.get("Content-Disposition") || "";
  const match = /filename="?([^";]+)"?/i.exec(disp);
  const filename = match ? match[1] : fallbackName;
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
  return filename;
}
