"""One-time ETL: Excel (300K line items) -> indexed SQLite (lines + pre-aggregated orders).
Usage: python etl.py data/data.xlsx
"""
import pathlib
import sqlite3
import sys

import pandas as pd

src = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "data/data.xlsx")
out = pathlib.Path(__file__).parent / "backend" / "data.db"

df = pd.read_excel(src)
ts = df["Order_Datetime"]
if ts.dtype == object:  # brief says DD-MM-YYYY HH:MM:SS text; the supplied file has real datetimes
    ts = pd.to_datetime(ts, format="%d-%m-%Y %H:%M:%S")

df = pd.DataFrame({
    "bill": df.BillNo.astype("int64"),
    "outlet": df.Outlet_Name.str.strip(),
    "day": ts.dt.strftime("%Y-%m-%d"),
    "hour": ts.dt.hour,
    "dow": ts.dt.dayofweek,  # 0=Mon .. 6=Sun
    "ts": ts.dt.strftime("%Y-%m-%d %H:%M:%S"),
    "grp": df.Group.str.strip(),
    "item": df.Item.str.strip(),
    "order_type": df.Order_Type.str.strip(),
    "settlement": df.Settlement.str.strip(),
    "price": df.Price,
    "qty": df.Quantity,
    "revenue": df.Price * df.Quantity,
})
assert df.isna().sum().sum() == 0 and (df.qty > 0).all()

# Precompute per-order total on each line item so order-total filters avoid GROUP BY subqueries
df["order_total"] = df.groupby("bill")["revenue"].transform("sum")

# Pre-aggregated order summary table (110K rows vs 300K lines) for fast order-level aggregations & exports
orders = (
    df.assign(item_qty=df["item"] + " x" + df["qty"].astype(str))
    .groupby("bill", as_index=False)
    .agg(
        outlet=("outlet", "first"),
        day=("day", "first"),
        hour=("hour", "first"),
        dow=("dow", "first"),
        ts=("ts", "first"),
        order_type=("order_type", "first"),
        settlement=("settlement", "first"),
        line_items=("item", "size"),
        total_units=("qty", "sum"),
        order_revenue=("revenue", "sum"),
        items_summary=("item_qty", "; ".join),
    )
)

out.unlink(missing_ok=True)
con = sqlite3.connect(out)
df.to_sql("lines", con, index=False)
orders.to_sql("orders", con, index=False)

for c in ["day", "outlet", "grp", "order_type", "settlement", "bill", "item", "hour", "dow", "price", "order_total"]:
    con.execute(f"CREATE INDEX ix_{c} ON lines({c})")

for c in ["bill", "day", "outlet", "order_type", "settlement", "hour", "dow", "order_revenue"]:
    con.execute(f"CREATE INDEX ix_ord_{c} ON orders({c})")

con.execute("ANALYZE")
con.commit()
con.close()
print(f"Loaded {len(df):,} rows, {len(orders):,} orders -> {out}")
