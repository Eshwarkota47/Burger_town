import csv
import hashlib
import io
import json
import os
import sqlite3
import tempfile
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from starlette.background import BackgroundTask

try:
    from backend.auth import auth_router, init_auth_db, require_admin, require_export_role, require_user
    from backend.cache import SingleFlightLRUCache
except ImportError:
    from auth import auth_router, init_auth_db, require_admin, require_export_role, require_user
    from cache import SingleFlightLRUCache

HERE = os.path.dirname(__file__)
DIST = os.path.join(HERE, "..", "frontend", "dist")

DOW_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

LINE_COLUMNS = {
    "bill": ("bill", "BillNo"),
    "outlet": ("outlet", "Outlet"),
    "ts": ("ts", "Order_Datetime"),
    "day": ("day", "Date"),
    "hour": ("hour", "Hour"),
    "grp": ("grp", "Group"),
    "item": ("item", "Item"),
    "order_type": ("order_type", "Order_Type"),
    "settlement": ("settlement", "Settlement"),
    "price": ("price", "Price"),
    "qty": ("qty", "Quantity"),
    "revenue": ("revenue", "Revenue"),
}
DEFAULT_LINE_COLS = ["bill", "outlet", "ts", "grp", "item", "order_type", "settlement", "price", "qty", "revenue"]

ORDER_COLUMNS_GROUPED = {
    "bill": ("bill", "BillNo"),
    "outlet": ("MIN(outlet)", "Outlet"),
    "ts": ("MIN(ts)", "Order_Datetime"),
    "day": ("MIN(day)", "Date"),
    "hour": ("MIN(hour)", "Hour"),
    "order_type": ("MIN(order_type)", "Order_Type"),
    "settlement": ("MIN(settlement)", "Settlement"),
    "line_items": ("COUNT(*)", "Line_Items"),
    "total_units": ("SUM(qty)", "Total_Units"),
    "order_revenue": ("SUM(revenue)", "Order_Revenue"),
    "items_summary": ("GROUP_CONCAT(item || ' x' || qty, '; ')", "Items_Summary"),
}

ORDER_COLUMNS_PREAGG = {
    "bill": ("bill", "BillNo"),
    "outlet": ("outlet", "Outlet"),
    "ts": ("ts", "Order_Datetime"),
    "day": ("day", "Date"),
    "hour": ("hour", "Hour"),
    "order_type": ("order_type", "Order_Type"),
    "settlement": ("settlement", "Settlement"),
    "line_items": ("line_items", "Line_Items"),
    "total_units": ("total_units", "Total_Units"),
    "order_revenue": ("order_revenue", "Order_Revenue"),
    "items_summary": ("items_summary", "Items_Summary"),
}
DEFAULT_ORDER_COLS = ["bill", "outlet", "ts", "order_type", "settlement", "line_items", "total_units", "order_revenue", "items_summary"]

_thread_local = threading.local()
_meta_cache = SingleFlightLRUCache("meta", maxsize=4)
_core_cache = SingleFlightLRUCache("dashboard_core", maxsize=512)
_trend_cache = SingleFlightLRUCache("dashboard_trend", maxsize=512)
_schema_lock = threading.Lock()
_schema_info: dict[tuple[str, int], dict] = {}


def db_path() -> str:
    return os.environ.get("DATA_DB_PATH", os.path.join(HERE, "data.db"))


def _db_version() -> tuple[str, int]:
    path = db_path()
    try:
        st = os.stat(path)
        return path, int(st.st_mtime_ns) ^ int(st.st_size)
    except OSError:
        return path, 0


def _open_ro_conn(path: str) -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA temp_store = MEMORY")
    con.execute("PRAGMA mmap_size = 268435456")
    con.execute("PRAGMA cache_size = -64000")
    return con


def get_ro_conn() -> sqlite3.Connection:
    """Return a thread-local read-only SQLite connection tuned for analytics reads."""
    path, ver = _db_version()
    cached = getattr(_thread_local, "conn_entry", None)
    if cached is not None:
        c_path, c_ver, con = cached
        if c_path == path and c_ver == ver:
            return con
        try:
            con.close()
        except sqlite3.Error:
            pass
    con = _open_ro_conn(path)
    _thread_local.conn_entry = (path, ver, con)
    return con


def _schema_caps() -> dict:
    key = _db_version()
    with _schema_lock:
        caps = _schema_info.get(key)
        if caps is not None:
            return caps
    con = get_ro_conn()
    has_orders = bool(
        con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='orders'").fetchone()
    )
    cols = {r["name"] for r in con.execute("PRAGMA table_info(lines)").fetchall()}
    caps = {"has_orders": has_orders, "has_order_total": "order_total" in cols}
    with _schema_lock:
        _schema_info.clear()
        _schema_info[key] = caps
    return caps


def query(sql: str, args: tuple = ()) -> list[dict]:
    con = get_ro_conn()
    return [dict(r) for r in con.execute(sql, args)]


def _parse_csv_list(val: Optional[str]) -> list[str]:
    if not val:
        return []
    return [part.strip() for part in val.split(",") if part.strip()]


def _has_line_only_filters(
    grp: Optional[str],
    item: Optional[str],
    min_price: Optional[float],
    max_price: Optional[float],
    min_qty: Optional[int],
    max_qty: Optional[int],
    min_revenue: Optional[float],
    max_revenue: Optional[float],
    exclude_free: bool,
    q: Optional[str],
) -> bool:
    return any([
        bool(_parse_csv_list(grp)),
        bool(_parse_csv_list(item)),
        min_price is not None,
        max_price is not None,
        min_qty is not None,
        max_qty is not None,
        min_revenue is not None,
        max_revenue is not None,
        bool(exclude_free),
        bool(q and q.strip()),
    ])


def build_where(
    start: Optional[str] = None,
    end: Optional[str] = None,
    outlet: Optional[str] = None,
    grp: Optional[str] = None,
    order_type: Optional[str] = None,
    settlement: Optional[str] = None,
    item: Optional[str] = None,
    dow: Optional[str] = None,
    hour_start: Optional[int] = None,
    hour_end: Optional[int] = None,
    min_price: Optional[float] = None,
    max_price: Optional[float] = None,
    min_qty: Optional[int] = None,
    max_qty: Optional[int] = None,
    min_revenue: Optional[float] = None,
    max_revenue: Optional[float] = None,
    exclude_free: bool = False,
    q: Optional[str] = None,
    min_order_total: Optional[float] = None,
    max_order_total: Optional[float] = None,
    *,
    for_orders_table: bool = False,
) -> tuple[str, tuple]:
    """Build a parameterised SQL WHERE clause for either `lines` or precomputed `orders`."""
    w: list[str] = ["1=1"]
    a: list = []

    if start:
        w.append("day >= ?")
        a.append(start)
    if end:
        w.append("day <= ?")
        a.append(end)

    col_pairs = (
        (("outlet", outlet), ("order_type", order_type), ("settlement", settlement))
        if for_orders_table
        else (("outlet", outlet), ("grp", grp), ("order_type", order_type), ("settlement", settlement), ("item", item))
    )
    for col, val in col_pairs:
        vals = _parse_csv_list(val)
        if vals:
            w.append(f"{col} IN ({','.join('?' * len(vals))})")
            a.extend(vals)

    if dow:
        dows = []
        for raw in _parse_csv_list(dow):
            try:
                num = int(raw)
                if 0 <= num <= 6:
                    dows.append(num)
            except ValueError:
                raise HTTPException(status_code=422, detail=f"Invalid day-of-week value: {raw}")
        if dows:
            w.append(f"dow IN ({','.join('?' * len(dows))})")
            a.extend(dows)

    if hour_start is not None:
        w.append("hour >= ?")
        a.append(hour_start)
    if hour_end is not None:
        w.append("hour <= ?")
        a.append(hour_end)

    if for_orders_table:
        if min_order_total is not None:
            w.append("order_revenue >= ?")
            a.append(min_order_total)
        if max_order_total is not None:
            w.append("order_revenue <= ?")
            a.append(max_order_total)
        return " AND ".join(w), tuple(a)

    if exclude_free:
        w.append("price > 0")
    if min_price is not None:
        w.append("price >= ?")
        a.append(min_price)
    if max_price is not None:
        w.append("price <= ?")
        a.append(max_price)

    if min_qty is not None:
        w.append("qty >= ?")
        a.append(min_qty)
    if max_qty is not None:
        w.append("qty <= ?")
        a.append(max_qty)

    if min_revenue is not None:
        w.append("revenue >= ?")
        a.append(min_revenue)
    if max_revenue is not None:
        w.append("revenue <= ?")
        a.append(max_revenue)

    if q and q.strip():
        needle = q.strip()
        like = f"%{needle.lower()}%"
        if needle.isdigit():
            w.append("(LOWER(item) LIKE ? OR LOWER(grp) LIKE ? OR CAST(bill AS TEXT) LIKE ?)")
            a.extend([like, like, f"%{needle}%"])
        else:
            w.append("(LOWER(item) LIKE ? OR LOWER(grp) LIKE ? OR LOWER(outlet) LIKE ?)")
            a.extend([like, like, like])

    if min_order_total is not None or max_order_total is not None:
        if _schema_caps()["has_order_total"]:
            if min_order_total is not None:
                w.append("order_total >= ?")
                a.append(min_order_total)
            if max_order_total is not None:
                w.append("order_total <= ?")
                a.append(max_order_total)
        else:
            having: list[str] = []
            having_args: list = []
            if min_order_total is not None:
                having.append("SUM(revenue) >= ?")
                having_args.append(min_order_total)
            if max_order_total is not None:
                having.append("SUM(revenue) <= ?")
                having_args.append(max_order_total)
            w.append(f"bill IN (SELECT bill FROM lines GROUP BY bill HAVING {' AND '.join(having)})")
            a.extend(having_args)

    return " AND ".join(w), tuple(a)


def _compute_meta() -> dict:
    r = query(
        "SELECT MIN(day) mn, MAX(day) mx, COUNT(*) n, "
        "MIN(hour) min_hour, MAX(hour) max_hour, "
        "MIN(price) min_price, MAX(price) max_price, "
        "MIN(qty) min_qty, MAX(qty) max_qty "
        "FROM lines"
    )[0]
    opts = {
        c: [x[c] for x in query(f"SELECT DISTINCT {c} FROM lines ORDER BY {c}")]
        for c in ("outlet", "grp", "order_type", "settlement", "item")
    }
    return {
        "min_date": r["mn"],
        "max_date": r["mx"],
        "total_records": r["n"],
        "min_hour": r["min_hour"],
        "max_hour": r["max_hour"],
        "min_price": r["min_price"],
        "max_price": r["max_price"],
        "min_qty": r["min_qty"],
        "max_qty": r["max_qty"],
        **opts,
    }


def meta_cached() -> dict:
    val, _ = _meta_cache.get_or_compute(_db_version(), _compute_meta)
    return val


def _normalize_filter_key(
    start, end, outlet, grp, order_type, settlement,
    item, dow, hour_start, hour_end, min_price, max_price,
    min_qty, max_qty, min_revenue, max_revenue, exclude_free,
    q, min_order_total, max_order_total,
) -> tuple:
    norm_list = lambda v: ",".join(sorted(_parse_csv_list(v))) if v else None
    norm_dow = None
    if dow:
        nums = sorted({int(x) for x in _parse_csv_list(dow) if x.isdigit() and 0 <= int(x) <= 6})
        norm_dow = ",".join(str(x) for x in nums) if nums else None
    return (
        _db_version(),
        start or None,
        end or None,
        norm_list(outlet),
        norm_list(grp),
        norm_list(order_type),
        norm_list(settlement),
        norm_list(item),
        norm_dow,
        hour_start,
        hour_end,
        min_price,
        max_price,
        min_qty,
        max_qty,
        min_revenue,
        max_revenue,
        bool(exclude_free),
        q.strip().lower() if q and q.strip() else None,
        min_order_total,
        max_order_total,
    )


def _compute_core_stats(args_tuple: tuple) -> dict:
    (
        start, end, outlet, grp, order_type, settlement,
        item, dow, hour_start, hour_end, min_price, max_price,
        min_qty, max_qty, min_revenue, max_revenue, exclude_free,
        q, min_order_total, max_order_total,
    ) = args_tuple

    caps = _schema_caps()
    use_orders = caps["has_orders"] and not _has_line_only_filters(
        grp, item, min_price, max_price, min_qty, max_qty,
        min_revenue, max_revenue, exclude_free, q,
    )

    w_lines, a_lines = build_where(
        start, end, outlet, grp, order_type, settlement,
        item, dow, hour_start, hour_end, min_price, max_price,
        min_qty, max_qty, min_revenue, max_revenue, exclude_free,
        q, min_order_total, max_order_total,
        for_orders_table=False,
    )
    m_lines = "COUNT(DISTINCT bill) orders, SUM(revenue) revenue, SUM(qty) units"
    by_lines = lambda col, extra="": query(f"SELECT {col} name, {m_lines} FROM lines WHERE {w_lines} GROUP BY {col} {extra}", a_lines)

    if use_orders:
        w_ord, a_ord = build_where(
            start, end, outlet, grp, order_type, settlement,
            item, dow, hour_start, hour_end, min_price, max_price,
            min_qty, max_qty, min_revenue, max_revenue, exclude_free,
            q, min_order_total, max_order_total,
            for_orders_table=True,
        )
        m_ord = "COUNT(*) orders, SUM(order_revenue) revenue, SUM(total_units) units"
        k = query(f"SELECT COALESCE(SUM(line_items), 0) records, {m_ord} FROM orders WHERE {w_ord}", a_ord)[0]
        by_ord = lambda col, extra="": query(f"SELECT {col} name, {m_ord} FROM orders WHERE {w_ord} GROUP BY {col} {extra}", a_ord)
        by_outlet = by_ord("outlet", "ORDER BY revenue DESC")
        by_order_type = by_ord("order_type", "ORDER BY revenue DESC")
        by_settlement = by_ord("settlement", "ORDER BY revenue DESC")
        by_hour = by_ord("hour", "ORDER BY name")
        dow_rows = query(f"SELECT dow, {m_ord} FROM orders WHERE {w_ord} GROUP BY dow ORDER BY dow", a_ord)
    else:
        k = query(f"SELECT COUNT(*) records, {m_lines} FROM lines WHERE {w_lines}", a_lines)[0]
        by_outlet = by_lines("outlet", "ORDER BY revenue DESC")
        by_order_type = by_lines("order_type", "ORDER BY revenue DESC")
        by_settlement = by_lines("settlement", "ORDER BY revenue DESC")
        by_hour = by_lines("hour", "ORDER BY name")
        dow_rows = query(f"SELECT dow, {m_lines} FROM lines WHERE {w_lines} GROUP BY dow ORDER BY dow", a_lines)

    k["revenue"] = k["revenue"] or 0
    k["units"] = k["units"] or 0
    k["aov"] = k["revenue"] / k["orders"] if k["orders"] else 0
    k["items_per_order"] = (k["records"] / k["orders"]) if k["orders"] else 0

    by_dow = [
        {
            "dow": r["dow"],
            "name": DOW_LABELS[r["dow"]] if 0 <= r["dow"] <= 6 else str(r["dow"]),
            "orders": r["orders"],
            "revenue": r["revenue"],
            "units": r["units"],
        }
        for r in dow_rows
    ]

    return {
        "kpis": k,
        "by_outlet": by_outlet,
        "by_group": by_lines("grp", "ORDER BY revenue DESC"),
        "by_order_type": by_order_type,
        "by_settlement": by_settlement,
        "by_hour": by_hour,
        "by_dow": by_dow,
        "top_items": by_lines("item", "ORDER BY revenue DESC LIMIT 10"),
    }


def _compute_trend(args_tuple: tuple, grain: str) -> list[dict]:
    (
        start, end, outlet, grp, order_type, settlement,
        item, dow, hour_start, hour_end, min_price, max_price,
        min_qty, max_qty, min_revenue, max_revenue, exclude_free,
        q, min_order_total, max_order_total,
    ) = args_tuple

    caps = _schema_caps()
    use_orders = caps["has_orders"] and not _has_line_only_filters(
        grp, item, min_price, max_price, min_qty, max_qty,
        min_revenue, max_revenue, exclude_free, q,
    )
    key = "substr(day,1,7)" if grain == "month" else "day"

    if use_orders:
        w_ord, a_ord = build_where(
            start, end, outlet, grp, order_type, settlement,
            item, dow, hour_start, hour_end, min_price, max_price,
            min_qty, max_qty, min_revenue, max_revenue, exclude_free,
            q, min_order_total, max_order_total,
            for_orders_table=True,
        )
        m_ord = "COUNT(*) orders, SUM(order_revenue) revenue, SUM(total_units) units"
        return query(f"SELECT {key} name, {m_ord} FROM orders WHERE {w_ord} GROUP BY {key} ORDER BY name", a_ord)

    w_lines, a_lines = build_where(
        start, end, outlet, grp, order_type, settlement,
        item, dow, hour_start, hour_end, min_price, max_price,
        min_qty, max_qty, min_revenue, max_revenue, exclude_free,
        q, min_order_total, max_order_total,
        for_orders_table=False,
    )
    m_lines = "COUNT(DISTINCT bill) orders, SUM(revenue) revenue, SUM(qty) units"
    return query(f"SELECT {key} name, {m_lines} FROM lines WHERE {w_lines} GROUP BY {key} ORDER BY name", a_lines)


def get_dashboard_payload(
    start=None, end=None, outlet=None, grp=None, order_type=None, settlement=None,
    item=None, dow=None, hour_start=None, hour_end=None, min_price=None, max_price=None,
    min_qty=None, max_qty=None, min_revenue=None, max_revenue=None, exclude_free=False,
    q=None, min_order_total=None, max_order_total=None, grain="day",
) -> tuple[dict, bool, float, str]:
    t0 = time.perf_counter()
    norm_grain = "month" if grain == "month" else "day"
    cache_key = _normalize_filter_key(
        start, end, outlet, grp, order_type, settlement,
        item, dow, hour_start, hour_end, min_price, max_price,
        min_qty, max_qty, min_revenue, max_revenue, exclude_free,
        q, min_order_total, max_order_total,
    )
    raw_args = (
        start, end, outlet, grp, order_type, settlement,
        item, dow, hour_start, hour_end, min_price, max_price,
        min_qty, max_qty, min_revenue, max_revenue, exclude_free,
        q, min_order_total, max_order_total,
    )
    core, core_hit = _core_cache.get_or_compute(cache_key, lambda: _compute_core_stats(raw_args))
    trend, trend_hit = _trend_cache.get_or_compute(
        (cache_key, norm_grain), lambda: _compute_trend(raw_args, norm_grain)
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    digest = hashlib.sha256(repr((cache_key, norm_grain)).encode("utf-8")).hexdigest()[:16]
    etag = f'W/"{digest}"'
    payload = {**core, "trend": trend}
    return payload, (core_hit and trend_hit), elapsed_ms, etag


def dashboard_cached(
    start=None, end=None, outlet=None, grp=None, order_type=None, settlement=None,
    item=None, dow=None, hour_start=None, hour_end=None, min_price=None, max_price=None,
    min_qty=None, max_qty=None, min_revenue=None, max_revenue=None, exclude_free=False,
    q=None, min_order_total=None, max_order_total=None, grain="day",
) -> dict:
    payload, _, _, _ = get_dashboard_payload(
        start, end, outlet, grp, order_type, settlement,
        item, dow, hour_start, hour_end, min_price, max_price,
        min_qty, max_qty, min_revenue, max_revenue, exclude_free,
        q, min_order_total, max_order_total, grain,
    )
    return payload


def clear_caches() -> None:
    _meta_cache.clear()
    _core_cache.clear()
    _trend_cache.clear()
    with _schema_lock:
        _schema_info.clear()


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_auth_db()
    if os.path.exists(db_path()):
        meta_cached()
        for g in ("month", "day"):
            get_dashboard_payload(grain=g)
    yield


app = FastAPI(title="Burger Town Analytics", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=500)
app.include_router(auth_router)


@app.middleware("http")
async def static_cache_headers(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/assets/"):
        response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
    elif path == "/" or path == "/index.html":
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/meta")
def meta(request: Request):
    data = meta_cached()
    ver = _db_version()[1]
    etag = f'W/"meta-{ver}"'
    headers = {"ETag": etag, "Cache-Control": "public, max-age=300"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return JSONResponse(content=data, headers=headers)


@app.get("/api/cache/stats")
def cache_stats(_: dict = Depends(require_user)):
    return {
        "db_version": _db_version()[1],
        "caches": [
            _meta_cache.stats(),
            _core_cache.stats(),
            _trend_cache.stats(),
        ],
    }


@app.post("/api/cache/clear")
def cache_clear(_: dict = Depends(require_admin)):
    clear_caches()
    return {"ok": True}


@app.get("/api/dashboard")
def dashboard(
    request: Request,
    _: dict = Depends(require_user),
    start: Optional[str] = None,
    end: Optional[str] = None,
    outlet: Optional[str] = None,
    grp: Optional[str] = None,
    order_type: Optional[str] = None,
    settlement: Optional[str] = None,
    item: Optional[str] = None,
    dow: Optional[str] = None,
    hour_start: Optional[int] = Query(None, ge=0, le=23),
    hour_end: Optional[int] = Query(None, ge=0, le=23),
    min_price: Optional[float] = Query(None, ge=0),
    max_price: Optional[float] = Query(None, ge=0),
    min_qty: Optional[int] = Query(None, ge=1),
    max_qty: Optional[int] = Query(None, ge=1),
    min_revenue: Optional[float] = Query(None, ge=0),
    max_revenue: Optional[float] = Query(None, ge=0),
    exclude_free: bool = False,
    q: Optional[str] = None,
    min_order_total: Optional[float] = Query(None, ge=0),
    max_order_total: Optional[float] = Query(None, ge=0),
    grain: str = "day",
):
    payload, cache_hit, elapsed_ms, etag = get_dashboard_payload(
        start, end, outlet, grp, order_type, settlement,
        item, dow, hour_start, hour_end, min_price, max_price,
        min_qty, max_qty, min_revenue, max_revenue, exclude_free,
        q, min_order_total, max_order_total,
        "month" if grain == "month" else "day",
    )
    headers = {
        "ETag": etag,
        "Cache-Control": "private, max-age=60",
        "X-Cache": "HIT" if cache_hit else "MISS",
        "X-Query-Ms": str(elapsed_ms),
    }
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return JSONResponse(content=payload, headers=headers)


def _resolve_columns(columns: Optional[str], registry: dict, defaults: list[str]) -> list[str]:
    if not columns:
        return defaults
    chosen = [c.strip() for c in columns.split(",") if c.strip()]
    invalid = [c for c in chosen if c not in registry]
    if invalid:
        raise HTTPException(status_code=422, detail=f"Unsupported export column(s): {', '.join(invalid)}")
    return chosen or defaults


def _filter_summary_rows(filters: dict) -> list[tuple[str, str]]:
    out = []
    for k, v in filters.items():
        if v not in (None, "", False):
            out.append((k, str(v)))
    return out or [("filters", "None (all data)")]


def _stream_csv(sql: str, args: tuple, headers: list[str], filename: str) -> StreamingResponse:
    def rows():
        con = _open_ro_conn(db_path())
        try:
            cur = con.execute(sql, args)
            cur.arraysize = 10000
            buf = io.StringIO()
            wr = csv.writer(buf)
            wr.writerow(headers)
            yield buf.getvalue()
            while chunk := cur.fetchmany(10000):
                buf.seek(0)
                buf.truncate()
                wr.writerows(chunk)
                yield buf.getvalue()
        finally:
            con.close()

    return StreamingResponse(
        rows(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


def _stream_json_rows(sql: str, args: tuple, keys: list[str], filename: str) -> StreamingResponse:
    def rows():
        con = _open_ro_conn(db_path())
        try:
            cur = con.execute(sql, args)
            cur.arraysize = 10000
            yield "[\n"
            first = True
            while chunk := cur.fetchmany(10000):
                parts = []
                for row in chunk:
                    obj = dict(zip(keys, row))
                    prefix = "" if first else ",\n"
                    first = False
                    parts.append(prefix + json.dumps(obj, ensure_ascii=False))
                yield "".join(parts)
            yield "\n]"
        finally:
            con.close()

    return StreamingResponse(
        rows(),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


def _stream_xlsx_table(
    sql: str,
    args: tuple,
    headers: list[str],
    sheet_title: str,
    filters: dict,
    user: dict,
    filename: str,
) -> FileResponse:
    wb = Workbook(write_only=True)
    meta_ws = wb.create_sheet("Export Info")
    meta_ws.append(["Field", "Value"])
    meta_ws.append(["Exported At (UTC)", datetime.now(timezone.utc).isoformat()])
    meta_ws.append(["Exported By", f"{user['name']} ({user['email']})"])
    for k, v in _filter_summary_rows(filters):
        meta_ws.append([f"Filter: {k}", v])

    ws = wb.create_sheet(sheet_title)
    ws.append(headers)
    con = _open_ro_conn(db_path())
    try:
        cur = con.execute(sql, args)
        cur.arraysize = 10000
        while chunk := cur.fetchmany(10000):
            for row in chunk:
                ws.append(list(row))
    finally:
        con.close()

    fd, tmp_path = tempfile.mkstemp(suffix=".xlsx")
    os.close(fd)
    wb.save(tmp_path)
    return FileResponse(
        tmp_path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=filename,
        background=BackgroundTask(os.unlink, tmp_path),
    )


def _export_summary(data: dict, fmt: str, filters: dict, user: dict, stamp: str):
    payload = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "exported_by": {"name": user["name"], "email": user["email"], "role": user["role"]},
        "filters": {k: v for k, v in filters.items() if v not in (None, "", False)},
        **data,
    }
    if fmt == "json":
        content = json.dumps(payload, indent=2, ensure_ascii=False)
        return StreamingResponse(
            iter([content]),
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename=burger_town_summary_{stamp}.json"},
        )

    if fmt == "csv":
        buf = io.StringIO()
        wr = csv.writer(buf)
        wr.writerow(["Burger Town Analytics Summary"])
        wr.writerow(["Exported At (UTC)", payload["exported_at"]])
        wr.writerow(["Exported By", f"{user['name']} ({user['email']})"])
        wr.writerow([])
        wr.writerow(["KPI", "Value"])
        k = data["kpis"]
        for label, val in (
            ("Total Revenue", round(k["revenue"], 2)),
            ("Orders Served", k["orders"]),
            ("Line Items", k["records"]),
            ("Units Sold", k["units"]),
            ("Average Order Value", round(k["aov"], 2)),
            ("Items Per Order", round(k["items_per_order"], 2)),
        ):
            wr.writerow([label, val])

        sections = [
            ("Trend", data["trend"]),
            ("By Outlet", data["by_outlet"]),
            ("By Category", data["by_group"]),
            ("By Order Type", data["by_order_type"]),
            ("By Settlement", data["by_settlement"]),
            ("By Hour", data["by_hour"]),
            ("By Day of Week", data["by_dow"]),
            ("Top 10 Items", data["top_items"]),
        ]
        for title, rows in sections:
            wr.writerow([])
            wr.writerow([title])
            wr.writerow(["Name", "Orders", "Revenue", "Units"])
            for r in rows:
                wr.writerow([r["name"], r["orders"], round(r["revenue"], 2), r["units"]])

        return StreamingResponse(
            iter([buf.getvalue()]),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename=burger_town_summary_{stamp}.csv"},
        )

    wb = Workbook()
    header_fill = PatternFill("solid", fgColor="27613D")
    header_font = Font(bold=True, color="FFFFFF")

    ws = wb.active
    ws.title = "KPIs & Filters"
    ws.append(["Metric", "Value"])
    k = data["kpis"]
    for label, val in (
        ("Exported At (UTC)", payload["exported_at"]),
        ("Exported By", f"{user['name']} ({user['email']})"),
        ("Total Revenue", round(k["revenue"], 2)),
        ("Orders Served", k["orders"]),
        ("Line Items", k["records"]),
        ("Units Sold", k["units"]),
        ("Average Order Value", round(k["aov"], 2)),
        ("Items Per Order", round(k["items_per_order"], 2)),
    ):
        ws.append([label, val])
    ws.append([])
    ws.append(["Applied Filter", "Value"])
    for fk, fv in _filter_summary_rows(filters):
        ws.append([fk, fv])

    sheets = [
        ("Trend", data["trend"]),
        ("By Outlet", data["by_outlet"]),
        ("By Category", data["by_group"]),
        ("By Order Type", data["by_order_type"]),
        ("By Settlement", data["by_settlement"]),
        ("By Hour", data["by_hour"]),
        ("By Day of Week", data["by_dow"]),
        ("Top Items", data["top_items"]),
    ]
    for title, rows in sheets:
        sws = wb.create_sheet(title)
        sws.append(["Name", "Orders", "Revenue", "Units"])
        for cell in sws[1]:
            cell.fill = header_fill
            cell.font = header_font
        for r in rows:
            sws.append([r["name"], r["orders"], round(r["revenue"], 2), r["units"]])
        for col in sws.columns:
            max_len = max(len(str(c.value or "")) for c in col)
            sws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 42)

    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 44

    fd, tmp_path = tempfile.mkstemp(suffix=".xlsx")
    os.close(fd)
    wb.save(tmp_path)
    return FileResponse(
        tmp_path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=f"burger_town_summary_{stamp}.xlsx",
        background=BackgroundTask(os.unlink, tmp_path),
    )


@app.get("/api/export")
def export_data(
    user: dict = Depends(require_export_role),
    format: str = Query("csv", pattern="^(csv|xlsx|json)$"),
    scope: str = Query("lines", pattern="^(lines|orders|summary)$"),
    columns: Optional[str] = None,
    grain: str = "month",
    start: Optional[str] = None,
    end: Optional[str] = None,
    outlet: Optional[str] = None,
    grp: Optional[str] = None,
    order_type: Optional[str] = None,
    settlement: Optional[str] = None,
    item: Optional[str] = None,
    dow: Optional[str] = None,
    hour_start: Optional[int] = Query(None, ge=0, le=23),
    hour_end: Optional[int] = Query(None, ge=0, le=23),
    min_price: Optional[float] = Query(None, ge=0),
    max_price: Optional[float] = Query(None, ge=0),
    min_qty: Optional[int] = Query(None, ge=1),
    max_qty: Optional[int] = Query(None, ge=1),
    min_revenue: Optional[float] = Query(None, ge=0),
    max_revenue: Optional[float] = Query(None, ge=0),
    exclude_free: bool = False,
    q: Optional[str] = None,
    min_order_total: Optional[float] = Query(None, ge=0),
    max_order_total: Optional[float] = Query(None, ge=0),
):
    filters = {
        "start": start, "end": end, "outlet": outlet, "grp": grp,
        "order_type": order_type, "settlement": settlement, "item": item,
        "dow": dow, "hour_start": hour_start, "hour_end": hour_end,
        "min_price": min_price, "max_price": max_price,
        "min_qty": min_qty, "max_qty": max_qty,
        "min_revenue": min_revenue, "max_revenue": max_revenue,
        "exclude_free": exclude_free, "q": q,
        "min_order_total": min_order_total, "max_order_total": max_order_total,
    }
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")

    if scope == "summary":
        data = dashboard_cached(
            start, end, outlet, grp, order_type, settlement,
            item, dow, hour_start, hour_end, min_price, max_price,
            min_qty, max_qty, min_revenue, max_revenue, exclude_free,
            q, min_order_total, max_order_total,
            "month" if grain == "month" else "day",
        )
        return _export_summary(data, format, filters, user, stamp)

    if scope == "orders":
        caps = _schema_caps()
        use_orders = caps["has_orders"] and not _has_line_only_filters(
            grp, item, min_price, max_price, min_qty, max_qty,
            min_revenue, max_revenue, exclude_free, q,
        )
        if use_orders:
            w, a = build_where(
                start, end, outlet, grp, order_type, settlement,
                item, dow, hour_start, hour_end, min_price, max_price,
                min_qty, max_qty, min_revenue, max_revenue, exclude_free,
                q, min_order_total, max_order_total,
                for_orders_table=True,
            )
            cols = _resolve_columns(columns, ORDER_COLUMNS_PREAGG, DEFAULT_ORDER_COLS)
            select_expr = ", ".join(ORDER_COLUMNS_PREAGG[c][0] for c in cols)
            headers = [ORDER_COLUMNS_PREAGG[c][1] for c in cols]
            sql = f"SELECT {select_expr} FROM orders WHERE {w} ORDER BY ts"
        else:
            w, a = build_where(
                start, end, outlet, grp, order_type, settlement,
                item, dow, hour_start, hour_end, min_price, max_price,
                min_qty, max_qty, min_revenue, max_revenue, exclude_free,
                q, min_order_total, max_order_total,
                for_orders_table=False,
            )
            cols = _resolve_columns(columns, ORDER_COLUMNS_GROUPED, DEFAULT_ORDER_COLS)
            select_expr = ", ".join(ORDER_COLUMNS_GROUPED[c][0] for c in cols)
            headers = [ORDER_COLUMNS_GROUPED[c][1] for c in cols]
            sql = f"SELECT {select_expr} FROM lines WHERE {w} GROUP BY bill ORDER BY MIN(ts)"
        fname = f"burger_town_orders_{stamp}.{format}"
        sheet = "Orders"
    else:
        w, a = build_where(
            start, end, outlet, grp, order_type, settlement,
            item, dow, hour_start, hour_end, min_price, max_price,
            min_qty, max_qty, min_revenue, max_revenue, exclude_free,
            q, min_order_total, max_order_total,
            for_orders_table=False,
        )
        cols = _resolve_columns(columns, LINE_COLUMNS, DEFAULT_LINE_COLS)
        select_expr = ", ".join(LINE_COLUMNS[c][0] for c in cols)
        headers = [LINE_COLUMNS[c][1] for c in cols]
        sql = f"SELECT {select_expr} FROM lines WHERE {w} ORDER BY ts"
        fname = f"burger_town_lines_{stamp}.{format}"
        sheet = "Line Items"

    if format == "csv":
        return _stream_csv(sql, a, headers, fname)
    if format == "json":
        return _stream_json_rows(sql, a, headers, fname)
    return _stream_xlsx_table(sql, a, headers, sheet, filters, user, fname)


@app.get("/api/export.csv")
def export_csv_compat(
    user: dict = Depends(require_export_role),
    start: Optional[str] = None,
    end: Optional[str] = None,
    outlet: Optional[str] = None,
    grp: Optional[str] = None,
    order_type: Optional[str] = None,
    settlement: Optional[str] = None,
    item: Optional[str] = None,
    dow: Optional[str] = None,
    hour_start: Optional[int] = Query(None, ge=0, le=23),
    hour_end: Optional[int] = Query(None, ge=0, le=23),
    min_price: Optional[float] = Query(None, ge=0),
    max_price: Optional[float] = Query(None, ge=0),
    min_qty: Optional[int] = Query(None, ge=1),
    max_qty: Optional[int] = Query(None, ge=1),
    min_revenue: Optional[float] = Query(None, ge=0),
    max_revenue: Optional[float] = Query(None, ge=0),
    exclude_free: bool = False,
    q: Optional[str] = None,
    min_order_total: Optional[float] = Query(None, ge=0),
    max_order_total: Optional[float] = Query(None, ge=0),
):
    w, a = build_where(
        start, end, outlet, grp, order_type, settlement,
        item, dow, hour_start, hour_end, min_price, max_price,
        min_qty, max_qty, min_revenue, max_revenue, exclude_free,
        q, min_order_total, max_order_total,
    )
    select_expr = ", ".join(LINE_COLUMNS[c][0] for c in DEFAULT_LINE_COLS)
    headers = [LINE_COLUMNS[c][1] for c in DEFAULT_LINE_COLS]
    sql = f"SELECT {select_expr} FROM lines WHERE {w} ORDER BY ts"
    return _stream_csv(sql, a, headers, "burger_town_export.csv")


if os.path.isdir(DIST):  # production: serve the built SPA from the same service
    app.mount("/", StaticFiles(directory=DIST, html=True), name="spa")
