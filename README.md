# Burger Town — Business Analytics Dashboard

Dashboard over ~300K restaurant line items (110,478 orders, 6 outlets, Jun 2025 – Jun 2026).

**Live app:** https://burger-town-dashboard.onrender.com · **Repo:** https://github.com/Eshwarkota47/Burger_town

## Features
- KPIs: revenue, orders, average order value, items per order, units, total records (all respond to filters)
- 7 charts: revenue trend (daily/monthly toggle), revenue by outlet, category share, orders by hour, order-type share, top 10 items, revenue by settlement
- Filters: date range, outlet, category, order type, settlement (multi-select), reset
- Bonus: CSV export of the *filtered* rows (streamed), responsive layout, dark mode, keyboard-focusable controls

## Run locally
```bash
pip install -r backend/requirements.txt
python etl.py data/data.xlsx                 # builds backend/data.db (~30 s, once)
uvicorn backend.main:app --reload            # API on :8000

cd frontend && npm install && npm run dev    # UI on :5173 (proxies /api to :8000)
```
Production-style (single service): `cd frontend && npm run build`, then `uvicorn backend.main:app` serves the UI and API on :8000.

## Deploy (Render)
Push to GitHub → Render → New → Blueprint (uses `render.yaml`) → pick the repo. The `Dockerfile` builds the frontend, runs the ETL against `data/data.xlsx` and starts one web service. Railway/Fly work with the same Dockerfile.

## Architecture & reasoning
```
data.xlsx --(etl.py, once at build)--> SQLite (indexed) --> FastAPI --(JSON, gzip, cached)--> React + Recharts
```
| Decision | Choice | Why / alternative rejected |
|---|---|---|
| Ingestion | One-time ETL at build time | Parsing the xlsx takes ~27 s, so reading it per request is a non-starter. Doing it at build keeps cold starts fast. |
| Storage | SQLite, one table, indexes on day/outlet/group/type/settlement/bill | 300K narrow rows is small. Filtered `GROUP BY` queries take ~0.4–0.9 s cold, so Postgres would add hosting cost and ops with no gain. |
| Aggregation | Computed at query time in SQL (not pre-rolled-up) | A rollup table would be faster, but order counts are not additive across item/category (one bill spans several items), so rollups break "orders" and AOV under category filters. Exact answers matter more at this size. |
| Caching | In-process LRU keyed on the filter set + warm-up of the default view | Data is immutable, so there is no invalidation problem. Repeat queries return in ~5 ms. |
| Transport | One `/api/dashboard` call returns every widget's data; gzip | One round trip per filter change instead of ~8. Requests are debounced (150 ms) and aborted when superseded. |
| Safety | Parameterised SQL; read-only DB connection | Filter values are never interpolated into SQL. |
| Serving | FastAPI also serves the built SPA | One deployable, same origin, no CORS. |

Measured locally (300K rows): default view cold ≈ 0.9 s, filtered cold ≈ 0.4–0.5 s, cached ≈ 5 ms, CSV export of a filtered slice ≈ 25 ms.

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
- Not built: authentication, AI-generated insights, tests. Next up: pytest for the API and a "compare with previous period" KPI delta.
