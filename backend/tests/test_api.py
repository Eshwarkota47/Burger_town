import csv
import io
import json
import os
import sqlite3
import sys
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture()
def client(tmp_path, monkeypatch):
    data_db = tmp_path / "test_data.db"
    users_db = tmp_path / "test_users.db"

    con = sqlite3.connect(data_db)
    con.execute(
        """
        CREATE TABLE lines (
            bill INTEGER,
            outlet TEXT,
            day TEXT,
            hour INTEGER,
            dow INTEGER,
            ts TEXT,
            grp TEXT,
            item TEXT,
            order_type TEXT,
            settlement TEXT,
            price REAL,
            qty INTEGER,
            revenue REAL
        )
        """
    )
    rows = [
        (1001, "Indiranagar", "2026-01-05", 12, 0, "2026-01-05 12:15:00", "Burgers", "Double Chicken Burger", "Dine-In", "Cash/Card/Coupon", 250.0, 2, 500.0),
        (1001, "Indiranagar", "2026-01-05", 12, 0, "2026-01-05 12:15:00", "Extras", "Mayo Dip", "Dine-In", "Cash/Card/Coupon", 0.0, 1, 0.0),
        (1002, "Koramangala", "2026-01-10", 20, 5, "2026-01-10 20:30:00", "Combos", "Family Feast Combo", "Delivery", "SwiggyPay", 599.0, 1, 599.0),
        (1003, "MG Road", "2026-02-14", 21, 5, "2026-02-14 21:05:00", "Drinks", "Cold Coffee", "Takeaway", "ZomatoPay", 120.0, 3, 360.0),
    ]
    con.executemany("INSERT INTO lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    con.commit()
    con.close()

    monkeypatch.setenv("DATA_DB_PATH", str(data_db))
    monkeypatch.setenv("USERS_DB_PATH", str(users_db))
    monkeypatch.setenv("AUTH_SECRET", "test-secret-key-for-pytest-only-32bytes")

    from backend import auth, main

    main.clear_caches()
    auth.init_auth_db()
    with TestClient(main.app) as c:
        yield c


def _login(client: TestClient, email: str, password: str) -> str:
    res = client.post("/api/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200
    return res.json()["token"]


def test_health_and_unauthenticated_protection(client):
    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.get("/api/meta").status_code == 200
    assert client.get("/api/dashboard").status_code == 401
    assert client.get("/api/export").status_code == 401
    assert client.get("/api/export.csv").status_code == 401
    assert client.get("/api/presets").status_code == 401
    assert client.get("/api/auth/me").status_code == 401


def test_register_login_logout_and_me(client):
    reg = client.post(
        "/api/auth/register",
        json={"email": "new.analyst@burgertown.in", "name": "New Analyst", "password": "StrongPassword!1"},
    )
    assert reg.status_code == 201
    body = reg.json()
    assert body["user"]["role"] == "analyst"
    assert body["token"]

    dup = client.post(
        "/api/auth/register",
        json={"email": "new.analyst@burgertown.in", "name": "Dup", "password": "StrongPassword!1"},
    )
    assert dup.status_code == 409

    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "new.analyst@burgertown.in"

    client.post("/api/auth/logout")
    assert client.get("/api/auth/me").status_code == 401


def test_rbac_viewer_analyst_admin(client):
    viewer_tok = _login(client, "viewer@burgertown.in", "ViewerTaste!2026")
    assert client.get("/api/dashboard", headers={"Authorization": f"Bearer {viewer_tok}"}).status_code == 200
    assert client.get("/api/export", headers={"Authorization": f"Bearer {viewer_tok}"}).status_code == 403
    assert client.get("/api/export.csv", headers={"Authorization": f"Bearer {viewer_tok}"}).status_code == 403
    assert client.get("/api/auth/users", headers={"Authorization": f"Bearer {viewer_tok}"}).status_code == 403

    admin_tok = _login(client, "admin@burgertown.in", "BurgerAdmin!2026")
    users_res = client.get("/api/auth/users", headers={"Authorization": f"Bearer {admin_tok}"})
    assert users_res.status_code == 200
    users = users_res.json()["users"]
    viewer_id = next(u["id"] for u in users if u["email"] == "viewer@burgertown.in")

    promote = client.patch(
        f"/api/auth/users/{viewer_id}/role",
        json={"role": "analyst"},
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert promote.status_code == 200
    assert promote.json()["user"]["role"] == "analyst"


def test_advanced_filters(client):
    tok = _login(client, "analyst@burgertown.in", "FreshNumbers!2026")
    hdr = {"Authorization": f"Bearer {tok}"}

    meta = client.get("/api/meta", headers=hdr).json()
    assert meta["total_records"] == 4
    assert len(meta["item"]) == 4

    # Exclude free dip item
    d = client.get("/api/dashboard?exclude_free=true", headers=hdr).json()
    assert d["kpis"]["records"] == 3
    assert d["kpis"]["revenue"] == 1459.0

    # Weekend filter (dow=5 is Saturday)
    wknd = client.get("/api/dashboard?dow=5", headers=hdr).json()
    assert wknd["kpis"]["orders"] == 2
    assert wknd["kpis"]["revenue"] == 959.0

    # Hour range filter (dinner >= 20)
    dinner = client.get("/api/dashboard?hour_start=20&hour_end=23", headers=hdr).json()
    assert dinner["kpis"]["orders"] == 2

    # Search by bill number
    bill_search = client.get("/api/dashboard?q=1001", headers=hdr).json()
    assert bill_search["kpis"]["orders"] == 1
    assert bill_search["kpis"]["records"] == 2

    # Order total filter (>= 550 should only match bill 1002 = 599)
    big = client.get("/api/dashboard?min_order_total=550", headers=hdr).json()
    assert big["kpis"]["orders"] == 1
    assert big["kpis"]["revenue"] == 599.0


def test_presets_lifecycle(client):
    tok = _login(client, "analyst@burgertown.in", "FreshNumbers!2026")
    hdr = {"Authorization": f"Bearer {tok}"}

    created = client.post(
        "/api/presets",
        json={"name": "Weekend Combos", "filters": {"dow": [5, 6], "grp": ["Combos"]}},
        headers=hdr,
    )
    assert created.status_code == 201
    preset_id = created.json()["preset"]["id"]

    listed = client.get("/api/presets", headers=hdr).json()["presets"]
    assert len(listed) == 1
    assert listed[0]["name"] == "Weekend Combos"

    deleted = client.delete(f"/api/presets/{preset_id}", headers=hdr)
    assert deleted.status_code == 200
    assert client.get("/api/presets", headers=hdr).json()["presets"] == []


def test_exports_csv_json_xlsx(client):
    tok = _login(client, "analyst@burgertown.in", "FreshNumbers!2026")
    hdr = {"Authorization": f"Bearer {tok}"}

    # CSV lines with custom columns + filter
    csv_res = client.get("/api/export?scope=lines&format=csv&columns=bill,item,revenue&exclude_free=true", headers=hdr)
    assert csv_res.status_code == 200
    parsed = list(csv.reader(io.StringIO(csv_res.text)))
    assert parsed[0] == ["BillNo", "Item", "Revenue"]
    assert len(parsed) == 4  # header + 3 paid lines

    # JSON orders scope
    json_res = client.get("/api/export?scope=orders&format=json", headers=hdr)
    assert json_res.status_code == 200
    orders = json.loads(json_res.text)
    assert len(orders) == 3
    assert orders[0]["BillNo"] == 1001
    assert orders[0]["Order_Revenue"] == 500.0

    # XLSX summary scope
    xlsx_res = client.get("/api/export?scope=summary&format=xlsx", headers=hdr)
    assert xlsx_res.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_res.content))
    assert "KPIs & Filters" in wb.sheetnames
    assert "By Outlet" in wb.sheetnames

    # XLSX lines scope
    xlsx_lines = client.get("/api/export?scope=lines&format=xlsx&columns=bill,outlet,revenue", headers=hdr)
    assert xlsx_lines.status_code == 200
    wb2 = openpyxl.load_workbook(io.BytesIO(xlsx_lines.content))
    assert "Line Items" in wb2.sheetnames

    # Invalid column rejected
    bad_col = client.get("/api/export?scope=lines&format=csv&columns=nonexistent", headers=hdr)
    assert bad_col.status_code == 422


def test_caching_etag_and_cache_endpoints(client):
    tok = _login(client, "analyst@burgertown.in", "FreshNumbers!2026")
    hdr = {"Authorization": f"Bearer {tok}"}

    # First call for a new filter slice -> MISS
    r1 = client.get("/api/dashboard?outlet=Indiranagar&grain=month", headers=hdr)
    assert r1.status_code == 200
    assert r1.headers["x-cache"] == "MISS"
    etag = r1.headers["etag"]

    # Second identical call -> HIT and conditional ETag -> 304
    r2 = client.get("/api/dashboard?outlet=Indiranagar&grain=month", headers=hdr)
    assert r2.status_code == 200
    assert r2.headers["x-cache"] == "HIT"

    r3 = client.get("/api/dashboard?outlet=Indiranagar&grain=month", headers={**hdr, "If-None-Match": etag})
    assert r3.status_code == 304

    # Switching grain reuses core stats cache while computing only trend
    r4 = client.get("/api/dashboard?outlet=Indiranagar&grain=day", headers=hdr)
    assert r4.status_code == 200
    assert r4.headers["x-cache"] == "MISS"  # trend was a miss; core was a hit

    stats = client.get("/api/cache/stats", headers=hdr)
    assert stats.status_code == 200
    core_stats = next(c for c in stats.json()["caches"] if c["name"] == "dashboard_core")
    assert core_stats["hits"] >= 3

    # Cache clear requires admin
    assert client.post("/api/cache/clear", headers=hdr).status_code == 403
    admin_tok = _login(client, "admin@burgertown.in", "BurgerAdmin!2026")
    assert client.post("/api/cache/clear", headers={"Authorization": f"Bearer {admin_tok}"}).status_code == 200
