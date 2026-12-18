import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from datetime import datetime, timezone
from typing import Optional

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

HERE = os.path.dirname(__file__)
USERS_DB = os.environ.get("USERS_DB_PATH", os.path.join(HERE, "users.db"))
COOKIE_NAME = "bt_token"
TOKEN_TTL_SECONDS = 60 * 60 * 24 * 7  # 7 days
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
VALID_ROLES = ("admin", "analyst", "viewer")

DEMO_ACCOUNTS = (
    ("admin@burgertown.in", "Aarav Mehta", "admin", "BurgerAdmin!2026"),
    ("analyst@burgertown.in", "Priya Sharma", "analyst", "FreshNumbers!2026"),
    ("viewer@burgertown.in", "Rohan Nair", "viewer", "ViewerTaste!2026"),
)


def _get_secret() -> str:
    env_secret = os.environ.get("AUTH_SECRET")
    if env_secret:
        return env_secret
    secret_path = os.path.join(HERE, ".auth_secret")
    if os.path.exists(secret_path):
        with open(secret_path, "r", encoding="utf-8") as fh:
            val = fh.read().strip()
            if val:
                return val
    val = secrets.token_hex(32)
    with open(secret_path, "w", encoding="utf-8") as fh:
        fh.write(val)
    return val


def hash_password(password: str, salt: Optional[bytes] = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
    return f"{salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, digest_hex = stored.split("$", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except ValueError:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
    return hmac.compare_digest(actual, expected)


def _connect() -> sqlite3.Connection:
    con = sqlite3.connect(USERS_DB)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def init_auth_db() -> None:
    os.makedirs(os.path.dirname(USERS_DB) or ".", exist_ok=True)
    con = _connect()
    try:
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'analyst',
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS filter_presets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                filters_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            """
        )
        count = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if count == 0:
            now = datetime.now(timezone.utc).isoformat()
            for email, name, role, raw_pw in DEMO_ACCOUNTS:
                con.execute(
                    "INSERT INTO users (email, name, role, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
                    (email, name, role, hash_password(raw_pw), now),
                )
        con.commit()
    finally:
        con.close()


def _create_token(user: dict) -> str:
    now = int(time.time())
    payload = {
        "sub": str(user["id"]),
        "email": user["email"],
        "name": user["name"],
        "role": user["role"],
        "iat": now,
        "exp": now + TOKEN_TTL_SECONDS,
    }
    return jwt.encode(payload, _get_secret(), algorithm="HS256")


def _set_auth_cookie(response: Response, request: Request, token: str) -> None:
    is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=is_https,
        max_age=TOKEN_TTL_SECONDS,
        path="/",
    )


def _public_user(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "email": row["email"],
        "name": row["name"],
        "role": row["role"],
        "created_at": row["created_at"],
    }


def _extract_token(request: Request) -> Optional[str]:
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return request.cookies.get(COOKIE_NAME)


def require_user(request: Request) -> dict:
    token = _extract_token(request)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")
    try:
        payload = jwt.decode(token, _get_secret(), algorithms=["HS256"])
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired session.")

    con = _connect()
    try:
        row = con.execute("SELECT id, email, name, role, created_at FROM users WHERE id = ?", (user_id,)).fetchone()
    finally:
        con.close()
    if not row:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Account no longer exists.")
    return _public_user(row)


def require_export_role(user: dict = Depends(require_user)) -> dict:
    if user["role"] not in ("admin", "analyst"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Data export requires an Analyst or Admin account.",
        )
    return user


def require_admin(user: dict = Depends(require_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required.")
    return user


class RegisterBody(BaseModel):
    email: str = Field(..., min_length=5, max_length=120)
    name: str = Field(..., min_length=2, max_length=80)
    password: str = Field(..., min_length=8, max_length=128)


class LoginBody(BaseModel):
    email: str = Field(..., min_length=3, max_length=120)
    password: str = Field(..., min_length=1, max_length=128)


class RoleUpdateBody(BaseModel):
    role: str


class PresetCreateBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    filters: dict


auth_router = APIRouter(prefix="/api", tags=["auth"])


@auth_router.post("/auth/register", status_code=status.HTTP_201_CREATED)
def register(body: RegisterBody, request: Request, response: Response):
    email = body.email.strip().lower()
    name = body.name.strip()
    if not EMAIL_RE.match(email):
        raise HTTPException(status_code=422, detail="Please enter a valid email address.")
    if len(name) < 2:
        raise HTTPException(status_code=422, detail="Name must be at least 2 characters.")

    con = _connect()
    try:
        existing = con.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if existing:
            raise HTTPException(status_code=409, detail="An account with this email already exists.")
        now = datetime.now(timezone.utc).isoformat()
        cur = con.execute(
            "INSERT INTO users (email, name, role, password_hash, created_at) VALUES (?, ?, 'analyst', ?, ?)",
            (email, name, hash_password(body.password), now),
        )
        con.commit()
        row = con.execute("SELECT id, email, name, role, created_at FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
    finally:
        con.close()

    user = _public_user(row)
    token = _create_token(user)
    _set_auth_cookie(response, request, token)
    return {"user": user, "token": token}


@auth_router.post("/auth/login")
def login(body: LoginBody, request: Request, response: Response):
    email = body.email.strip().lower()
    con = _connect()
    try:
        row = con.execute(
            "SELECT id, email, name, role, password_hash, created_at FROM users WHERE email = ?",
            (email,),
        ).fetchone()
    finally:
        con.close()

    if not row or not verify_password(body.password, row["password_hash"]):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password.")

    user = _public_user(row)
    token = _create_token(user)
    _set_auth_cookie(response, request, token)
    return {"user": user, "token": token}


@auth_router.post("/auth/logout")
def logout(response: Response):
    response.delete_cookie(key=COOKIE_NAME, path="/")
    return {"ok": True}


@auth_router.get("/auth/me")
def me(user: dict = Depends(require_user)):
    return {"user": user}


@auth_router.get("/auth/users")
def list_users(_: dict = Depends(require_admin)):
    con = _connect()
    try:
        rows = con.execute("SELECT id, email, name, role, created_at FROM users ORDER BY id").fetchall()
    finally:
        con.close()
    return {"users": [_public_user(r) for r in rows]}


@auth_router.patch("/auth/users/{user_id}/role")
def update_role(user_id: int, body: RoleUpdateBody, admin: dict = Depends(require_admin)):
    if body.role not in VALID_ROLES:
        raise HTTPException(status_code=422, detail=f"Role must be one of {', '.join(VALID_ROLES)}.")
    if user_id == admin["id"] and body.role != "admin":
        raise HTTPException(status_code=400, detail="You cannot remove your own admin role.")
    con = _connect()
    try:
        cur = con.execute("UPDATE users SET role = ? WHERE id = ?", (body.role, user_id))
        con.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="User not found.")
        row = con.execute("SELECT id, email, name, role, created_at FROM users WHERE id = ?", (user_id,)).fetchone()
    finally:
        con.close()
    return {"user": _public_user(row)}


@auth_router.get("/presets")
def list_presets(user: dict = Depends(require_user)):
    con = _connect()
    try:
        rows = con.execute(
            "SELECT id, name, filters_json, created_at FROM filter_presets WHERE user_id = ? ORDER BY id DESC",
            (user["id"],),
        ).fetchall()
    finally:
        con.close()
    return {
        "presets": [
            {
                "id": r["id"],
                "name": r["name"],
                "filters": json.loads(r["filters_json"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]
    }


@auth_router.post("/presets", status_code=status.HTTP_201_CREATED)
def create_preset(body: PresetCreateBody, user: dict = Depends(require_user)):
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Preset name cannot be empty.")
    now = datetime.now(timezone.utc).isoformat()
    con = _connect()
    try:
        cur = con.execute(
            "INSERT INTO filter_presets (user_id, name, filters_json, created_at) VALUES (?, ?, ?, ?)",
            (user["id"], name, json.dumps(body.filters), now),
        )
        con.commit()
        preset_id = cur.lastrowid
    finally:
        con.close()
    return {"preset": {"id": preset_id, "name": name, "filters": body.filters, "created_at": now}}


@auth_router.delete("/presets/{preset_id}")
def delete_preset(preset_id: int, user: dict = Depends(require_user)):
    con = _connect()
    try:
        cur = con.execute(
            "DELETE FROM filter_presets WHERE id = ? AND user_id = ?",
            (preset_id, user["id"]),
        )
        con.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Preset not found.")
    finally:
        con.close()
    return {"ok": True}
