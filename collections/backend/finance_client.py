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


KNOWN_KARAMAD_BRANCH_NAMES: dict[int, str] = {
    1: "هیبرید تهران",
    2: "هیبریدی مازندران",
    4: "هیبرید مرکزی",
    5: "هیبرید یزد",
    6: "هیبرید گیلان",
    7: "هیبرید سی و سه پل",
    8: "هیبرید اصفهان",
    9: "هیبرید کرمان",
    10: "هیبرید اردبیل",
    11: "هیبرید کردستان",
    12: "هیبرید خراسان",
    13: "هیبرید قزوین",
    14: "هیبرید قم",
    15: "هیبرید البرز",
    16: "هیبرید کرمانشاه",
    17: "هیبرید بوشهر",
    18: "هیبرید آذربایجان غربی",
    20: "تهران - شرق",
    21: "هیبرید آذربایجان شرقی",
    22: "هیبرید خراسان جنوبی",
}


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

    def _reconstruct_karamad_from_branch_snapshots(self) -> tuple[dict[str, Any], str] | None:
        """Build a Karamad summary from cached branch_debt:* snapshots when summary cache is empty/corrupted."""
        conn = connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT snapshot_key, payload_json, fetched_at FROM financial_snapshots WHERE snapshot_key LIKE 'branch_debt:%'"
            ).fetchall()
            if not rows:
                return None
            case_branch_names: dict[int, str] = {}
            try:
                for crow in conn.execute(
                    "SELECT DISTINCT branch_id, branch_name FROM collection_cases "
                    "WHERE source_system = 'karamad' AND branch_id IS NOT NULL"
                ).fetchall():
                    bid = int(crow["branch_id"])
                    bname = str(crow["branch_name"] or "").strip()
                    if bname and not bname.startswith("شعبه "):
                        case_branch_names.setdefault(bid, bname)
            except Exception:
                pass
        finally:
            conn.close()

        branches: list[dict[str, Any]] = []
        latest_fetched_at = ""
        for row in rows:
            key = str(row["snapshot_key"])
            try:
                bid = int(key.split(":", 1)[1])
            except (IndexError, ValueError):
                continue
            try:
                payload = json.loads(row["payload_json"])
            except (TypeError, ValueError):
                continue
            if not isinstance(payload, dict):
                continue
            customers = payload.get("customers") or []
            gross = round(float(payload.get("total_debt_rial") or 0), 2)
            returned = round(sum(float(c.get("returned_cheque_rial") or 0) for c in customers), 2)
            balance = round(gross - returned, 2)
            debtor_count = int(payload.get("debtor_customer_count") or len(customers))
            branch_name = (
                str(payload.get("branch_name") or "").strip()
                or case_branch_names.get(bid)
                or KNOWN_KARAMAD_BRANCH_NAMES.get(bid)
                or f"شعبه {bid}"
            )
            fetched_at = str(row["fetched_at"] or "")
            if fetched_at > latest_fetched_at:
                latest_fetched_at = fetched_at
            branches.append(
                {
                    "branch_id": bid,
                    "branch_name": branch_name,
                    "debt_rial": gross,
                    "gross_debt_rial": gross,
                    "credit_rial": 0.0,
                    "balance_rial": balance,
                    "returned_rial": returned,
                    "debtor_count": debtor_count,
                }
            )

        if not branches:
            return None

        total_gross = round(sum(b["gross_debt_rial"] for b in branches), 2)
        total_ret = round(sum(b["returned_rial"] for b in branches), 2)
        total_bal = round(total_gross - total_ret, 2)
        return (
            {
                "open_account_receivable_rial": total_gross,
                "gross_open_account_receivable_rial": total_gross,
                "customer_credit_rial": 0.0,
                "balance_rial": total_bal,
                "returned_rial": total_ret,
                "branches": branches,
            },
            latest_fetched_at or utc_now_iso(),
        )

    def _fetch_with_snapshot(
        self,
        snapshot_key: str,
        api_path: str,
        session_token: str | None,
        *,
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any]:
        if cache_only:
            cached = self._load_snapshot(snapshot_key)
            if cached is not None:
                payload, fetched_at = cached
                return {
                    "data": payload,
                    "fetched_at": fetched_at,
                    "is_stale": True,
                    "source": "cache",
                    "error": None,
                }
            return {
                "data": None,
                "fetched_at": None,
                "is_stale": True,
                "source": "unavailable",
                "error": "داده کش‌شده‌ای موجود نیست.",
            }

        now = time.monotonic()
        if not force_refresh:
            with self._lock:
                hit = self._data_cache.get(snapshot_key)
                if hit and now - hit[0] < self.data_cache_ttl:
                    return hit[1]
        try:
            _, _, payload = self._request("GET", api_path, session_token=session_token)
            if snapshot_key.startswith("branch_debt:") and (
                not isinstance(payload, dict) or not isinstance(payload.get("customers"), list)
            ):
                raise FinanceApiError(502, "پاسخ نامعتبر از سرویس جزئیات بدهی شعبه")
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

    @staticmethod
    def _is_valid_karamad_summary(val: Any, *, allow_empty_branches: bool = False) -> bool:
        if not isinstance(val, dict):
            return False
        if bool(val.get("branches")):
            return True
        return allow_empty_branches and val.get("open_account_receivable_rial") is not None

    @staticmethod
    def _is_valid_rahkaran_summary(val: Any) -> bool:
        if not isinstance(val, dict) or not val:
            return False
        return "customers" in val or "balance_rial" in val or "top" in val

    def fetch_receivables_summary(
        self, session_token: str | None, *, force_refresh: bool = False
    ) -> dict[str, Any]:
        now = time.monotonic()
        if not force_refresh:
            with self._lock:
                hit = self._data_cache.get("receivables_summary")
                if hit and now - hit[0] < self.data_cache_ttl:
                    return hit[1]

        live_payload: dict[str, Any] | None = None
        request_error: str | None = None
        try:
            try:
                _, _, live_payload = self._request(
                    "GET",
                    "/api/v1/finance/receivables-summary?include_karamad_return_report=true",
                    session_token=session_token,
                )
            except FinanceApiError as exc:
                if exc.status_code != 403:
                    raise
                _, _, live_payload = self._request(
                    "GET",
                    "/api/v1/finance/receivables-summary",
                    session_token=session_token,
                )
        except FinanceApiError as exc:
            if exc.status_code in (401, 403):
                raise
            request_error = exc.message

        raw_errors = [str(e) for e in ((live_payload or {}).get("errors") or []) if e]
        karamad_errs = [e for e in raw_errors if "کارآمد" in e]
        rahkaran_errs = [e for e in raw_errors if "راهکاران" in e]
        karamad_err = " | ".join(karamad_errs) if karamad_errs else (request_error if live_payload is None else None)
        rahkaran_err = " | ".join(rahkaran_errs) if rahkaran_errs else (request_error if live_payload is None else None)

        # --- Resolve Karamad independently ---
        live_k = (live_payload or {}).get("karamad")
        live_ret_report = (live_payload or {}).get("karamad_return_report")
        k_val: dict[str, Any] | None = None
        k_ret_report: dict[str, Any] | None = None
        if live_payload is not None and self._is_valid_karamad_summary(
            live_k, allow_empty_branches=not bool(karamad_err)
        ):
            k_val = live_k
            k_ret_report = live_ret_report if isinstance(live_ret_report, dict) else None
            k_fetched_at = self._save_snapshot(
                "receivables_summary:karamad",
                {"karamad": k_val, "karamad_return_report": k_ret_report},
            )
            k_sync = {"source": "live", "is_stale": False, "fetched_at": k_fetched_at, "error": None}
        else:
            cached_k_tuple = self._load_snapshot("receivables_summary:karamad")
            if cached_k_tuple and self._is_valid_karamad_summary(
                cached_k_tuple[0].get("karamad"), allow_empty_branches=True
            ):
                k_val = cached_k_tuple[0]["karamad"]
                rr = cached_k_tuple[0].get("karamad_return_report")
                k_ret_report = rr if isinstance(rr, dict) else None
                k_sync = {
                    "source": "cache",
                    "is_stale": True,
                    "fetched_at": cached_k_tuple[1],
                    "error": karamad_err,
                }
            else:
                legacy_tuple = self._load_snapshot("receivables_summary")
                if legacy_tuple and self._is_valid_karamad_summary(
                    legacy_tuple[0].get("karamad"), allow_empty_branches=True
                ):
                    k_val = legacy_tuple[0]["karamad"]
                    rr = legacy_tuple[0].get("karamad_return_report")
                    k_ret_report = rr if isinstance(rr, dict) else None
                    k_sync = {
                        "source": "cache",
                        "is_stale": True,
                        "fetched_at": legacy_tuple[1],
                        "error": karamad_err,
                    }
                else:
                    reconstructed = self._reconstruct_karamad_from_branch_snapshots()
                    if reconstructed is not None:
                        k_val, recon_at = reconstructed
                        k_sync = {
                            "source": "cache",
                            "is_stale": True,
                            "fetched_at": recon_at,
                            "error": karamad_err,
                        }
                    else:
                        k_sync = {
                            "source": "unavailable",
                            "is_stale": True,
                            "fetched_at": None,
                            "error": karamad_err,
                        }

        # --- Resolve Rahkaran independently ---
        live_r = (live_payload or {}).get("rahkaran")
        r_val: dict[str, Any] | None = None
        if (
            live_payload is not None
            and self._is_valid_rahkaran_summary(live_r)
            and not (rahkaran_err and not live_r.get("customers") and live_r.get("balance_rial") is None)
        ):
            r_val = live_r
            r_fetched_at = self._save_snapshot("receivables_summary:rahkaran", {"rahkaran": r_val})
            r_sync = {"source": "live", "is_stale": False, "fetched_at": r_fetched_at, "error": None}
        else:
            cached_r_tuple = self._load_snapshot("receivables_summary:rahkaran")
            if cached_r_tuple and self._is_valid_rahkaran_summary(cached_r_tuple[0].get("rahkaran")):
                r_val = cached_r_tuple[0]["rahkaran"]
                r_sync = {
                    "source": "cache",
                    "is_stale": True,
                    "fetched_at": cached_r_tuple[1],
                    "error": rahkaran_err,
                }
            else:
                legacy_tuple = self._load_snapshot("receivables_summary")
                if legacy_tuple and self._is_valid_rahkaran_summary(legacy_tuple[0].get("rahkaran")):
                    r_val = legacy_tuple[0]["rahkaran"]
                    r_sync = {
                        "source": "cache",
                        "is_stale": True,
                        "fetched_at": legacy_tuple[1],
                        "error": rahkaran_err,
                    }
                else:
                    r_sync = {
                        "source": "unavailable",
                        "is_stale": True,
                        "fetched_at": None,
                        "error": rahkaran_err,
                    }

        merged_data: dict[str, Any] | None = None
        if k_val is not None or r_val is not None:
            merged_data = {}
            if k_val is not None:
                merged_data["karamad"] = k_val
            if k_ret_report is not None:
                merged_data["karamad_return_report"] = k_ret_report
            if r_val is not None:
                merged_data["rahkaran"] = r_val
            if raw_errors:
                merged_data["errors"] = raw_errors
            if k_sync["source"] == "live" and r_sync["source"] == "live":
                self._save_snapshot("receivables_summary", merged_data)

        sources = {k_sync["source"], r_sync["source"]}
        if k_sync["source"] == "live" and r_sync["source"] == "live":
            overall_source = "live"
        elif "live" in sources:
            overall_source = "partial_cache"
        elif "cache" in sources:
            overall_source = "cache"
        else:
            overall_source = "unavailable"

        overall_stale = k_sync["is_stale"] or r_sync["is_stale"]
        live_ts = [s["fetched_at"] for s in (k_sync, r_sync) if s["source"] == "live" and s.get("fetched_at")]
        any_ts = [s["fetched_at"] for s in (k_sync, r_sync) if s.get("fetched_at")]
        overall_fetched_at = max(live_ts) if live_ts else (max(any_ts) if any_ts else None)
        err_msgs = [
            m
            for m in (
                karamad_err if k_sync["source"] != "live" else None,
                rahkaran_err if r_sync["source"] != "live" else None,
            )
            if m
        ]
        overall_error = " | ".join(dict.fromkeys(err_msgs)) if err_msgs else None

        result = {
            "data": merged_data,
            "fetched_at": overall_fetched_at,
            "is_stale": overall_stale,
            "source": overall_source,
            "error": overall_error,
            "systems": {
                "karamad": k_sync,
                "rahkaran": r_sync,
            },
        }
        if overall_source != "unavailable":
            with self._lock:
                self._data_cache["receivables_summary"] = (now, result)
        return result

    def fetch_branch_debt_detail(
        self,
        session_token: str | None,
        branch_id: int,
        *,
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any]:
        return self._fetch_with_snapshot(
            f"branch_debt:{int(branch_id)}",
            f"/api/v1/finance/sales-network/branches/{int(branch_id)}/debt-detail",
            session_token,
            force_refresh=force_refresh,
            cache_only=cache_only,
        )

    def fetch_exir_users(self, session_token: str | None) -> list[dict[str, Any]]:
        _, _, payload = self._request("GET", "/api/v1/auth/users", session_token=session_token)
        return list((payload or {}).get("users") or [])
