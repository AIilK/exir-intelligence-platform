"""Read-only HTTP client for talking to the existing Finance Backend (port 8010)."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any

import config
from db import connect, utc_now_iso


class FinanceApiError(RuntimeError):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


class FinanceClient:
    """Thin read-only client with session cache and SQLite snapshot fallback."""

    def __init__(
        self,
        base_url: str | None = None,
        db_path: Path | str | None = None,
        timeout: float | None = None,
    ) -> None:
        self.base_url = (base_url or config.FINANCE_API_URL).rstrip("/")
        self.db_path = Path(db_path or config.COLLECTIONS_DB_PATH)
        self.timeout = timeout if timeout is not None else config.FINANCE_TIMEOUT_SECONDS
        self._session_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._data_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._lock = threading.Lock()
        self.data_cache_ttl = 60.0

    def _request(
        self,
        method: str,
        path: str,
        *,
        session_token: str | None = None,
        body: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, str], Any]:
        url = f"{self.base_url}{path}"
        headers: dict[str, str] = {"Accept": "application/json"}
        data: bytes | None = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if session_token:
            headers["Cookie"] = f"{config.COOKIE_NAME}={session_token}"

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
                parsed = json.loads(raw) if raw else {}
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                return resp.status, resp_headers, parsed
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            detail = raw
            try:
                parsed_err = json.loads(raw)
                detail = parsed_err.get("detail") or parsed_err.get("message") or raw
            except ValueError:
                pass
            raise FinanceApiError(exc.code, str(detail)) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise FinanceApiError(503, f"عدم دسترسی به بک‌اند مالی: {exc}") from exc

    @staticmethod
    def _extract_cookie_token(set_cookie_header: str | None) -> str | None:
        if not set_cookie_header:
            return None
        cookie = SimpleCookie()
        cookie.load(set_cookie_header)
        morsel = cookie.get(config.COOKIE_NAME)
        return morsel.value if morsel else None

    def login(self, username: str, password: str) -> tuple[dict[str, Any], str | None]:
        _, headers, payload = self._request(
            "POST",
            "/api/v1/auth/login",
            body={"username": username, "password": password},
        )
        token = self._extract_cookie_token(headers.get("set-cookie"))
        if token and isinstance(payload, dict) and payload.get("user"):
            with self._lock:
                self._session_cache[token] = (time.monotonic(), payload)
        return payload, token

    def logout(self, session_token: str | None) -> None:
        if not session_token:
            return
        with self._lock:
            self._session_cache.pop(session_token, None)
        try:
            self._request("POST", "/api/v1/auth/logout", session_token=session_token)
        except FinanceApiError:
            pass

    def me(self, session_token: str | None) -> dict[str, Any]:
        if not session_token:
            raise FinanceApiError(401, "برای استفاده از سامانه وارد شوید.")
        now = time.monotonic()
        with self._lock:
            hit = self._session_cache.get(session_token)
            if hit and now - hit[0] < config.SESSION_CACHE_TTL:
                return hit[1]
        _, _, payload = self._request("GET", "/api/v1/auth/me", session_token=session_token)
        with self._lock:
            if len(self._session_cache) > 1000:
                self._session_cache.clear()
            self._session_cache[session_token] = (now, payload)
        return payload

    def _save_snapshot(self, key: str, payload: dict[str, Any]) -> str:
        fetched_at = utc_now_iso()
        conn = connect(self.db_path)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT INTO financial_snapshots(snapshot_key, payload_json, fetched_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(snapshot_key) DO UPDATE SET
                        payload_json = excluded.payload_json,
                        fetched_at = excluded.fetched_at
                    """,
                    (key, json.dumps(payload, ensure_ascii=False), fetched_at),
                )
        finally:
            conn.close()
        return fetched_at

    def _load_snapshot(self, key: str) -> tuple[dict[str, Any], str] | None:
        conn = connect(self.db_path)
        try:
            row = conn.execute(
                "SELECT payload_json, fetched_at FROM financial_snapshots WHERE snapshot_key = ?",
                (key,),
            ).fetchone()
            if not row:
                return None
            return json.loads(row["payload_json"]), row["fetched_at"]
        finally:
            conn.close()

    def _fetch_with_snapshot(
        self,
        snapshot_key: str,
        api_path: str,
        session_token: str | None,
        *,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        now = time.monotonic()
        if not force_refresh:
            with self._lock:
                hit = self._data_cache.get(snapshot_key)
                if hit and now - hit[0] < self.data_cache_ttl:
                    return hit[1]
        try:
            _, _, payload = self._request("GET", api_path, session_token=session_token)
            fetched_at = self._save_snapshot(snapshot_key, payload)
            result = {
                "data": payload,
                "fetched_at": fetched_at,
                "is_stale": False,
                "source": "live",
                "error": None,
            }
            with self._lock:
                self._data_cache[snapshot_key] = (now, result)
            return result
        except FinanceApiError as exc:
            if exc.status_code in (401, 403):
                raise
            cached = self._load_snapshot(snapshot_key)
            if cached is not None:
                payload, fetched_at = cached
                return {
                    "data": payload,
                    "fetched_at": fetched_at,
                    "is_stale": True,
                    "source": "cache",
                    "error": exc.message,
                }
            return {
                "data": None,
                "fetched_at": None,
                "is_stale": True,
                "source": "unavailable",
                "error": exc.message,
            }

    def fetch_receivables_summary(
        self, session_token: str | None, *, force_refresh: bool = False
    ) -> dict[str, Any]:
        try:
            return self._fetch_with_snapshot(
                "receivables_summary",
                "/api/v1/finance/receivables-summary?include_karamad_return_report=true",
                session_token,
                force_refresh=force_refresh,
            )
        except FinanceApiError as exc:
            if exc.status_code != 403:
                raise
            return self._fetch_with_snapshot(
                "receivables_summary",
                "/api/v1/finance/receivables-summary",
                session_token,
                force_refresh=force_refresh,
            )

    def fetch_branch_debt_detail(
        self, session_token: str | None, branch_id: int, *, force_refresh: bool = False
    ) -> dict[str, Any]:
        return self._fetch_with_snapshot(
            f"branch_debt:{int(branch_id)}",
            f"/api/v1/finance/sales-network/branches/{int(branch_id)}/debt-detail",
            session_token,
            force_refresh=force_refresh,
        )

    def fetch_exir_users(self, session_token: str | None) -> list[dict[str, Any]]:
        _, _, payload = self._request("GET", "/api/v1/auth/users", session_token=session_token)
        return list((payload or {}).get("users") or [])
