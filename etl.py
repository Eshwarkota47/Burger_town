"""One-time ETL: Excel (300K line items) -> indexed SQLite. Usage: python etl.py data/data.xlsx"""
import sqlite3, sys, pathlib, pandas as pd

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
out.unlink(missing_ok=True)
con = sqlite3.connect(out)
df.to_sql("lines", con, index=False)
for c in ["day", "outlet", "grp", "order_type", "settlement", "bill", "item", "hour", "dow", "price"]:
    con.execute(f"CREATE INDEX ix_{c} ON lines({c})")
con.execute("ANALYZE"); con.commit(); con.close()
print(f"Loaded {len(df):,} rows, {df.bill.nunique():,} orders -> {out}")
