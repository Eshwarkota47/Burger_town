# Burger Town — Business Analytics Dashboard

Dashboard over ~300K restaurant line items (110,478 orders, 6 outlets, Jun 2025 – Jun 2026).

**Live app:** https://burger-town-dashboard.onrender.com · **Repo:** https://github.com/Eshwarkota47/Burger_town

## Features
- **Authentication & RBAC**: Email/password sign-up & sign-in (PBKDF2-SHA256 + HS256 JWT via `HttpOnly` cookie and Bearer token), seeded demo accounts (`admin`, `analyst`, `viewer`), and Admin team role management
- **KPIs & 8 Charts**: revenue, orders, average order value, items per order, units, total records; revenue trend (daily/monthly toggle), revenue by outlet, category share, orders by hour, order-type share, top 10 items, revenue by settlement, and revenue by day of week
- **Advanced Filtering & Saved Views**: date range + quick presets (`7d`, `30d`, `90d`, latest full month), multi-select outlet / category / order type / settlement / menu items, day-of-week & daypart hour filters, search by item/category/bill #, price/quantity/order-total bounds, free-item exclusion toggle, and per-user saved filter presets
- **Multi-Format Data Export**: filtered exports for **Line Items**, **Order Summary** (grouped per bill), or **Analytics Report** in **CSV** (streamed), **Excel (`.xlsx`)**, and **JSON** with custom column selection (Analyst & Admin roles)

## Run locally
```bash
pip install -r backend/requirements.txt
python etl.py data/data.xlsx                 # builds backend/data.db (~30–40 s, once)
uvicorn backend.main:app --reload            # API on :8000

cd frontend && npm install && npm run dev    # UI on :5173 (proxies /api to :8000)
```
Production-style (single service): `cd frontend && npm run build`, then `uvicorn backend.main:app` serves the UI and API on :8000.

Tests:
```bash
python -m pytest -v backend/tests/test_api.py
```

## Deploy (Render)
Push to GitHub → Render → New → Blueprint (uses `render.yaml`) → pick the repo. The `Dockerfile` builds the frontend, runs the ETL against `data/data.xlsx` and starts one web service. Railway/Fly work with the same Dockerfile.

## Architecture & reasoning
```
data.xlsx --(etl.py, once at build)--> SQLite (indexed) --> FastAPI --(JSON, gzip, cached)--> React + Recharts
```
| Decision | Choice | Why / alternative rejected |
|---|---|---|
| Ingestion | One-time ETL at build time | Parsing the xlsx takes ~27 s, so reading it per request is a non-starter. Doing it at build keeps cold starts fast. |
| Storage | SQLite (`lines` 300K rows + precomputed `orders` 110K rows), indexed + `PRAGMA mmap_size` / `cache_size` / `temp_store=MEMORY` | Thread-local pooled read-only connections eliminate per-query connect overhead; `orders` table avoids `COUNT(DISTINCT bill)` scans for order-level queries & exports, while `order_total` on `lines` makes order-value filtering instant. |
| Aggregation | Hybrid SQL: pre-aggregated `orders` table for order-level views, `lines` for item/category breakdowns | Preserves exact `COUNT(DISTINCT bill)` under item/category filters while running order-level breakdowns ~5x faster. |
| Caching | Thread-safe single-flight LRU caches (`meta`, `dashboard_core`, `dashboard_trend`) + HTTP `ETag`/`304` + client-side LRU + Vite chunk splitting | Splitting `dashboard_core` from `dashboard_trend` makes `Monthly` ↔ `Daily` toggles reuse 7/8 charts (~125 ms cold, ~1 ms cached); `SingleFlightLRUCache` prevents cache stampedes; immutable `/assets/*` caching and lazy-loaded modals minimize frontend payload. |
| Transport | One `/api/dashboard` call returns every widget's data; gzip + `ETag` | One round trip per filter change instead of ~8. Client LRU cache serves repeat views in 0 ms without debouncing. |
| Safety | Parameterised SQL; read-only DB connection | Filter values are never interpolated into SQL. |
| Serving | FastAPI also serves the built SPA | One deployable, same origin, no CORS. |

Measured locally (300K rows): cold unfiltered ≈ 1.15 s (down from 5.70 s), grain toggle cold ≈ 125 ms, warm cache hit ≈ 1.1 ms, weekend-dinner filter cold ≈ 0.62 s.

## Data findings & assumptions
- Revenue = `Price × Quantity` per line. Orders = `COUNT(DISTINCT BillNo)`, **not** row count (about 2.7 rows per order).
- The brief says dates are `DD-MM-YYYY HH:MM:SS` text, but the supplied file holds real Excel datetimes. The ETL handles both.
- Data checks passed: no nulls, no duplicate lines, one price per item, order-level fields consistent within a bill, no gaps in bill numbers.
- 8,611 lines have price 0 (all free dips, BBQ and Mayo). They count toward units and line items but add no revenue.
- `Brand` has a single value (Burger Town), so there is no brand filter.
- First and last months are partial (17 Jun 2025 – 16 Jun 2026), so monthly comparisons at the ends are not like-for-like.
- Delivery orders settle via SwiggyPay / ZomatoPay / Cash-Card-Coupon, and dine-in/takeaway via Cash-Card-Coupon or Dineout, so order type and settlement are strongly correlated. Combining both filters can narrow results a lot.

## Trade-offs & what I'd do next
- In-process cache is per instance. With several instances I'd move it to Redis.
- Free-tier hosts sleep when idle, so the first request can take 30–60 s to wake the app.
- Beyond a few million rows I'd switch to Postgres or DuckDB with a pre-aggregated mart.
- Not built: AI-generated insights, period-over-period KPI delta comparison. Next up: frontend component tests and a "compare with previous period" KPI delta.
