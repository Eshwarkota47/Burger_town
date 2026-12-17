import csv, io, os, sqlite3
from functools import lru_cache
from typing import Optional
from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles

HERE = os.path.dirname(__file__)
DB = os.path.join(HERE, "data.db")
DIST = os.path.join(HERE, "..", "frontend", "dist")
app = FastAPI(title="Burger Town Analytics")
app.add_middleware(GZipMiddleware, minimum_size=500)


def query(sql, args=()):
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute(sql, args)]
    finally:
        con.close()


def where(start, end, outlet, grp, order_type, settlement):
    """Build a parameterised WHERE clause. Multi-select filters arrive as comma-separated strings."""
    w, a = ["1=1"], []
    if start: w.append("day >= ?"); a.append(start)
    if end: w.append("day <= ?"); a.append(end)
    for col, val in (("outlet", outlet), ("grp", grp), ("order_type", order_type), ("settlement", settlement)):
        if val:
            vals = val.split(",")
            w.append(f"{col} IN ({','.join('?' * len(vals))})"); a += vals
    return " AND ".join(w), tuple(a)


@lru_cache(maxsize=1)
def meta_cached():
    r = query("SELECT MIN(day) mn, MAX(day) mx, COUNT(*) n FROM lines")[0]
    opts = {c: [x[c] for x in query(f"SELECT DISTINCT {c} FROM lines ORDER BY {c}")]
            for c in ("outlet", "grp", "order_type", "settlement")}
    return {"min_date": r["mn"], "max_date": r["mx"], "total_records": r["n"], **opts}


@app.on_event("startup")
def warm():  # precompute the default (unfiltered) views so the first visitor gets a cached response
    meta_cached()
    for g in ("month", "day"):
        dashboard_cached(None, None, None, None, None, None, g)


@app.get("/api/meta")
def meta():
    return meta_cached()


@lru_cache(maxsize=256)  # filters repeat constantly; data is read-only so no invalidation needed
def dashboard_cached(start, end, outlet, grp, order_type, settlement, grain):
    w, a = where(start, end, outlet, grp, order_type, settlement)
    m = "COUNT(DISTINCT bill) orders, SUM(revenue) revenue, SUM(qty) units"
    k = query(f"SELECT COUNT(*) records, {m} FROM lines WHERE {w}", a)[0]
    k["aov"] = (k["revenue"] or 0) / k["orders"] if k["orders"] else 0
    k["items_per_order"] = (k["records"] / k["orders"]) if k["orders"] else 0
    by = lambda col, extra="": query(f"SELECT {col} name, {m} FROM lines WHERE {w} GROUP BY {col} {extra}", a)
    key = "substr(day,1,7)" if grain == "month" else "day"
    return {
        "kpis": k,
        "trend": by(key, "ORDER BY name"),
        "by_outlet": by("outlet", "ORDER BY revenue DESC"),
        "by_group": by("grp", "ORDER BY revenue DESC"),
        "by_order_type": by("order_type", "ORDER BY revenue DESC"),
        "by_settlement": by("settlement", "ORDER BY revenue DESC"),
        "by_hour": by("hour", "ORDER BY name"),
        "top_items": by("item", "ORDER BY revenue DESC LIMIT 10"),
    }


@app.get("/api/dashboard")
def dashboard(start: Optional[str] = None, end: Optional[str] = None, outlet: Optional[str] = None,
              grp: Optional[str] = None, order_type: Optional[str] = None,
              settlement: Optional[str] = None, grain: str = "day"):
    return dashboard_cached(start, end, outlet, grp, order_type, settlement, "month" if grain == "month" else "day")


@app.get("/api/export.csv")
def export(start: Optional[str] = None, end: Optional[str] = None, outlet: Optional[str] = None,
           grp: Optional[str] = None, order_type: Optional[str] = None, settlement: Optional[str] = None):
    w, a = where(start, end, outlet, grp, order_type, settlement)

    def rows():  # streamed so a full export never sits in memory
        con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        cur = con.execute(f"SELECT bill, outlet, ts, grp, item, order_type, settlement, price, qty, revenue "
                          f"FROM lines WHERE {w} ORDER BY ts", a)
        buf = io.StringIO(); wr = csv.writer(buf)
        wr.writerow(["BillNo", "Outlet", "Order_Datetime", "Group", "Item", "Order_Type", "Settlement", "Price", "Quantity", "Revenue"])
        yield buf.getvalue()
        while chunk := cur.fetchmany(5000):
            buf.seek(0); buf.truncate(); wr.writerows(chunk); yield buf.getvalue()
        con.close()

    return StreamingResponse(rows(), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=burger_town_export.csv"})


if os.path.isdir(DIST):  # production: serve the built SPA from the same service
    app.mount("/", StaticFiles(directory=DIST, html=True), name="spa")
