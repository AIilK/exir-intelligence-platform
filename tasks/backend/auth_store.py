"""Authentication, PBKDF2 password hashing, session management, EXIR SSO bridge, and RBAC helpers."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

from config import FINANCE_API_URL, SESSION_TTL_DAYS
from db import utc_now_iso

ROLES: tuple[str, ...] = ("viewer", "member", "dept_manager", "executive", "admin")

ROLE_LEVEL: dict[str, int] = {
    "viewer": 1,
    "member": 2,
    "dept_manager": 3,
    "executive": 4,
    "admin": 5,
}

ROLE_LABELS_FA: dict[str, str] = {
    "admin": "مدیر سیستم",
    "executive": "مدیرعامل / مدیر ارشد",
    "dept_manager": "مدیر دپارتمان",
    "member": "کارشناس",
    "viewer": "مشاهده‌گر",
}


def hash_password(password: str) -> str:
    """Hash a password with PBKDF2-HMAC-SHA256 and a random 16-byte salt."""
    salt = secrets.token_hex(16)
    iterations = 200_000
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
    return f"pbkdf2_sha256${iterations}${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored PBKDF2-HMAC-SHA256 hash."""
    try:
        algo, iter_str, salt, hex_hash = stored_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
    except ValueError:
        return False

    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
    return hmac.compare_digest(dk.hex(), hex_hash)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def serialize_user(row: sqlite3.Row | dict[str, Any] | None) -> dict[str, Any] | None:
    """Convert a user DB row into a safe dict without password_hash."""
    if row is None:
        return None
    d = dict(row)
    d.pop("password_hash", None)
    d["is_active"] = bool(d.get("is_active", 1))
    d["role_label_fa"] = ROLE_LABELS_FA.get(d.get("role", "member"), d.get("role", ""))
    return d


def create_session(
    conn: sqlite3.Connection,
    user_id: int,
    ttl_days: int = SESSION_TTL_DAYS,
) -> str:
    """Create a persistent session row and return the raw bearer/cookie token."""
    raw_token = secrets.token_urlsafe(32)
    token_hash = _hash_token(raw_token)
    now = datetime.now(timezone.utc)
    expires_at = (now + timedelta(days=ttl_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute(
        "INSERT INTO sessions (token_hash, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
        (token_hash, user_id, expires_at, now.strftime("%Y-%m-%dT%H:%M:%SZ")),
    )
    return raw_token


def get_user_by_session(conn: sqlite3.Connection, raw_token: str | None) -> dict[str, Any] | None:
    """Look up an active user by raw session token; return None if missing or expired."""
    if not raw_token:
        return None
    token_hash = _hash_token(raw_token)
    row = conn.execute(
        """
        SELECT u.*, s.expires_at, d.key AS department_key, d.name_fa AS department_name_fa
        FROM sessions s
        JOIN users u ON u.id = s.user_id
        LEFT JOIN departments d ON d.id = u.department_id
        WHERE s.token_hash = ?
        """,
        (token_hash,),
    ).fetchone()
    if row is None:
        return None
    if not row["is_active"]:
        return None
    now_iso = utc_now_iso()
    if row["expires_at"] < now_iso:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
        return None
    user_dict = serialize_user(row)
    if user_dict is not None:
        user_dict.pop("expires_at", None)
    return user_dict


def delete_session(conn: sqlite3.Connection, raw_token: str | None) -> None:
    """Invalidate a session token."""
    if not raw_token:
        return
    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash_token(raw_token),))


def _try_exir_sso_login(username: str, password: str) -> dict[str, Any] | None:
    """Attempt SSO login against EXIR Finance API (port 8010). Returns user payload or None."""
    url = f"{FINANCE_API_URL}/api/v1/auth/login"
    payload = json.dumps({"username": username, "password": password}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                if isinstance(data, dict) and (data.get("user") or data.get("username")):
                    return data.get("user", data)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError, OSError):
        return None
    return None


def authenticate_user(
    conn: sqlite3.Connection,
    username: str,
    password: str,
) -> dict[str, Any] | None:
    """Authenticate via EXIR SSO first (if online) and fall back to local users table."""
    uname = username.strip()
    if not uname or not password:
        return None

    # 1. Try EXIR Finance SSO bridge
    sso_user = _try_exir_sso_login(uname, password)
    if sso_user is not None:
        existing = conn.execute(
            """
            SELECT u.*, d.key AS department_key, d.name_fa AS department_name_fa
            FROM users u
            LEFT JOIN departments d ON d.id = u.department_id
            WHERE u.username = ?
            """,
            (uname,),
        ).fetchone()
        now = utc_now_iso()
        if existing is not None:
            if not existing["is_active"]:
                return None
            return serialize_user(existing)
        # Auto-provision SSO user locally as member
        full_name = sso_user.get("full_name") or sso_user.get("name") or uname
        email = sso_user.get("email") or ""
        role = sso_user.get("role") if sso_user.get("role") in ROLES else "member"
        cur = conn.execute(
            """
            INSERT INTO users (username, full_name, email, role, department_id, avatar_color, password_hash, auth_source, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, NULL, '#0EA5E9', ?, 'exir_sso', 1, ?, ?)
            """,
            (uname, full_name, email, role, hash_password(secrets.token_hex(16)), now, now),
        )
        new_row = conn.execute(
            """
            SELECT u.*, d.key AS department_key, d.name_fa AS department_name_fa
            FROM users u
            LEFT JOIN departments d ON d.id = u.department_id
            WHERE u.id = ?
            """,
            (cur.lastrowid,),
        ).fetchone()
        return serialize_user(new_row)

    # 2. Local fallback authentication
    row = conn.execute(
        """
        SELECT u.*, d.key AS department_key, d.name_fa AS department_name_fa
        FROM users u
        LEFT JOIN departments d ON d.id = u.department_id
        WHERE u.username = ?
        """,
        (uname,),
    ).fetchone()
    if row is None or not row["is_active"]:
        return None
    if not verify_password(password, row["password_hash"]):
        return None
    return serialize_user(row)


# ---------------------------------------------------------------------------
# RBAC Permission Helpers
# ---------------------------------------------------------------------------

def has_role_at_least(user: dict[str, Any] | None, min_role: str) -> bool:
    """Return True if user's role is >= min_role in the RBAC hierarchy."""
    if not user:
        return False
    return ROLE_LEVEL.get(user.get("role", ""), 0) >= ROLE_LEVEL.get(min_role, 99)


def can_manage_users(user: dict[str, Any] | None) -> bool:
    """Admins and executives can manage users/roles; dept_managers can view/manage dept members."""
    return has_role_at_least(user, "dept_manager")


def can_edit_workflow(user: dict[str, Any] | None) -> bool:
    """Admins, executives, and dept_managers can customize workflows."""
    return has_role_at_least(user, "dept_manager")


def can_create_or_edit_items(user: dict[str, Any] | None) -> bool:
    """Any authenticated user with role >= member can create/edit work items."""
    return has_role_at_least(user, "member")


def can_approve_item(user: dict[str, Any] | None, item: dict[str, Any] | None = None) -> bool:
    """Managers (dept_manager for their dept), executives, and admins can approve/reject."""
    if not user:
        return False
    role = user.get("role", "")
    if role in ("admin", "executive"):
        return True
    if role == "dept_manager":
        if item is None:
            return True
        return user.get("department_id") in (None, item.get("department_id"))
    return False
