import csv
import io
import json
import os
import sqlite3
import tempfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from functools import lru_cache
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from starlette.background import BackgroundTask

try:
    from backend.auth import auth_router, init_auth_db, require_export_role, require_user
except ImportError:
    from auth import auth_router, init_auth_db, require_export_role, require_user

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

ORDER_COLUMNS = {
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
DEFAULT_ORDER_COLS = ["bill", "outlet", "ts", "order_type", "settlement", "line_items", "total_units", "order_revenue", "items_summary"]


def db_path() -> str:
    return os.environ.get("DATA_DB_PATH", os.path.join(HERE, "data.db"))


def query(sql: str, args: tuple = ()) -> list[dict]:
    con = sqlite3.connect(f"file:{db_path()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute(sql, args)]
    finally:
        con.close()


def _parse_csv_list(val: Optional[str]) -> list[str]:
    if not val:
        return []
    return [part.strip() for part in val.split(",") if part.strip()]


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
) -> tuple[str, tuple]:
    """Build a parameterised SQL WHERE clause across basic and advanced filters."""
    w: list[str] = ["1=1"]
    a: list = []

    if start:
        w.append("day >= ?")
        a.append(start)
    if end:
        w.append("day <= ?")
        a.append(end)

    for col, val in (
        ("outlet", outlet),
        ("grp", grp),
        ("order_type", order_type),
        ("settlement", settlement),
        ("item", item),
    ):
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


@lru_cache(maxsize=1)
def meta_cached() -> dict:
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


@lru_cache(maxsize=256)
def dashboard_cached(
    start: Optional[str],
    end: Optional[str],
    outlet: Optional[str],
    grp: Optional[str],
    order_type: Optional[str],
    settlement: Optional[str],
    item: Optional[str],
    dow: Optional[str],
    hour_start: Optional[int],
    hour_end: Optional[int],
    min_price: Optional[float],
    max_price: Optional[float],
    min_qty: Optional[int],
    max_qty: Optional[int],
    min_revenue: Optional[float],
    max_revenue: Optional[float],
    exclude_free: bool,
    q: Optional[str],
    min_order_total: Optional[float],
    max_order_total: Optional[float],
    grain: str,
) -> dict:
    w, a = build_where(
        start, end, outlet, grp, order_type, settlement,
        item, dow, hour_start, hour_end, min_price, max_price,
        min_qty, max_qty, min_revenue, max_revenue, exclude_free,
        q, min_order_total, max_order_total,
    )
    m = "COUNT(DISTINCT bill) orders, SUM(revenue) revenue, SUM(qty) units"
    k = query(f"SELECT COUNT(*) records, {m} FROM lines WHERE {w}", a)[0]
    k["revenue"] = k["revenue"] or 0
    k["units"] = k["units"] or 0
    k["aov"] = k["revenue"] / k["orders"] if k["orders"] else 0
    k["items_per_order"] = (k["records"] / k["orders"]) if k["orders"] else 0

    by = lambda col, extra="": query(f"SELECT {col} name, {m} FROM lines WHERE {w} GROUP BY {col} {extra}", a)
    key = "substr(day,1,7)" if grain == "month" else "day"

    dow_rows = query(f"SELECT dow, {m} FROM lines WHERE {w} GROUP BY dow ORDER BY dow", a)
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
        "trend": by(key, "ORDER BY name"),
        "by_outlet": by("outlet", "ORDER BY revenue DESC"),
        "by_group": by("grp", "ORDER BY revenue DESC"),
        "by_order_type": by("order_type", "ORDER BY revenue DESC"),
        "by_settlement": by("settlement", "ORDER BY revenue DESC"),
        "by_hour": by("hour", "ORDER BY name"),
        "by_dow": by_dow,
        "top_items": by("item", "ORDER BY revenue DESC LIMIT 10"),
    }


def clear_caches() -> None:
    meta_cached.cache_clear()
    dashboard_cached.cache_clear()


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_auth_db()
    if os.path.exists(db_path()):
        meta_cached()
        for g in ("month", "day"):
            dashboard_cached(
                None, None, None, None, None, None,
                None, None, None, None, None, None,
                None, None, None, None, False, None,
                None, None, g,
            )
    yield


app = FastAPI(title="Burger Town Analytics", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=500)
app.include_router(auth_router)


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/meta")
def meta(_: dict = Depends(require_user)):
    return meta_cached()


@app.get("/api/dashboard")
def dashboard(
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
    return dashboard_cached(
        start, end, outlet, grp, order_type, settlement,
        item, dow, hour_start, hour_end, min_price, max_price,
        min_qty, max_qty, min_revenue, max_revenue, exclude_free,
        q, min_order_total, max_order_total,
        "month" if grain == "month" else "day",
    )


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
        con = sqlite3.connect(f"file:{db_path()}?mode=ro", uri=True)
        try:
            cur = con.execute(sql, args)
            buf = io.StringIO()
            wr = csv.writer(buf)
            wr.writerow(headers)
            yield buf.getvalue()
            while chunk := cur.fetchmany(5000):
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
        con = sqlite3.connect(f"file:{db_path()}?mode=ro", uri=True)
        try:
            cur = con.execute(sql, args)
            yield "[\n"
            first = True
            while chunk := cur.fetchmany(5000):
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
    con = sqlite3.connect(f"file:{db_path()}?mode=ro", uri=True)
    try:
        cur = con.execute(sql, args)
        while chunk := cur.fetchmany(5000):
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

    # xlsx summary workbook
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

    w, a = build_where(
        start, end, outlet, grp, order_type, settlement,
        item, dow, hour_start, hour_end, min_price, max_price,
        min_qty, max_qty, min_revenue, max_revenue, exclude_free,
        q, min_order_total, max_order_total,
    )

    if scope == "orders":
        cols = _resolve_columns(columns, ORDER_COLUMNS, DEFAULT_ORDER_COLS)
        select_expr = ", ".join(ORDER_COLUMNS[c][0] for c in cols)
        headers = [ORDER_COLUMNS[c][1] for c in cols]
        sql = f"SELECT {select_expr} FROM lines WHERE {w} GROUP BY bill ORDER BY MIN(ts)"
        fname = f"burger_town_orders_{stamp}.{format}"
        sheet = "Orders"
    else:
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
