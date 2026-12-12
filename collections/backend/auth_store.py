"""User, role, and session store for the standalone Collections platform."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from db import connect, utc_now_iso

ROLE_LABELS: dict[str, str] = {
    "admin": "مدیر سیستم",
    "finance_manager": "مدیر مالی",
    "officer": "کارشناس وصول",
}
VALID_ROLES = set(ROLE_LABELS.keys())
SESSION_TTL_DAYS = 7
PBKDF2_ITERATIONS = 120_000
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{3,60}$")


def _hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def _verify_password(password: str, stored: str | None) -> bool:
    if not stored or "$" not in stored:
        return False
    parts = stored.split("$", 2)
    if len(parts) != 3 or parts[0] != "pbkdf2_sha256":
        return False
    _, salt, expected_hex = parts
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), PBKDF2_ITERATIONS)
    return hmac.compare_digest(dk.hex(), expected_hex)


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _row_to_user(row: sqlite3.Row) -> dict[str, Any]:
    role = row["role"] if row["role"] in VALID_ROLES else "officer"
    return {
        "id": int(row["id"]),
        "username": row["username"],
        "full_name": row["full_name"],
        "role": role,
        "role_label": ROLE_LABELS.get(role, role),
        "is_admin": role == "admin",
        "auth_source": row["auth_source"],
        "is_active": bool(row["is_active"]),
        "created_by": row["created_by"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


class AuthStore:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)

    def _conn(self) -> sqlite3.Connection:
        return connect(self.db_path)

    # ------------------------------------------------------------ Exir user sync & finance bridge
    def sync_exir_user(
        self,
        exir_user: dict[str, Any],
        exir_token: str | None = None,
        modules: list[str] | None = None,
    ) -> dict[str, Any]:
        username = str(exir_user.get("username") or "").strip().lower()
        if not username:
            raise ValueError("نام کاربری اکسیر معتبر نیست.")
        full_name = str(exir_user.get("full_name") or username).strip() or username
        is_exir_admin = bool(exir_user.get("is_admin"))
        now = utc_now_iso()

        conn = self._conn()
        try:
            with conn:
                existing = conn.execute(
                    "SELECT * FROM collection_users WHERE username = ?", (username,)
                ).fetchone()
                if existing:
                    # Preserve the role explicitly assigned in Collections!
                    conn.execute(
                        """
                        UPDATE collection_users
                        SET full_name = COALESCE(NULLIF(?, ''), full_name),
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (full_name if existing["auth_source"] == "exir" else "", now, existing["id"]),
                    )
                    user_id = int(existing["id"])
                else:
                    role = "admin" if is_exir_admin else "officer"
                    cur = conn.execute(
                        """
                        INSERT INTO collection_users(
                            username, full_name, password_hash, role, auth_source,
                            is_active, created_by, created_at, updated_at
                        ) VALUES (?, ?, NULL, ?, 'exir', 1, 'exir_sso', ?, ?)
                        """,
                        (username, full_name, role, now, now),
                    )
                    user_id = int(cur.lastrowid)

                mods = set(modules or exir_user.get("modules") or [])
                if exir_token and (is_exir_admin or "management" in mods or "customers" in mods):
                    conn.execute(
                        """
                        INSERT INTO app_settings(key, value, updated_at)
                        VALUES ('finance_bridge_token', ?, ?)
                        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                        """,
                        (exir_token, now),
                    )
                row = conn.execute("SELECT * FROM collection_users WHERE id = ?", (user_id,)).fetchone()
                return _row_to_user(row)
        finally:
            conn.close()

    def get_finance_bridge_token(self) -> str | None:
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT value FROM app_settings WHERE key = 'finance_bridge_token'"
            ).fetchone()
            return row["value"] if row else None
        finally:
            conn.close()

    # ------------------------------------------------------------ local authentication & sessions
    def authenticate_local(self, username: str, password: str) -> dict[str, Any] | None:
        uname = str(username or "").strip().lower()
        if not uname or not password:
            return None
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT * FROM collection_users WHERE username = ? AND is_active = 1",
                (uname,),
            ).fetchone()
            if not row or not row["password_hash"]:
                return None
            if not _verify_password(password, row["password_hash"]):
                return None
            return _row_to_user(row)
        finally:
            conn.close()

    def create_session(self, user_id: int, exir_token: str | None = None) -> str:
        raw_token = secrets.token_urlsafe(32)
        token_hash = _hash_token(raw_token)
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat(timespec="seconds")
        expires = (now_dt + timedelta(days=SESSION_TTL_DAYS)).isoformat(timespec="seconds")
        conn = self._conn()
        try:
            with conn:
                conn.execute("DELETE FROM collection_sessions WHERE expires_at <= ?", (now,))
                conn.execute(
                    """
                    INSERT INTO collection_sessions(token_hash, user_id, exir_token, expires_at, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (token_hash, user_id, exir_token, expires, now),
                )
            return raw_token
        finally:
            conn.close()

    def get_session_user(self, raw_token: str | None) -> dict[str, Any] | None:
        if not raw_token:
            return None
        token_hash = _hash_token(raw_token)
        now = utc_now_iso()
        conn = self._conn()
        try:
            row = conn.execute(
                """
                SELECT s.exir_token, s.expires_at, u.*
                FROM collection_sessions s
                JOIN collection_users u ON u.id = s.user_id
                WHERE s.token_hash = ? AND s.expires_at > ? AND u.is_active = 1
                """,
                (token_hash, now),
            ).fetchone()
            if not row:
                return None
            return {"user": _row_to_user(row), "exir_token": row["exir_token"]}
        finally:
            conn.close()

    def delete_session(self, raw_token: str | None) -> None:
        if not raw_token:
            return
        token_hash = _hash_token(raw_token)
        conn = self._conn()
        try:
            with conn:
                conn.execute("DELETE FROM collection_sessions WHERE token_hash = ?", (token_hash,))
        finally:
            conn.close()

    # ------------------------------------------------------------ user management (admin)
    def list_users(self) -> list[dict[str, Any]]:
        conn = self._conn()
        try:
            rows = conn.execute(
                """
                SELECT * FROM collection_users
                ORDER BY
                    CASE role WHEN 'admin' THEN 0 WHEN 'finance_manager' THEN 1 ELSE 2 END,
                    is_active DESC,
                    full_name ASC
                """
            ).fetchall()
            return [_row_to_user(r) for r in rows]
        finally:
            conn.close()

    def list_active_assignees(self) -> list[dict[str, Any]]:
        conn = self._conn()
        try:
            rows = conn.execute(
                """
                SELECT username, full_name, role
                FROM collection_users
                WHERE is_active = 1
                ORDER BY
                    CASE role WHEN 'officer' THEN 0 WHEN 'finance_manager' THEN 1 ELSE 2 END,
                    full_name ASC
                """
            ).fetchall()
            return [
                {
                    "username": r["username"],
                    "full_name": r["full_name"],
                    "role": r["role"],
                    "role_label": ROLE_LABELS.get(r["role"], r["role"]),
                }
                for r in rows
            ]
        finally:
            conn.close()

    def create_local_user(
        self,
        *,
        username: str,
        full_name: str,
        password: str,
        role: str,
        actor_username: str,
    ) -> dict[str, Any]:
        uname = str(username or "").strip().lower()
        if not USERNAME_RE.match(uname):
            raise ValueError("نام کاربری باید ۳ تا ۶۰ کاراکتر انگلیسی، عدد یا . _ - باشد.")
        fname = str(full_name or "").strip()
        if len(fname) < 2:
            raise ValueError("نام و نام خانوادگی باید حداقل ۲ کاراکتر باشد.")
        if len(password or "") < 6:
            raise ValueError("رمز عبور باید حداقل ۶ کاراکتر باشد.")
        if role not in VALID_ROLES:
            raise ValueError("نقش کاربر نامعتبر است.")

        now = utc_now_iso()
        pw_hash = _hash_password(password)
        conn = self._conn()
        try:
            with conn:
                if conn.execute("SELECT 1 FROM collection_users WHERE username = ?", (uname,)).fetchone():
                    raise ValueError("این نام کاربری قبلاً ثبت شده است.")
                cur = conn.execute(
                    """
                    INSERT INTO collection_users(
                        username, full_name, password_hash, role, auth_source,
                        is_active, created_by, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, 'local', 1, ?, ?, ?)
                    """,
                    (uname, fname, pw_hash, role, actor_username, now, now),
                )
                row = conn.execute("SELECT * FROM collection_users WHERE id = ?", (cur.lastrowid,)).fetchone()
                return _row_to_user(row)
        finally:
            conn.close()

    def update_user(
        self,
        user_id: int,
        *,
        full_name: str | None = None,
        role: str | None = None,
        password: str | None = None,
        is_active: bool | None = None,
    ) -> dict[str, Any]:
        conn = self._conn()
        try:
            with conn:
                row = conn.execute("SELECT * FROM collection_users WHERE id = ?", (user_id,)).fetchone()
                if not row:
                    raise LookupError("کاربر پیدا نشد.")

                target_role = role if role is not None else row["role"]
                if target_role not in VALID_ROLES:
                    raise ValueError("نقش کاربر نامعتبر است.")
                target_active = (1 if is_active else 0) if is_active is not None else int(row["is_active"])

                if row["role"] == "admin" and int(row["is_active"]) == 1:
                    if target_role != "admin" or target_active == 0:
                        other_admins = conn.execute(
                            "SELECT COUNT(*) FROM collection_users WHERE role = 'admin' AND is_active = 1 AND id != ?",
                            (user_id,),
                        ).fetchone()[0]
                        if other_admins == 0:
                            raise ValueError("حداقل یک مدیر سیستم فعال باید در سامانه باقی بماند.")

                updates = ["role = ?", "is_active = ?", "updated_at = ?"]
                params: list[Any] = [target_role, target_active, utc_now_iso()]

                if full_name is not None:
                    fname = full_name.strip()
                    if len(fname) < 2:
                        raise ValueError("نام و نام خانوادگی باید حداقل ۲ کاراکتر باشد.")
                    updates.append("full_name = ?")
                    params.append(fname)

                if password is not None and password != "":
                    if len(password) < 6:
                        raise ValueError("رمز عبور باید حداقل ۶ کاراکتر باشد.")
                    updates.append("password_hash = ?")
                    params.append(_hash_password(password))

                params.append(user_id)
                conn.execute(f"UPDATE collection_users SET {', '.join(updates)} WHERE id = ?", params)
                if target_active == 0:
                    conn.execute("DELETE FROM collection_sessions WHERE user_id = ?", (user_id,))
                updated = conn.execute("SELECT * FROM collection_users WHERE id = ?", (user_id,)).fetchone()
                return _row_to_user(updated)
        finally:
            conn.close()

    def upsert_exir_member(
        self,
        *,
        username: str,
        full_name: str,
        role: str,
        actor_username: str,
    ) -> dict[str, Any]:
        uname = str(username or "").strip().lower()
        if not uname:
            raise ValueError("نام کاربری الزامی است.")
        fname = str(full_name or "").strip() or uname
        if len(fname) < 2:
            raise ValueError("نام و نام خانوادگی باید حداقل ۲ کاراکتر باشد.")
        if role not in VALID_ROLES:
            raise ValueError("نقش کاربر نامعتبر است.")

        now = utc_now_iso()
        conn = self._conn()
        try:
            with conn:
                existing = conn.execute(
                    "SELECT * FROM collection_users WHERE username = ?", (uname,)
                ).fetchone()
                if existing:
                    if existing["role"] == "admin" and int(existing["is_active"]) == 1 and role != "admin":
                        other_admins = conn.execute(
                            "SELECT COUNT(*) FROM collection_users WHERE role = 'admin' AND is_active = 1 AND id != ?",
                            (existing["id"],),
                        ).fetchone()[0]
                        if other_admins == 0:
                            raise ValueError("حداقل یک مدیر سیستم فعال باید در سامانه باقی بماند.")
                    conn.execute(
                        """
                        UPDATE collection_users
                        SET full_name = ?, role = ?, is_active = 1, updated_at = ?
                        WHERE id = ?
                        """,
                        (fname, role, now, existing["id"]),
                    )
                    user_id = int(existing["id"])
                else:
                    cur = conn.execute(
                        """
                        INSERT INTO collection_users(
                            username, full_name, password_hash, role, auth_source,
                            is_active, created_by, created_at, updated_at
                        ) VALUES (?, ?, NULL, ?, 'exir', 1, ?, ?, ?)
                        """,
                        (uname, fname, role, actor_username, now, now),
                    )
                    user_id = int(cur.lastrowid)
                row = conn.execute("SELECT * FROM collection_users WHERE id = ?", (user_id,)).fetchone()
                return _row_to_user(row)
        finally:
            conn.close()
