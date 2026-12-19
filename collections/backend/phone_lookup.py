"""Read-only customer phone lookup from Karamad and Rahkaran SQL Server with SQLite snapshot fallback."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

import config
from db import connect, utc_now_iso

CACHE_TTL_SECONDS = 600  # 10 minutes
_cache_lock = threading.Lock()
_mem_cache: dict[str, tuple[float, dict[str, dict[str, str]]]] = {}
_engines: dict[str, Any] = {}


def _load_backend_env() -> dict[str, str]:
    env_path = config.COLLECTIONS_ROOT.parent / "backend" / ".env"
    values: dict[str, str] = {}
    if not env_path.exists():
        return values
    try:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            k, v = stripped.split("=", 1)
            values[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return values


def _cfg(key: str, default: str = "") -> str:
    val = os.environ.get(key)
    if val is not None and val.strip() != "":
        return val.strip()
    return _load_backend_env().get(key, default).strip()


def _clean_phone(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    if not s or s.lower() in {"none", "null", "nan", "-", "—"}:
        return ""
    return s


def _get_engine(prefix: str):
    if prefix in _engines:
        return _engines[prefix]

    from sqlalchemy import create_engine

    if prefix == "KARAMAD":
        server = _cfg("KARAMAD_SQLSERVER_SERVER", "SERVER2016\\SQL2017")
        database = _cfg("KARAMAD_SQLSERVER_DATABASE", "KDB")
        user = _cfg("KARAMAD_SQLSERVER_USERNAME", "Ai")
        password = _cfg("KARAMAD_SQLSERVER_PASSWORD", "")
        driver = _cfg("KARAMAD_SQLSERVER_DRIVER", "ODBC Driver 18 for SQL Server")
        trust = _cfg("KARAMAD_SQLSERVER_TRUST_CERTIFICATE", "true").lower() in {"1", "true", "yes"}
    else:
        server = _cfg("SQLSERVER_SERVER", "SERVER2016\\SQL2017")
        database = _cfg("SQLSERVER_DATABASE", "Exir_sg3")
        user = _cfg("SQLSERVER_USERNAME", "Ai")
        password = _cfg("SQLSERVER_PASSWORD", "")
        driver = _cfg("SQLSERVER_DRIVER", "ODBC Driver 18 for SQL Server")
        trust = _cfg("SQLSERVER_TRUST_CERTIFICATE", "true").lower() in {"1", "true", "yes"}

    if not password:
        raise RuntimeError(f"{prefix} SQL password not configured")

    odbc = (
        f"DRIVER={{{driver}}};"
        f"SERVER={server};"
        f"DATABASE={database};"
        f"UID={user};"
        f"PWD={password};"
        "Encrypt=yes;"
        f"TrustServerCertificate={'yes' if trust else 'no'};"
        "ApplicationIntent=ReadOnly;"
    )
    url = "mssql+pyodbc:///?odbc_connect=" + quote_plus(odbc)
    eng = create_engine(
        url,
        pool_pre_ping=True,
        pool_recycle=1800,
        isolation_level="READ UNCOMMITTED",
        connect_args={"timeout": 15},
    )
    _engines[prefix] = eng
    return eng


def _save_phone_snapshot(key: str, data: dict[str, dict[str, str]]) -> None:
    try:
        conn = connect(config.COLLECTIONS_DB_PATH)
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
                    (key, json.dumps(data, ensure_ascii=False), utc_now_iso()),
                )
        finally:
            conn.close()
    except Exception:
        pass


def _load_phone_snapshot(key: str) -> dict[str, dict[str, str]]:
    try:
        conn = connect(config.COLLECTIONS_DB_PATH)
        try:
            row = conn.execute(
                "SELECT payload_json FROM financial_snapshots WHERE snapshot_key = ?",
                (key,),
            ).fetchone()
            if row:
                return json.loads(row["payload_json"])
        finally:
            conn.close()
    except Exception:
        pass
    return {}


def _fetch_with_cache(
    snapshot_key: str,
    fetcher,
    *,
    force_refresh: bool = False,
) -> dict[str, dict[str, str]]:
    now = time.monotonic()
    if not force_refresh:
        with _cache_lock:
            hit = _mem_cache.get(snapshot_key)
            if hit and now - hit[0] < CACHE_TTL_SECONDS:
                return hit[1]

    try:
        data = fetcher()
        with _cache_lock:
            _mem_cache[snapshot_key] = (now, data)
        _save_phone_snapshot(snapshot_key, data)
        return data
    except Exception:
        cached = _load_phone_snapshot(snapshot_key)
        if cached:
            with _cache_lock:
                _mem_cache[snapshot_key] = (now, cached)
        return cached


def _query_karamad_phones() -> dict[str, dict[str, str]]:
    from sqlalchemy import text

    eng = _get_engine("KARAMAD")
    out: dict[str, dict[str, str]] = {}
    with eng.connect().execution_options(isolation_level="READ UNCOMMITTED") as conn:
        rows = conn.execute(
            text(
                """
                SELECT [DLRef], [Mobile], [Tel]
                FROM dbo.[tblCustomer]
                WHERE [DLRef] IS NOT NULL
                  AND (([Mobile] IS NOT NULL AND LTRIM(RTRIM([Mobile])) <> '')
                    OR ([Tel] IS NOT NULL AND LTRIM(RTRIM([Tel])) <> ''))
                """
            )
        ).mappings()
        for r in rows:
            ref = str(r["DLRef"]).strip()
            if not ref:
                continue
            mob = _clean_phone(r["Mobile"])
            tel = _clean_phone(r["Tel"])
            if not mob and not tel:
                continue
            prev = out.get(ref)
            if prev is None:
                out[ref] = {"mobile": mob, "tel": tel}
            else:
                if not prev["mobile"] and mob:
                    prev["mobile"] = mob
                if not prev["tel"] and tel:
                    prev["tel"] = tel
    return out


def _query_rahkaran_phones() -> dict[str, dict[str, str]]:
    from sqlalchemy import text

    eng = _get_engine("RAHKARAN")
    out: dict[str, dict[str, str]] = {}
    with eng.connect().execution_options(isolation_level="READ UNCOMMITTED") as conn:
        rows = conn.execute(
            text(
                """
                SELECT CAST(d.[Code] AS nvarchar(50)) AS code, p.[Mobile], p.[Tel]
                FROM FIN3.[DL] d
                JOIN GNR3.[Party] p ON p.[PartyID] = d.[ReferenceID]
                WHERE (p.[Mobile] IS NOT NULL AND LTRIM(RTRIM(p.[Mobile])) <> '')
                   OR (p.[Tel] IS NOT NULL AND LTRIM(RTRIM(p.[Tel])) <> '')
                """
            )
        ).mappings()
        for r in rows:
            code = str(r["code"] or "").strip()
            if not code:
                continue
            mob = _clean_phone(r["Mobile"])
            tel = _clean_phone(r["Tel"])
            if not mob and not tel:
                continue
            prev = out.get(code)
            if prev is None:
                out[code] = {"mobile": mob, "tel": tel}
            else:
                if not prev["mobile"] and mob:
                    prev["mobile"] = mob
                if not prev["tel"] and tel:
                    prev["tel"] = tel
    return out


def get_karamad_phones(force_refresh: bool = False) -> dict[str, dict[str, str]]:
    return _fetch_with_cache("phones:karamad", _query_karamad_phones, force_refresh=force_refresh)


def get_rahkaran_phones(force_refresh: bool = False) -> dict[str, dict[str, str]]:
    return _fetch_with_cache("phones:rahkaran", _query_rahkaran_phones, force_refresh=force_refresh)


_debits_cache: dict[str, tuple[float, dict[int, float]]] = {}


def _query_karamad_branch_debits() -> dict[int, float]:
    from sqlalchemy import text

    eng = _get_engine("KARAMAD")
    out: dict[int, float] = {}
    query = text(
        """
        WITH active_fy AS (
            SELECT TOP (1) [ID] AS FiscalYearRef
            FROM dbo.[tblFiscalYear]
            WHERE CAST(GETDATE() AS date) BETWEEN [DateStart] AND [DateEnd]
            ORDER BY [DateStart] DESC
        ),
        ledger AS (
            SELECT vl.[SLRef], vl.[Debtor], v.[BranchRef]
            FROM dbo.[tblVoucherLines] vl
            JOIN dbo.[tblVoucher] v ON v.[ID] = vl.[VoucherRef]
            CROSS JOIN active_fy fy
            WHERE v.[FiscalYear] = fy.[FiscalYearRef] AND (vl.[isDeleted] = 0 OR vl.[isDeleted] IS NULL)
            UNION ALL
            SELECT t.[SLRef], t.[Debtor], t.[BranchRef]
            FROM dbo.[tblVoucherLinesTemp] t
            CROSS JOIN active_fy fy
            WHERE t.[FiscalYear] = fy.[FiscalYearRef] AND (t.[isDeleted] = 0 OR t.[isDeleted] IS NULL)
        )
        SELECT l.[BranchRef] AS BranchRef, SUM(l.[Debtor]) AS TotalDebtor
        FROM ledger l
        JOIN dbo.[tblSL] sl ON sl.[ID] = l.[SLRef]
        WHERE sl.[Code] = N'1313' AND l.[BranchRef] IS NOT NULL
        GROUP BY l.[BranchRef]
        """
    )
    with eng.connect().execution_options(isolation_level="READ UNCOMMITTED") as conn:
        rows = conn.execute(query).mappings().all()
    for r in rows:
        if r["BranchRef"] is None:
            continue
        out[int(r["BranchRef"])] = round(float(r["TotalDebtor"] or 0), 2)
    return out


def get_karamad_branch_debits(*, force_refresh: bool = False) -> dict[int, float]:
    """Return total SL 1313 debit («بدهکار») per Karamad branch_id with SQLite snapshot fallback."""
    snapshot_key = "karamad_branch_debits"
    now = time.monotonic()
    if not force_refresh:
        with _cache_lock:
            hit = _debits_cache.get(snapshot_key)
            if hit and now - hit[0] < CACHE_TTL_SECONDS:
                return dict(hit[1])

    try:
        data = _query_karamad_branch_debits()
        if data:
            with _cache_lock:
                _debits_cache[snapshot_key] = (now, data)
            _save_phone_snapshot(snapshot_key, {str(k): v for k, v in data.items()})
            return dict(data)
    except Exception:
        pass

    raw_cached = _load_phone_snapshot(snapshot_key)
    cached: dict[int, float] = {}
    if isinstance(raw_cached, dict):
        for k, v in raw_cached.items():
            try:
                cached[int(k)] = round(float(v or 0), 2)
            except (TypeError, ValueError):
                continue
    if cached:
        with _cache_lock:
            _debits_cache[snapshot_key] = (now, cached)
    return cached
