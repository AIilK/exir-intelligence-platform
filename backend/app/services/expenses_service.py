"""هزینه‌های راهکاران: مرور حساب‌های گروه ۷۱ (کل ← معین ← ریز اسناد و تفصیلی).

منبع: FIN3.AccountGroup (کد 71 = هزینه‌ها)، FIN3.GL، FIN3.SL، FIN3.VoucherItem، FIN3.Voucher، FIN3.DL.
طبق دستور واحد مالی، کدهای کل زیر از هزینه‌ها کنار گذاشته می‌شوند:
- 7160 (هزینه‌های مالی — خالی/غیرمرتبط)
- 7170 (سایر درآمدها و هزینه‌های غیرعملیاتی — خالی/غیرمرتبط)
- 7180 (هزینه‌های خرید کالا و خدمات — مربوط به فاکتورهای خرید است، نه هزینه)
همچنین اسناد بستن حساب‌ها و اختتامیه (VoucherTypeRef IN (5, 7)) کنار گذاشته می‌شوند تا مانده سال‌های بسته‌شده صفر نشود.
همه مبالغ ریال و خالص = بدهکار منهای بستانکار است.
"""

from __future__ import annotations

import threading
import time
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import bindparam, text

from app.utils.jalali import format_jalali_date

EXPENSE_GROUP_CODE = "71"
EXCLUDED_GL_CODES = ("7160", "7170", "7180")
LAST_GL_CODES = ("7110",)
EXCLUDED_VOUCHER_TYPES = (5, 7)
CACHE_SECONDS = 300

_cache: dict[Any, tuple[float, Any]] = {}
_lock = threading.Lock()


def _year_bounds() -> tuple[date, date]:
    import jdatetime

    y = jdatetime.date.today().year
    return jdatetime.date(y, 1, 1).togregorian(), jdatetime.date(y + 1, 1, 1).togregorian()


def _as_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _parse_iso_date(value: str | None, field_name: str) -> date | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError as exc:
        raise ValueError(f"فرمت تاریخ {field_name} نامعتبر است (YYYY-MM-DD مورد انتظار است).") from exc


def _money(value: Any) -> float:
    return round(float(value or 0), 2)


def _pct(part: float, whole: float) -> float:
    if not whole:
        return 0.0
    return round((part / whole) * 100.0, 2)


class ExpensesService:
    """سرویس مرور حساب‌های هزینه راهکاران در سه سطح (کل، معین، ریز اسناد/تفصیلی)."""

    def __init__(self, engine=None):
        self._engine = engine

    @property
    def engine(self):
        if self._engine is None:
            from app.database.sqlserver import get_sqlserver_engine

            self._engine = get_sqlserver_engine()
        return self._engine

    def _cached(self, key: Any, build):
        with _lock:
            hit = _cache.get(key)
            if hit and time.time() - hit[0] < CACHE_SECONDS:
                return hit[1]
        value = build()
        with _lock:
            _cache[key] = (time.time(), value)
        return value

    def _fiscal_years(self, conn) -> list[dict[str, Any]]:
        rows = conn.execute(
            text(
                "SELECT FiscalYearID AS id, LTRIM(RTRIM(Title)) AS title "
                "FROM GNR3.FiscalYear ORDER BY FiscalYearID DESC"
            )
        ).mappings().all()
        return [{"id": int(r["id"]), "title": str(r["title"] or "").strip()} for r in rows]

    def _resolve_fiscal_year(
        self, conn, fiscal_year_id: int | None
    ) -> tuple[int, str, list[dict[str, Any]]]:
        fiscal_years = self._fiscal_years(conn)
        if not fiscal_years:
            raise ValueError("هیچ سال مالی در راهکاران یافت نشد.")

        by_id = {fy["id"]: fy["title"] for fy in fiscal_years}
        if fiscal_year_id is not None:
            if fiscal_year_id not in by_id:
                raise ValueError(f"سال مالی با شناسه {fiscal_year_id} یافت نشد.")
            return fiscal_year_id, by_id[fiscal_year_id], fiscal_years

        start, end = _year_bounds()
        default_id = conn.execute(
            text(
                "SELECT TOP (1) v.FiscalYearRef FROM FIN3.Voucher v "
                "WHERE v.Date >= :year_start AND v.Date < :year_end "
                "GROUP BY v.FiscalYearRef ORDER BY COUNT(*) DESC"
            ),
            {"year_start": start, "year_end": end},
        ).scalar()
        if default_id is not None and int(default_id) in by_id:
            fid = int(default_id)
            return fid, by_id[fid], fiscal_years
        return fiscal_years[0]["id"], fiscal_years[0]["title"], fiscal_years

    @staticmethod
    def _date_clauses(from_d: date | None, to_d: date | None) -> tuple[str, dict[str, Any]]:
        clauses: list[str] = []
        params: dict[str, Any] = {}
        if from_d is not None:
            clauses.append("AND v.Date >= :from_date")
            params["from_date"] = from_d
        if to_d is not None:
            clauses.append("AND v.Date < :to_date_next")
            params["to_date_next"] = to_d + timedelta(days=1)
        return (" " + " ".join(clauses)) if clauses else "", params

    # ---------------------------------------------------------------- overview
    def overview(
        self,
        fiscal_year_id: int | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> dict[str, Any]:
        from_d = _parse_iso_date(from_date, "از تاریخ")
        to_d = _parse_iso_date(to_date, "تا تاریخ")
        if from_d and to_d and from_d > to_d:
            raise ValueError("تاریخ شروع نمی‌تواند بزرگ‌تر از تاریخ پایان باشد.")
        key = ("overview", fiscal_year_id, from_d.isoformat() if from_d else None, to_d.isoformat() if to_d else None)
        return self._cached(key, lambda: self._overview(fiscal_year_id, from_d, to_d))

    def _overview(
        self,
        fiscal_year_id: int | None,
        from_d: date | None,
        to_d: date | None,
    ) -> dict[str, Any]:
        date_sql, date_params = self._date_clauses(from_d, to_d)
        with self.engine.connect() as conn:
            fy_id, fy_title, fiscal_years = self._resolve_fiscal_year(conn, fiscal_year_id)
            sql = text(f"""
                SELECT g.Code AS gl_code,
                       LTRIM(RTRIM(g.Title)) AS gl_title,
                       s.Code AS sl_code,
                       LTRIM(RTRIM(s.Title)) AS sl_title,
                       SUM(ISNULL(vi.Debit, 0)) AS debit_rial,
                       SUM(ISNULL(vi.Credit, 0)) AS credit_rial,
                       SUM(ISNULL(vi.Debit, 0) - ISNULL(vi.Credit, 0)) AS net_rial,
                       COUNT(*) AS item_count,
                       MAX(v.Date) AS last_date
                FROM FIN3.VoucherItem vi
                JOIN FIN3.Voucher v ON v.VoucherID = vi.VoucherRef
                JOIN FIN3.SL s ON s.SLID = vi.SLRef
                JOIN FIN3.GL g ON g.GLID = s.GLRef
                JOIN FIN3.AccountGroup ag ON ag.AccountGroupID = g.AccountGroupRef
                WHERE ag.Code = :group_code
                  AND g.Code NOT IN :excluded_gls
                  AND v.FiscalYearRef = :fy_id
                  AND v.VoucherTypeRef NOT IN :excluded_vtypes
                  {date_sql}
                GROUP BY g.Code, g.Title, s.Code, s.Title
            """).bindparams(
                bindparam("excluded_gls", expanding=True),
                bindparam("excluded_vtypes", expanding=True),
            )
            params = {
                "group_code": EXPENSE_GROUP_CODE,
                "excluded_gls": list(EXCLUDED_GL_CODES),
                "fy_id": fy_id,
                "excluded_vtypes": list(EXCLUDED_VOUCHER_TYPES),
                **date_params,
            }
            rows = conn.execute(sql, params).mappings().all()

        gl_map: dict[str, dict[str, Any]] = {}
        for r in rows:
            gl_code = str(r["gl_code"] or "").strip()
            gl_title = str(r["gl_title"] or "").strip()
            sl_code = str(r["sl_code"] or "").strip()
            sl_title = str(r["sl_title"] or "").strip()
            debit = _money(r["debit_rial"])
            credit = _money(r["credit_rial"])
            net = _money(r["net_rial"])
            count = int(r["item_count"] or 0)
            last_d = _as_date(r["last_date"])

            gl_entry = gl_map.setdefault(
                gl_code,
                {
                    "code": gl_code,
                    "title": gl_title,
                    "debit_rial": 0.0,
                    "credit_rial": 0.0,
                    "net_rial": 0.0,
                    "item_count": 0,
                    "_last_date": None,
                    "sls": [],
                },
            )
            gl_entry["debit_rial"] = _money(gl_entry["debit_rial"] + debit)
            gl_entry["credit_rial"] = _money(gl_entry["credit_rial"] + credit)
            gl_entry["net_rial"] = _money(gl_entry["net_rial"] + net)
            gl_entry["item_count"] += count
            if last_d and (gl_entry["_last_date"] is None or last_d > gl_entry["_last_date"]):
                gl_entry["_last_date"] = last_d

            gl_entry["sls"].append(
                {
                    "code": sl_code,
                    "title": sl_title,
                    "gl_code": gl_code,
                    "gl_title": gl_title,
                    "debit_rial": debit,
                    "credit_rial": credit,
                    "net_rial": net,
                    "item_count": count,
                    "last_date_jalali": format_jalali_date(last_d) or "",
                }
            )

        total_debit = _money(sum(g["debit_rial"] for g in gl_map.values()))
        total_credit = _money(sum(g["credit_rial"] for g in gl_map.values()))
        total_net = _money(sum(g["net_rial"] for g in gl_map.values()))
        total_items = sum(g["item_count"] for g in gl_map.values())

        gls = sorted(
            gl_map.values(),
            key=lambda g: (1 if g["code"] in LAST_GL_CODES else 0, -g["net_rial"], g["code"]),
        )
        total_sls = 0
        for g in gls:
            last_d = g.pop("_last_date", None)
            g["last_date_jalali"] = format_jalali_date(last_d) or ""
            g["share_percent"] = _pct(g["net_rial"], total_net)
            g["sls"].sort(key=lambda s: (-s["net_rial"], s["code"]))
            for s in g["sls"]:
                s["share_of_gl_percent"] = _pct(s["net_rial"], g["net_rial"])
                s["share_of_total_percent"] = _pct(s["net_rial"], total_net)
            g["sl_count"] = len(g["sls"])
            total_sls += g["sl_count"]

        return {
            "status": "success",
            "fiscal_year_id": fy_id,
            "fiscal_year_title": fy_title,
            "fiscal_years": fiscal_years,
            "from_date": from_d.isoformat() if from_d else None,
            "to_date": to_d.isoformat() if to_d else None,
            "excluded_gl_codes": list(EXCLUDED_GL_CODES),
            "total_debit_rial": total_debit,
            "total_credit_rial": total_credit,
            "total_net_rial": total_net,
            "gl_count": len(gls),
            "sl_count": total_sls,
            "item_count": total_items,
            "gls": gls,
            "generated_at_jalali": format_jalali_date(date.today()) or "",
            "note": (
                "مرور حساب‌های گروه ۷۱ (هزینه‌ها) راهکاران بدون کدهای ۷۱۶۰، ۷۱۷۰ و ۷۱۸۰ "
                "و بدون اسناد بستن حساب و اختتامیه. مبالغ خالص = بدهکار منهای بستانکار."
            ),
        }

    # ------------------------------------------------------------------ detail
    def sl_detail(
        self,
        sl_code: str,
        fiscal_year_id: int | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
        dl_code: str | None = None,
        search: str | None = None,
        limit: int = 300,
        offset: int = 0,
    ) -> dict[str, Any]:
        clean_sl = str(sl_code or "").strip()
        if not clean_sl:
            raise ValueError("کد حساب معین الزامی است.")
        from_d = _parse_iso_date(from_date, "از تاریخ")
        to_d = _parse_iso_date(to_date, "تا تاریخ")
        if from_d and to_d and from_d > to_d:
            raise ValueError("تاریخ شروع نمی‌تواند بزرگ‌تر از تاریخ پایان باشد.")
        clean_dl = None if dl_code is None else str(dl_code).strip()
        clean_search = str(search or "").strip()
        safe_limit = max(1, min(int(limit or 300), 1000))
        safe_offset = max(0, int(offset or 0))

        key = (
            "sl_detail",
            clean_sl,
            fiscal_year_id,
            from_d.isoformat() if from_d else None,
            to_d.isoformat() if to_d else None,
            clean_dl,
            clean_search,
            safe_limit,
            safe_offset,
        )
        return self._cached(
            key,
            lambda: self._sl_detail(
                clean_sl,
                fiscal_year_id,
                from_d,
                to_d,
                clean_dl,
                clean_search,
                safe_limit,
                safe_offset,
            ),
        )

    def _sl_detail(
        self,
        sl_code: str,
        fiscal_year_id: int | None,
        from_d: date | None,
        to_d: date | None,
        dl_code: str | None,
        search: str,
        limit: int,
        offset: int,
    ) -> dict[str, Any]:
        date_sql, date_params = self._date_clauses(from_d, to_d)
        with self.engine.connect() as conn:
            sl_meta = conn.execute(
                text("""
                    SELECT s.SLID AS sl_id,
                           s.Code AS sl_code,
                           LTRIM(RTRIM(s.Title)) AS sl_title,
                           g.Code AS gl_code,
                           LTRIM(RTRIM(g.Title)) AS gl_title,
                           ag.Code AS group_code
                    FROM FIN3.SL s
                    JOIN FIN3.GL g ON g.GLID = s.GLRef
                    JOIN FIN3.AccountGroup ag ON ag.AccountGroupID = g.AccountGroupRef
                    WHERE s.Code = :sl_code
                """),
                {"sl_code": sl_code},
            ).mappings().first()

            if not sl_meta:
                raise ValueError(f"حساب معین {sl_code} یافت نشد.")
            if str(sl_meta["group_code"] or "").strip() != EXPENSE_GROUP_CODE:
                raise ValueError(f"حساب معین {sl_code} در گروه هزینه‌ها (۷۱) نیست.")
            if str(sl_meta["gl_code"] or "").strip() in EXCLUDED_GL_CODES:
                raise ValueError(f"حساب کل {sl_meta['gl_code']} جزو حساب‌های کنارگذاشته‌شده هزینه است.")

            fy_id, fy_title, _ = self._resolve_fiscal_year(conn, fiscal_year_id)

            base_params: dict[str, Any] = {
                "sl_code": sl_code,
                "fy_id": fy_id,
                "excluded_vtypes": list(EXCLUDED_VOUCHER_TYPES),
                **date_params,
            }

            totals_row = conn.execute(
                text(f"""
                    SELECT SUM(ISNULL(vi.Debit, 0)) AS debit_rial,
                           SUM(ISNULL(vi.Credit, 0)) AS credit_rial,
                           SUM(ISNULL(vi.Debit, 0) - ISNULL(vi.Credit, 0)) AS net_rial,
                           COUNT(*) AS item_count
                    FROM FIN3.VoucherItem vi
                    JOIN FIN3.Voucher v ON v.VoucherID = vi.VoucherRef
                    JOIN FIN3.SL s ON s.SLID = vi.SLRef
                    WHERE s.Code = :sl_code
                      AND v.FiscalYearRef = :fy_id
                      AND v.VoucherTypeRef NOT IN :excluded_vtypes
                      {date_sql}
                """).bindparams(bindparam("excluded_vtypes", expanding=True)),
                base_params,
            ).mappings().first()

            by_dl_rows = conn.execute(
                text(f"""
                    SELECT LTRIM(RTRIM(ISNULL(vi.DLLevel4, ''))) AS dl_code,
                           LTRIM(RTRIM(ISNULL(d4.Title, ''))) AS dl_title,
                           SUM(ISNULL(vi.Debit, 0)) AS debit_rial,
                           SUM(ISNULL(vi.Credit, 0)) AS credit_rial,
                           SUM(ISNULL(vi.Debit, 0) - ISNULL(vi.Credit, 0)) AS net_rial,
                           COUNT(*) AS item_count
                    FROM FIN3.VoucherItem vi
                    JOIN FIN3.Voucher v ON v.VoucherID = vi.VoucherRef
                    JOIN FIN3.SL s ON s.SLID = vi.SLRef
                    LEFT JOIN FIN3.DL d4 ON d4.Code = vi.DLLevel4 AND d4.DLTypeRef = vi.DLTypeRef4
                    WHERE s.Code = :sl_code
                      AND v.FiscalYearRef = :fy_id
                      AND v.VoucherTypeRef NOT IN :excluded_vtypes
                      {date_sql}
                    GROUP BY LTRIM(RTRIM(ISNULL(vi.DLLevel4, ''))), LTRIM(RTRIM(ISNULL(d4.Title, '')))
                """).bindparams(bindparam("excluded_vtypes", expanding=True)),
                base_params,
            ).mappings().all()

            filter_clauses: list[str] = []
            filter_params = dict(base_params)
            if dl_code is not None:
                if dl_code in ("", "__none__"):
                    filter_clauses.append("AND (vi.DLLevel4 IS NULL OR LTRIM(RTRIM(vi.DLLevel4)) = '')")
                else:
                    filter_clauses.append("AND LTRIM(RTRIM(vi.DLLevel4)) = :dl_code")
                    filter_params["dl_code"] = dl_code
            if search:
                filter_clauses.append(
                    "AND ("
                    "ISNULL(vi.Description, '') LIKE :search_pat "
                    "OR ISNULL(v.Description, '') LIKE :search_pat "
                    "OR CAST(v.Number AS NVARCHAR(50)) LIKE :search_pat "
                    "OR ISNULL(d4.Title, '') LIKE :search_pat "
                    "OR ISNULL(vi.DLLevel4, '') LIKE :search_pat"
                    ")"
                )
                filter_params["search_pat"] = f"%{search}%"
            filter_sql = (" " + " ".join(filter_clauses)) if filter_clauses else ""

            filtered_count = int(
                conn.execute(
                    text(f"""
                        SELECT COUNT(*)
                        FROM FIN3.VoucherItem vi
                        JOIN FIN3.Voucher v ON v.VoucherID = vi.VoucherRef
                        JOIN FIN3.SL s ON s.SLID = vi.SLRef
                        LEFT JOIN FIN3.DL d4 ON d4.Code = vi.DLLevel4 AND d4.DLTypeRef = vi.DLTypeRef4
                        WHERE s.Code = :sl_code
                          AND v.FiscalYearRef = :fy_id
                          AND v.VoucherTypeRef NOT IN :excluded_vtypes
                          {date_sql}
                          {filter_sql}
                    """).bindparams(bindparam("excluded_vtypes", expanding=True)),
                    filter_params,
                ).scalar()
                or 0
            )

            item_params = {
                **filter_params,
                "offset_rows": offset,
                "fetch_rows": limit + 1,
            }
            item_rows = conn.execute(
                text(f"""
                    SELECT vi.VoucherItemID AS voucher_item_id,
                           v.Number AS voucher_number,
                           v.Date AS voucher_date,
                           vi.RowNumber AS row_number,
                           COALESCE(NULLIF(LTRIM(RTRIM(vi.Description)), ''), LTRIM(RTRIM(ISNULL(v.Description, '')))) AS description,
                           LTRIM(RTRIM(ISNULL(v.Description, ''))) AS voucher_description,
                           LTRIM(RTRIM(ISNULL(vt.Title, ''))) AS voucher_type,
                           LTRIM(RTRIM(ISNULL(vi.DLLevel4, ''))) AS dl4_code,
                           LTRIM(RTRIM(ISNULL(d4.Title, ''))) AS dl4_title,
                           LTRIM(RTRIM(ISNULL(vi.DLLevel5, ''))) AS dl5_code,
                           LTRIM(RTRIM(ISNULL(d5.Title, ''))) AS dl5_title,
                           ISNULL(vi.Debit, 0) AS debit_rial,
                           ISNULL(vi.Credit, 0) AS credit_rial,
                           ISNULL(vi.Debit, 0) - ISNULL(vi.Credit, 0) AS net_rial
                    FROM FIN3.VoucherItem vi
                    JOIN FIN3.Voucher v ON v.VoucherID = vi.VoucherRef
                    JOIN FIN3.SL s ON s.SLID = vi.SLRef
                    LEFT JOIN FIN3.VoucherType vt ON vt.VoucherTypeID = v.VoucherTypeRef
                    LEFT JOIN FIN3.DL d4 ON d4.Code = vi.DLLevel4 AND d4.DLTypeRef = vi.DLTypeRef4
                    LEFT JOIN FIN3.DL d5 ON d5.Code = vi.DLLevel5 AND d5.DLTypeRef = vi.DLTypeRef5
                    WHERE s.Code = :sl_code
                      AND v.FiscalYearRef = :fy_id
                      AND v.VoucherTypeRef NOT IN :excluded_vtypes
                      {date_sql}
                      {filter_sql}
                    ORDER BY v.Date DESC, v.Number DESC, vi.RowNumber ASC
                    OFFSET :offset_rows ROWS FETCH NEXT :fetch_rows ROWS ONLY
                """).bindparams(bindparam("excluded_vtypes", expanding=True)),
                item_params,
            ).mappings().all()

        has_more = len(item_rows) > limit
        page_rows = item_rows[:limit]

        by_dl = [
            {
                "dl_code": str(r["dl_code"] or "").strip(),
                "dl_title": str(r["dl_title"] or "").strip() or "بدون تفصیلی",
                "debit_rial": _money(r["debit_rial"]),
                "credit_rial": _money(r["credit_rial"]),
                "net_rial": _money(r["net_rial"]),
                "item_count": int(r["item_count"] or 0),
            }
            for r in by_dl_rows
        ]
        by_dl.sort(key=lambda x: (-x["net_rial"], x["dl_code"]))

        items = []
        for r in page_rows:
            v_date = _as_date(r["voucher_date"])
            items.append(
                {
                    "voucher_item_id": int(r["voucher_item_id"]),
                    "voucher_number": str(r["voucher_number"] or "").strip(),
                    "date_iso": v_date.isoformat() if v_date else "",
                    "date_jalali": format_jalali_date(v_date) or "",
                    "row_number": int(r["row_number"] or 0),
                    "description": str(r["description"] or "").strip(),
                    "voucher_description": str(r["voucher_description"] or "").strip(),
                    "voucher_type": str(r["voucher_type"] or "").strip(),
                    "dl4_code": str(r["dl4_code"] or "").strip(),
                    "dl4_title": str(r["dl4_title"] or "").strip(),
                    "dl5_code": str(r["dl5_code"] or "").strip(),
                    "dl5_title": str(r["dl5_title"] or "").strip(),
                    "debit_rial": _money(r["debit_rial"]),
                    "credit_rial": _money(r["credit_rial"]),
                    "net_rial": _money(r["net_rial"]),
                }
            )

        return {
            "status": "success",
            "sl_code": str(sl_meta["sl_code"] or "").strip(),
            "sl_title": str(sl_meta["sl_title"] or "").strip(),
            "gl_code": str(sl_meta["gl_code"] or "").strip(),
            "gl_title": str(sl_meta["gl_title"] or "").strip(),
            "fiscal_year_id": fy_id,
            "fiscal_year_title": fy_title,
            "from_date": from_d.isoformat() if from_d else None,
            "to_date": to_d.isoformat() if to_d else None,
            "debit_rial": _money(totals_row["debit_rial"] if totals_row else 0),
            "credit_rial": _money(totals_row["credit_rial"] if totals_row else 0),
            "net_rial": _money(totals_row["net_rial"] if totals_row else 0),
            "item_count": int((totals_row["item_count"] if totals_row else 0) or 0),
            "filtered_count": filtered_count,
            "by_dl": by_dl,
            "items": items,
            "has_more": has_more,
            "limit": limit,
            "offset": offset,
        }
