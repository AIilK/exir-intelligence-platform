"""هزینه‌های راهکاران و کارآمد: مرور حساب‌های هزینه در سه سطح (کل ← معین ← ریز اسناد و تفصیلی).

منبع راهکاران: FIN3.AccountGroup (کد 71 = هزینه‌ها)، FIN3.GL، FIN3.SL، FIN3.VoucherItem، FIN3.Voucher، FIN3.DL.
طبق دستور واحد مالی، کدهای کل زیر از هزینه‌های راهکاران کنار گذاشته می‌شوند:
- 7160 (هزینه‌های مالی — خالی/غیرمرتبط)
- 7170 (سایر درآمدها و هزینه‌های غیرعملیاتی — خالی/غیرمرتبط)
- 7180 (هزینه‌های خرید کالا و خدمات — مربوط به فاکتورهای خرید است، نه هزینه)
همچنین اسناد بستن حساب‌ها و اختتامیه (VoucherTypeRef IN (5, 7)) کنار گذاشته می‌شوند تا مانده سال‌های بسته‌شده صفر نشود.

منبع کارآمد: dbo.tblGoroh (کد 8 = هزینه‌ها)، dbo.tblGL، dbo.tblSL، dbo.tblVoucherLines،
dbo.tblVoucherLinesTemp (اسناد موقت/تاییدنشده)، dbo.tblVoucher، dbo.tblDL.
اسناد اختتامیه و بستن حساب (KindRef IN (13, 18, 32)) کنار گذاشته می‌شوند.
همه مبالغ ریال و خالص = بدهکار منهای بستانکار است.
"""

from __future__ import annotations

import re
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import bindparam, text

from app.utils.jalali import format_jalali_date

EXPENSE_GROUP_CODE = "71"
SALES_GROUP_CODE = "61"
EXCLUDED_GL_CODES = ("7160", "7170", "7180")
LAST_GL_CODES = ("7110",)
EXCLUDED_VOUCHER_TYPES = (5, 7)

RAHKARAN_EXPORT_SL_CODES = ("611017", "611016")
RAHKARAN_DOMESTIC_SALES_SL_CODES = ("611001", "611011", "611012")
RAHKARAN_SALES_SL_CODES = RAHKARAN_DOMESTIC_SALES_SL_CODES + RAHKARAN_EXPORT_SL_CODES
RAHKARAN_EXCLUDED_UNMAPPED_KEYWORDS = (
    "هیبرید",
    "زنجیره",
    "فروشگاه",
    "اینترنت",
    "آنلاین",
    "دیجی",
    "اسنپ",
    "پخش",
    "مواد",
    "شیمی",
    "پترو",
    "پلیمر",
    "اسانس",
    "بطری",
    "کارتن",
    "ظرف",
)

KARAMAD_EXPENSE_GROUP_CODE = 8
KARAMAD_SALES_GROUP_CODE = 6
KARAMAD_SALES_GL_CODES = (61, 62)
KARAMAD_SALES_BRANCH_KEYWORDS = (
    "هیبرید",
    "زنجیره",
    "اینترنت",
    "آنلاین",
    "دیجی",
    "سایت",
    "تهران - شرق",
)
KARAMAD_EXCLUDED_VOUCHER_KINDS = (13, 18, 32)
KARAMAD_READ_ISOLATION = "READ UNCOMMITTED"

JALALI_MONTH_NAMES = (
    "فروردین",
    "اردیبهشت",
    "خرداد",
    "تیر",
    "مرداد",
    "شهریور",
    "مهر",
    "آبان",
    "آذر",
    "دی",
    "بهمن",
    "اسفند",
)

VALID_SOURCES = ("rahkaran", "karamad", "all")
SOURCE_LABELS = {
    "rahkaran": "راهکاران",
    "karamad": "کارآمد",
    "all": "کل (راهکاران + کارآمد)",
}
CACHE_SECONDS = 300

_cache: dict[Any, tuple[float, Any]] = {}
_lock = threading.Lock()


def _normalize_source(source: str | None) -> str:
    clean = str(source or "rahkaran").strip().lower() or "rahkaran"
    if clean not in VALID_SOURCES:
        raise ValueError(f"منبع هزینه نامعتبر است: {source}")
    return clean


def _clean_code(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        if value == value.to_integral_value():
            return str(int(value))
        return str(value.normalize())
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return str(value)
    raw = str(value).strip()
    if raw.endswith(".0") and raw[:-2].lstrip("-").isdigit():
        return raw[:-2]
    return raw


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


def _norm_persian_title(title: str) -> str:
    s = str(title or "").replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ")
    return re.sub(r"\s+", " ", s).strip()


def _gl_consolidation_key(title: str) -> tuple[str, str]:
    """کلید تجمیع سرفصل‌های هم‌نام/مشابه بین راهکاران و کارآمد."""
    norm = _norm_persian_title(title)
    if "حقوق" in norm and "دستمزد" in norm:
        return ("payroll", "هزینه‌های حقوق و دستمزد")
    if "اداری" in norm and ("تشکیلاتی" in norm or "عمومی" in norm):
        return ("admin", "هزینه‌های اداری و تشکیلاتی")
    if "توزیع" in norm and "فروش" in norm:
        return ("sales_dist", "هزینه‌های توزیع و فروش")
    if "عملیاتی" in norm:
        return ("operational", "هزینه‌های عملیاتی")
    stripped = re.sub(r"^(?:هزینه\s*های|هزینه)\s*", "", norm)
    compact = re.sub(r"\s+", "", stripped)
    return (f"norm:{compact or norm}", norm or str(title or "").strip())


def _jalali_month_of(d: date | None) -> int | None:
    if d is None:
        return None
    import jdatetime

    return int(jdatetime.date.fromgregorian(date=d).month)


def _load_rahkaran_channel_map() -> dict[str, str]:
    try:
        from app.services.pnl_live_service import master

        return dict(master().get("channel") or {})
    except Exception:
        return {}


def _classify_rahkaran_sales_channel(
    sl_code: str,
    dl_code: str,
    dl_title: str,
    channel_map: dict[str, str],
) -> str | None:
    if sl_code in RAHKARAN_EXPORT_SL_CODES:
        return "export"
    if sl_code not in RAHKARAN_DOMESTIC_SALES_SL_CODES:
        return None
    mapped = channel_map.get(dl_code)
    if mapped == "b2b":
        return "b2b"
    if mapped == "export":
        return "export"
    if mapped is not None:
        return None
    norm_title = _norm_persian_title(dl_title)
    if any(kw in norm_title for kw in RAHKARAN_EXCLUDED_UNMAPPED_KEYWORDS):
        return None
    return "b2b"


def _classify_karamad_sales_branch(branch_name: str) -> str | None:
    norm = _norm_persian_title(branch_name)
    if "هیبرید" in norm or "تهران - شرق" in norm or "تهران-شرق" in norm:
        return "hybrid"
    if "زنجیره" in norm:
        return "chain"
    if any(kw in norm for kw in ("اینترنت", "آنلاین", "دیجی", "سایت")):
        return "online"
    return None


class ExpensesService:
    """سرویس مرور حساب‌های هزینه راهکاران و کارآمد در سه سطح (کل، معین، ریز اسناد/تفصیلی)."""

    def __init__(
        self,
        engine=None,
        karamad_engine=None,
        channel_map: dict[str, str] | None = None,
    ):
        self._engine = engine
        self._karamad_engine = karamad_engine
        self._channel_map = dict(channel_map) if channel_map is not None else None

    @property
    def channel_map(self) -> dict[str, str]:
        if self._channel_map is None:
            self._channel_map = _load_rahkaran_channel_map()
        return self._channel_map

    @property
    def engine(self):
        if self._engine is None:
            from app.database.sqlserver import get_sqlserver_engine

            self._engine = get_sqlserver_engine()
        return self._engine

    @property
    def karamad_engine(self):
        if self._karamad_engine is None:
            from app.database.karamad_sqlserver import get_karamad_sqlserver_engine

            self._karamad_engine = get_karamad_sqlserver_engine()
        return self._karamad_engine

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
        self,
        conn,
        fiscal_year_id: int | None,
        fiscal_year: str | None = None,
        allow_missing: bool = False,
    ) -> tuple[int | None, str, list[dict[str, Any]]]:
        fiscal_years = self._fiscal_years(conn)
        if not fiscal_years:
            if allow_missing:
                return None, str(fiscal_year or "").strip(), []
            raise ValueError("هیچ سال مالی در راهکاران یافت نشد.")

        clean_fy = str(fiscal_year or "").strip()
        if clean_fy:
            matched = next((fy for fy in fiscal_years if fy["title"] == clean_fy), None)
            if matched is not None:
                return matched["id"], matched["title"], fiscal_years
            if allow_missing:
                return None, clean_fy, fiscal_years

        by_id = {fy["id"]: fy["title"] for fy in fiscal_years}
        if fiscal_year_id is not None and not clean_fy:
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

    def _karamad_fiscal_years(self, conn) -> list[dict[str, Any]]:
        rows = conn.execute(
            text(
                "SELECT ID AS id, LTRIM(RTRIM(Name)) AS title, DateStart, DateEnd "
                "FROM dbo.tblFiscalYear ORDER BY ID DESC"
            )
        ).mappings().all()
        return [
            {
                "id": int(r["id"]),
                "title": str(r["title"] or "").strip(),
                "date_start": r.get("DateStart"),
                "date_end": r.get("DateEnd"),
            }
            for r in rows
        ]

    def _resolve_karamad_fiscal_year(
        self,
        conn,
        fiscal_year_id: int | None,
        fiscal_year: str | None = None,
        allow_missing: bool = False,
    ) -> tuple[int | None, str, list[dict[str, Any]]]:
        raw_fys = self._karamad_fiscal_years(conn)
        fy_list = [{"id": fy["id"], "title": fy["title"]} for fy in raw_fys]
        if not raw_fys:
            if allow_missing:
                return None, str(fiscal_year or "").strip(), []
            raise ValueError("هیچ سال مالی در کارآمد یافت نشد.")

        clean_fy = str(fiscal_year or "").strip()
        if clean_fy:
            matched = next((fy for fy in fy_list if fy["title"] == clean_fy), None)
            if matched is not None:
                return matched["id"], matched["title"], fy_list
            if allow_missing:
                return None, clean_fy, fy_list

        by_id = {fy["id"]: fy["title"] for fy in fy_list}
        if fiscal_year_id is not None and not clean_fy:
            if fiscal_year_id not in by_id:
                raise ValueError(f"سال مالی با شناسه {fiscal_year_id} در کارآمد یافت نشد.")
            return fiscal_year_id, by_id[fiscal_year_id], fy_list

        today = date.today()
        for fy in raw_fys:
            ds = _as_date(fy.get("date_start"))
            de = _as_date(fy.get("date_end"))
            if ds and de and ds <= today <= de:
                return fy["id"], fy["title"], fy_list
        return fy_list[0]["id"], fy_list[0]["title"], fy_list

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

    @staticmethod
    def _karamad_date_clauses(
        from_d: date | None, to_d: date | None, alias: str
    ) -> tuple[str, dict[str, Any]]:
        clauses: list[str] = []
        params: dict[str, Any] = {}
        if from_d is not None:
            clauses.append(f"AND {alias}.DateE >= :from_date")
            params["from_date"] = from_d
        if to_d is not None:
            clauses.append(f"AND {alias}.DateE < :to_date_next")
            params["to_date_next"] = to_d + timedelta(days=1)
        return (" " + " ".join(clauses)) if clauses else "", params

    @staticmethod
    def _build_overview_gls_and_totals(
        rows: list[Any],
        *,
        source: str,
        last_gl_codes: tuple[str, ...] = (),
    ) -> tuple[list[dict[str, Any]], float, float, float, int, int]:
        source_label = SOURCE_LABELS[source]
        gl_map: dict[str, dict[str, Any]] = {}
        for r in rows:
            gl_code = _clean_code(r["gl_code"])
            gl_title = str(r["gl_title"] or "").strip()
            sl_code = _clean_code(r["sl_code"])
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
                    "source": source,
                    "source_label": source_label,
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
                    "source": source,
                    "source_label": source_label,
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
            key=lambda g: (1 if g["code"] in last_gl_codes else 0, -g["net_rial"], g["code"]),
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

        return gls, total_debit, total_credit, total_net, total_sls, total_items

    # ---------------------------------------------------------------- overview
    def overview(
        self,
        fiscal_year_id: int | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
        source: str = "rahkaran",
        fiscal_year: str | None = None,
    ) -> dict[str, Any]:
        clean_source = _normalize_source(source)
        clean_fy = str(fiscal_year or "").strip() or None
        from_d = _parse_iso_date(from_date, "از تاریخ")
        to_d = _parse_iso_date(to_date, "تا تاریخ")
        if from_d and to_d and from_d > to_d:
            raise ValueError("تاریخ شروع نمی‌تواند بزرگ‌تر از تاریخ پایان باشد.")
        key = (
            "overview",
            clean_source,
            fiscal_year_id if clean_fy is None else None,
            clean_fy,
            from_d.isoformat() if from_d else None,
            to_d.isoformat() if to_d else None,
        )
        if clean_source == "rahkaran":
            return self._cached(
                key,
                lambda: self._overview_rahkaran(fiscal_year_id, clean_fy, from_d, to_d),
            )
        if clean_source == "karamad":
            return self._cached(
                key,
                lambda: self._overview_karamad(fiscal_year_id, clean_fy, from_d, to_d),
            )
        return self._cached(
            key,
            lambda: self._overview_all(clean_fy, from_d, to_d),
        )

    def _overview_rahkaran(
        self,
        fiscal_year_id: int | None,
        fiscal_year: str | None,
        from_d: date | None,
        to_d: date | None,
        allow_missing: bool = False,
    ) -> dict[str, Any]:
        date_sql, date_params = self._date_clauses(from_d, to_d)
        with self.engine.connect() as conn:
            fy_id, fy_title, fiscal_years = self._resolve_fiscal_year(
                conn, fiscal_year_id, fiscal_year=fiscal_year, allow_missing=allow_missing
            )
            if fy_id is None:
                rows = []
            else:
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

        gls, total_debit, total_credit, total_net, total_sls, total_items = (
            self._build_overview_gls_and_totals(
                rows, source="rahkaran", last_gl_codes=LAST_GL_CODES
            )
        )

        return {
            "status": "success",
            "source": "rahkaran",
            "source_label": SOURCE_LABELS["rahkaran"],
            "fiscal_year_id": fy_id or 0,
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

    def _overview_karamad(
        self,
        fiscal_year_id: int | None,
        fiscal_year: str | None,
        from_d: date | None,
        to_d: date | None,
        allow_missing: bool = False,
    ) -> dict[str, Any]:
        posted_date_sql, date_params = self._karamad_date_clauses(from_d, to_d, "v")
        temp_date_sql, _ = self._karamad_date_clauses(from_d, to_d, "t")
        with self.karamad_engine.connect().execution_options(
            isolation_level=KARAMAD_READ_ISOLATION
        ) as conn:
            fy_id, fy_title, fiscal_years = self._resolve_karamad_fiscal_year(
                conn, fiscal_year_id, fiscal_year=fiscal_year, allow_missing=allow_missing
            )
            if fy_id is None:
                rows = []
            else:
                sql = text(f"""
                    WITH ledger AS (
                        SELECT vl.SLRef, vl.Debtor, vl.Creditor, v.DateE
                        FROM dbo.tblVoucherLines vl
                        JOIN dbo.tblVoucher v ON v.ID = vl.VoucherRef
                        WHERE v.FiscalYear = :fy_id
                          AND (vl.isDeleted = 0 OR vl.isDeleted IS NULL)
                          AND ISNULL(v.KindRef, 0) NOT IN :excluded_vkinds
                          {posted_date_sql}
                        UNION ALL
                        SELECT t.SLRef, t.Debtor, t.Creditor, t.DateE
                        FROM dbo.tblVoucherLinesTemp t
                        WHERE t.FiscalYear = :fy_id
                          AND (t.isDeleted = 0 OR t.isDeleted IS NULL)
                          AND ISNULL(t.Kind, 0) NOT IN :excluded_vkinds
                          {temp_date_sql}
                    )
                    SELECT CAST(g.Code AS NVARCHAR(50)) AS gl_code,
                           LTRIM(RTRIM(g.Name)) AS gl_title,
                           CAST(s.Code AS NVARCHAR(50)) AS sl_code,
                           LTRIM(RTRIM(s.Name)) AS sl_title,
                           SUM(ISNULL(l.Debtor, 0)) AS debit_rial,
                           SUM(ISNULL(l.Creditor, 0)) AS credit_rial,
                           SUM(ISNULL(l.Debtor, 0) - ISNULL(l.Creditor, 0)) AS net_rial,
                           COUNT(*) AS item_count,
                           MAX(l.DateE) AS last_date
                    FROM ledger l
                    JOIN dbo.tblSL s ON s.ID = l.SLRef
                    JOIN dbo.tblGL g ON g.ID = s.GLRef
                    JOIN dbo.tblGoroh gr ON gr.ID = g.GorohRef
                    WHERE gr.Code = :group_code
                    GROUP BY g.Code, g.Name, s.Code, s.Name
                """).bindparams(bindparam("excluded_vkinds", expanding=True))
                params = {
                    "group_code": KARAMAD_EXPENSE_GROUP_CODE,
                    "fy_id": fy_id,
                    "excluded_vkinds": list(KARAMAD_EXCLUDED_VOUCHER_KINDS),
                    **date_params,
                }
                rows = conn.execute(sql, params).mappings().all()

        gls, total_debit, total_credit, total_net, total_sls, total_items = (
            self._build_overview_gls_and_totals(rows, source="karamad")
        )

        return {
            "status": "success",
            "source": "karamad",
            "source_label": SOURCE_LABELS["karamad"],
            "fiscal_year_id": fy_id or 0,
            "fiscal_year_title": fy_title,
            "fiscal_years": fiscal_years,
            "from_date": from_d.isoformat() if from_d else None,
            "to_date": to_d.isoformat() if to_d else None,
            "excluded_gl_codes": [],
            "total_debit_rial": total_debit,
            "total_credit_rial": total_credit,
            "total_net_rial": total_net,
            "gl_count": len(gls),
            "sl_count": total_sls,
            "item_count": total_items,
            "gls": gls,
            "generated_at_jalali": format_jalali_date(date.today()) or "",
            "note": (
                "مرور حساب‌های گروه ۸ (هزینه‌ها) کارآمد شامل اسناد قطعی و ردیف‌های موقت تاییدنشده "
                "و بدون اسناد اختتامیه و بستن حساب. مبالغ خالص = بدهکار منهای بستانکار."
            ),
        }

    def _overview_all(
        self,
        fiscal_year: str | None,
        from_d: date | None,
        to_d: date | None,
    ) -> dict[str, Any]:
        rahkaran_res = self._overview_rahkaran(
            None, fiscal_year, from_d, to_d, allow_missing=True
        )
        target_fy = fiscal_year or rahkaran_res["fiscal_year_title"] or None
        karamad_res = self._overview_karamad(
            None, target_fy, from_d, to_d, allow_missing=True
        )
        resolved_fy = target_fy or karamad_res["fiscal_year_title"]

        seen_titles: set[str] = set()
        all_titles: list[str] = []
        for src_res in (rahkaran_res, karamad_res):
            for fy in src_res.get("fiscal_years") or []:
                t = str(fy.get("title") or "").strip()
                if t and t not in seen_titles:
                    seen_titles.add(t)
                    all_titles.append(t)
        all_titles.sort(key=lambda t: (1, int(t)) if t.isdigit() else (0, 0), reverse=True)
        unified_fys = [
            {"id": int(t) if t.isdigit() else 0, "title": t} for t in all_titles
        ]

        total_debit = _money(rahkaran_res["total_debit_rial"] + karamad_res["total_debit_rial"])
        total_credit = _money(rahkaran_res["total_credit_rial"] + karamad_res["total_credit_rial"])
        total_net = _money(rahkaran_res["total_net_rial"] + karamad_res["total_net_rial"])
        total_items = int(rahkaran_res["item_count"]) + int(karamad_res["item_count"])
        total_sls = int(rahkaran_res["sl_count"]) + int(karamad_res["sl_count"])

        grouped: dict[str, dict[str, Any]] = {}
        for g in list(rahkaran_res["gls"]) + list(karamad_res["gls"]):
            c_key, canonical_title = _gl_consolidation_key(g["title"])
            bucket = grouped.setdefault(
                c_key,
                {"canonical_title": canonical_title, "items": []},
            )
            bucket["items"].append(g)

        combined_gls: list[dict[str, Any]] = []
        for bucket in grouped.values():
            items = bucket["items"]
            sources_present = {item.get("source") for item in items if item.get("source")}
            if len(sources_present) > 1:
                rk_items = [item for item in items if item.get("source") == "rahkaran"]
                kd_items = [item for item in items if item.get("source") == "karamad"]
                rk_net = _money(sum(item["net_rial"] for item in rk_items))
                kd_net = _money(sum(item["net_rial"] for item in kd_items))
                merged_debit = _money(sum(item["debit_rial"] for item in items))
                merged_credit = _money(sum(item["credit_rial"] for item in items))
                merged_net = _money(sum(item["net_rial"] for item in items))
                merged_count = sum(int(item["item_count"]) for item in items)
                codes = []
                for item in sorted(items, key=lambda x: (0 if x.get("source") == "rahkaran" else 1, x["code"])):
                    if item["code"] not in codes:
                        codes.append(item["code"])
                merged_title = (rk_items[0]["title"] if rk_items else None) or bucket["canonical_title"]
                last_date = max((item.get("last_date_jalali") or "" for item in items), default="")
                merged_sls = []
                for item in items:
                    for s in item["sls"]:
                        merged_sls.append(
                            {
                                **s,
                                "share_of_gl_percent": _pct(s["net_rial"], merged_net),
                                "share_of_total_percent": _pct(s["net_rial"], total_net),
                            }
                        )
                merged_sls.sort(key=lambda s: (-s["net_rial"], s["code"]))
                combined_gls.append(
                    {
                        "code": " / ".join(codes),
                        "title": merged_title,
                        "source": "all",
                        "source_label": "تجمیعی",
                        "is_consolidated": True,
                        "source_totals": {
                            "rahkaran_net_rial": rk_net,
                            "karamad_net_rial": kd_net,
                        },
                        "debit_rial": merged_debit,
                        "credit_rial": merged_credit,
                        "net_rial": merged_net,
                        "share_percent": _pct(merged_net, total_net),
                        "sl_count": len(merged_sls),
                        "item_count": merged_count,
                        "last_date_jalali": last_date,
                        "sls": merged_sls,
                    }
                )
            else:
                for g in items:
                    copied_sls = [
                        {
                            **s,
                            "share_of_total_percent": _pct(s["net_rial"], total_net),
                        }
                        for s in g["sls"]
                    ]
                    combined_gls.append(
                        {
                            **g,
                            "is_consolidated": False,
                            "share_percent": _pct(g["net_rial"], total_net),
                            "sls": copied_sls,
                        }
                    )
        combined_gls.sort(key=lambda g: (-g["net_rial"], g["code"]))

        return {
            "status": "success",
            "source": "all",
            "source_label": SOURCE_LABELS["all"],
            "fiscal_year_id": int(resolved_fy) if str(resolved_fy).isdigit() else 0,
            "fiscal_year_title": resolved_fy,
            "fiscal_years": unified_fys,
            "from_date": from_d.isoformat() if from_d else None,
            "to_date": to_d.isoformat() if to_d else None,
            "excluded_gl_codes": list(EXCLUDED_GL_CODES),
            "total_debit_rial": total_debit,
            "total_credit_rial": total_credit,
            "total_net_rial": total_net,
            "gl_count": len(combined_gls),
            "sl_count": total_sls,
            "item_count": total_items,
            "gls": combined_gls,
            "source_breakdown": {
                "rahkaran": {
                    "label": SOURCE_LABELS["rahkaran"],
                    "debit_rial": rahkaran_res["total_debit_rial"],
                    "credit_rial": rahkaran_res["total_credit_rial"],
                    "net_rial": rahkaran_res["total_net_rial"],
                    "share_percent": _pct(rahkaran_res["total_net_rial"], total_net),
                    "gl_count": rahkaran_res["gl_count"],
                    "sl_count": rahkaran_res["sl_count"],
                    "item_count": rahkaran_res["item_count"],
                },
                "karamad": {
                    "label": SOURCE_LABELS["karamad"],
                    "debit_rial": karamad_res["total_debit_rial"],
                    "credit_rial": karamad_res["total_credit_rial"],
                    "net_rial": karamad_res["total_net_rial"],
                    "share_percent": _pct(karamad_res["total_net_rial"], total_net),
                    "gl_count": karamad_res["gl_count"],
                    "sl_count": karamad_res["sl_count"],
                    "item_count": karamad_res["item_count"],
                },
            },
            "generated_at_jalali": format_jalali_date(date.today()) or "",
            "note": (
                "مرور تجمیعی هزینه‌های راهکاران (گروه ۷۱ بدون ۷۱۶۰، ۷۱۷۰ و ۷۱۸۰) و "
                "کارآمد (گروه ۸ شامل اسناد قطعی و موقت) بدون اسناد بستن حساب و اختتامیه."
            ),
        }

    # ------------------------------------------------------------------ detail
    @staticmethod
    def _build_sl_detail_response(
        *,
        source: str,
        sl_meta: Any,
        fy_id: int,
        fy_title: str,
        from_d: date | None,
        to_d: date | None,
        totals_row: Any,
        by_dl_rows: list[Any],
        filtered_count: int,
        item_rows: list[Any],
        limit: int,
        offset: int,
    ) -> dict[str, Any]:
        has_more = len(item_rows) > limit
        page_rows = item_rows[:limit]

        by_dl = [
            {
                "dl_code": _clean_code(r["dl_code"]),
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
                    "voucher_item_id": int(r["voucher_item_id"] or 0),
                    "voucher_number": str(r["voucher_number"] or "").strip(),
                    "date_iso": v_date.isoformat() if v_date else "",
                    "date_jalali": format_jalali_date(v_date) or "",
                    "row_number": int(r["row_number"] or 0),
                    "description": str(r["description"] or "").strip(),
                    "voucher_description": str(r["voucher_description"] or "").strip(),
                    "voucher_type": str(r["voucher_type"] or "").strip(),
                    "dl4_code": _clean_code(r["dl4_code"]),
                    "dl4_title": str(r["dl4_title"] or "").strip(),
                    "dl5_code": _clean_code(r["dl5_code"]),
                    "dl5_title": str(r["dl5_title"] or "").strip(),
                    "debit_rial": _money(r["debit_rial"]),
                    "credit_rial": _money(r["credit_rial"]),
                    "net_rial": _money(r["net_rial"]),
                }
            )

        return {
            "status": "success",
            "source": source,
            "source_label": SOURCE_LABELS[source],
            "sl_code": _clean_code(sl_meta["sl_code"]),
            "sl_title": str(sl_meta["sl_title"] or "").strip(),
            "gl_code": _clean_code(sl_meta["gl_code"]),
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
        source: str = "rahkaran",
        fiscal_year: str | None = None,
    ) -> dict[str, Any]:
        clean_source = _normalize_source(source)
        if clean_source == "all":
            raise ValueError("برای مشاهده ریز حساب معین باید منبع (راهکاران یا کارآمد) مشخص باشد.")
        clean_sl = str(sl_code or "").strip()
        if not clean_sl:
            raise ValueError("کد حساب معین الزامی است.")
        clean_fy = str(fiscal_year or "").strip() or None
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
            clean_source,
            clean_sl,
            fiscal_year_id if clean_fy is None else None,
            clean_fy,
            from_d.isoformat() if from_d else None,
            to_d.isoformat() if to_d else None,
            clean_dl,
            clean_search,
            safe_limit,
            safe_offset,
        )
        fn = self._sl_detail if clean_source == "rahkaran" else self._sl_detail_karamad
        return self._cached(
            key,
            lambda: fn(
                clean_sl,
                fiscal_year_id,
                clean_fy,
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
        fiscal_year: str | None,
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

            fy_id, fy_title, _ = self._resolve_fiscal_year(
                conn, fiscal_year_id, fiscal_year=fiscal_year
            )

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

        return self._build_sl_detail_response(
            source="rahkaran",
            sl_meta=sl_meta,
            fy_id=fy_id or 0,
            fy_title=fy_title,
            from_d=from_d,
            to_d=to_d,
            totals_row=totals_row,
            by_dl_rows=by_dl_rows,
            filtered_count=filtered_count,
            item_rows=item_rows,
            limit=limit,
            offset=offset,
        )

    def _sl_detail_karamad(
        self,
        sl_code: str,
        fiscal_year_id: int | None,
        fiscal_year: str | None,
        from_d: date | None,
        to_d: date | None,
        dl_code: str | None,
        search: str,
        limit: int,
        offset: int,
    ) -> dict[str, Any]:
        posted_date_sql, date_params = self._karamad_date_clauses(from_d, to_d, "v")
        temp_date_sql, _ = self._karamad_date_clauses(from_d, to_d, "t")
        with self.karamad_engine.connect().execution_options(
            isolation_level=KARAMAD_READ_ISOLATION
        ) as conn:
            sl_meta = conn.execute(
                text("""
                    SELECT s.ID AS sl_id,
                           CAST(s.Code AS NVARCHAR(50)) AS sl_code,
                           LTRIM(RTRIM(s.Name)) AS sl_title,
                           CAST(g.Code AS NVARCHAR(50)) AS gl_code,
                           LTRIM(RTRIM(g.Name)) AS gl_title,
                           gr.Code AS group_code
                    FROM dbo.tblSL s
                    JOIN dbo.tblGL g ON g.ID = s.GLRef
                    JOIN dbo.tblGoroh gr ON gr.ID = g.GorohRef
                    WHERE CAST(s.Code AS NVARCHAR(50)) = :sl_code
                """),
                {"sl_code": sl_code},
            ).mappings().first()

            if not sl_meta:
                raise ValueError(f"حساب معین {sl_code} در کارآمد یافت نشد.")
            if int(sl_meta["group_code"] or 0) != KARAMAD_EXPENSE_GROUP_CODE:
                raise ValueError(f"حساب معین {sl_code} در گروه هزینه‌های کارآمد (۸) نیست.")

            fy_id, fy_title, _ = self._resolve_karamad_fiscal_year(
                conn, fiscal_year_id, fiscal_year=fiscal_year
            )

            ledger_cte = f"""
                WITH ledger AS (
                    SELECT CAST(ISNULL(vl.inx, 0) AS BIGINT) AS voucher_item_id,
                           CAST(v.VoucherNo AS NVARCHAR(50)) AS voucher_number,
                           v.DateE AS voucher_date,
                           ISNULL(vl.[Row], 0) AS row_number,
                           COALESCE(NULLIF(LTRIM(RTRIM(vl.Description)), N''), LTRIM(RTRIM(ISNULL(v.Description, N'')))) AS description,
                           LTRIM(RTRIM(ISNULL(v.Description, N''))) AS voucher_description,
                           LTRIM(RTRIM(ISNULL(vk.Name, N''))) AS voucher_type,
                           vl.DLRef AS dl1_ref,
                           vl.DL2Ref AS dl2_ref,
                           ISNULL(vl.Debtor, 0) AS debit_rial,
                           ISNULL(vl.Creditor, 0) AS credit_rial,
                           ISNULL(vl.Debtor, 0) - ISNULL(vl.Creditor, 0) AS net_rial,
                           ISNULL(v.VoucherNo, 0) AS sort_vno
                    FROM dbo.tblVoucherLines vl
                    JOIN dbo.tblVoucher v ON v.ID = vl.VoucherRef
                    LEFT JOIN dbo.tblVoucherKind vk ON vk.ID = v.KindRef
                    WHERE vl.SLRef = :sl_id
                      AND v.FiscalYear = :fy_id
                      AND (vl.isDeleted = 0 OR vl.isDeleted IS NULL)
                      AND ISNULL(v.KindRef, 0) NOT IN :excluded_vkinds
                      {posted_date_sql}
                    UNION ALL
                    SELECT -CAST(ISNULL(t.inx, 0) AS BIGINT) AS voucher_item_id,
                           N'موقت' AS voucher_number,
                           t.DateE AS voucher_date,
                           ISNULL(t.[Row], 0) AS row_number,
                           LTRIM(RTRIM(ISNULL(t.Description, N''))) AS description,
                           N'' AS voucher_description,
                           CASE WHEN vk.Name IS NOT NULL AND LTRIM(RTRIM(vk.Name)) <> N''
                                THEN LTRIM(RTRIM(vk.Name)) + N' (موقت)'
                                ELSE N'موقت' END AS voucher_type,
                           t.DLRef AS dl1_ref,
                           t.DL2Ref AS dl2_ref,
                           ISNULL(t.Debtor, 0) AS debit_rial,
                           ISNULL(t.Creditor, 0) AS credit_rial,
                           ISNULL(t.Debtor, 0) - ISNULL(t.Creditor, 0) AS net_rial,
                           999999999 AS sort_vno
                    FROM dbo.tblVoucherLinesTemp t
                    LEFT JOIN dbo.tblVoucherKind vk ON vk.ID = t.Kind
                    WHERE t.SLRef = :sl_id
                      AND t.FiscalYear = :fy_id
                      AND (t.isDeleted = 0 OR t.isDeleted IS NULL)
                      AND ISNULL(t.Kind, 0) NOT IN :excluded_vkinds
                      {temp_date_sql}
                )
            """

            base_params: dict[str, Any] = {
                "sl_id": int(sl_meta["sl_id"]),
                "fy_id": fy_id,
                "excluded_vkinds": list(KARAMAD_EXCLUDED_VOUCHER_KINDS),
                **date_params,
            }

            totals_row = conn.execute(
                text(f"""
                    {ledger_cte}
                    SELECT SUM(l.debit_rial) AS debit_rial,
                           SUM(l.credit_rial) AS credit_rial,
                           SUM(l.net_rial) AS net_rial,
                           COUNT(*) AS item_count
                    FROM ledger l
                """).bindparams(bindparam("excluded_vkinds", expanding=True)),
                base_params,
            ).mappings().first()

            by_dl_rows = conn.execute(
                text(f"""
                    {ledger_cte}
                    SELECT CASE WHEN l.dl1_ref IS NULL OR l.dl1_ref = 0 THEN N''
                                ELSE LTRIM(RTRIM(ISNULL(CAST(d1.Code AS NVARCHAR(50)), N''))) END AS dl_code,
                           CASE WHEN l.dl1_ref IS NULL OR l.dl1_ref = 0 THEN N''
                                ELSE LTRIM(RTRIM(ISNULL(d1.Name, N''))) END AS dl_title,
                           SUM(l.debit_rial) AS debit_rial,
                           SUM(l.credit_rial) AS credit_rial,
                           SUM(l.net_rial) AS net_rial,
                           COUNT(*) AS item_count
                    FROM ledger l
                    LEFT JOIN dbo.tblDL d1 ON d1.ID = l.dl1_ref
                    GROUP BY CASE WHEN l.dl1_ref IS NULL OR l.dl1_ref = 0 THEN N''
                                  ELSE LTRIM(RTRIM(ISNULL(CAST(d1.Code AS NVARCHAR(50)), N''))) END,
                             CASE WHEN l.dl1_ref IS NULL OR l.dl1_ref = 0 THEN N''
                                  ELSE LTRIM(RTRIM(ISNULL(d1.Name, N''))) END
                """).bindparams(bindparam("excluded_vkinds", expanding=True)),
                base_params,
            ).mappings().all()

            filter_clauses: list[str] = []
            filter_params = dict(base_params)
            if dl_code is not None:
                if dl_code in ("", "__none__"):
                    filter_clauses.append("AND (l.dl1_ref IS NULL OR l.dl1_ref = 0)")
                else:
                    filter_clauses.append(
                        "AND l.dl1_ref IS NOT NULL AND l.dl1_ref <> 0 "
                        "AND LTRIM(RTRIM(ISNULL(CAST(d1.Code AS NVARCHAR(50)), N''))) = :dl_code"
                    )
                    filter_params["dl_code"] = dl_code
            if search:
                filter_clauses.append(
                    "AND ("
                    "l.description LIKE :search_pat "
                    "OR l.voucher_description LIKE :search_pat "
                    "OR l.voucher_number LIKE :search_pat "
                    "OR ISNULL(d1.Name, N'') LIKE :search_pat "
                    "OR ISNULL(CAST(d1.Code AS NVARCHAR(50)), N'') LIKE :search_pat "
                    "OR ISNULL(d2.Name, N'') LIKE :search_pat"
                    ")"
                )
                filter_params["search_pat"] = f"%{search}%"
            filter_sql = ("WHERE " + " AND ".join(c[4:] for c in filter_clauses)) if filter_clauses else ""

            filtered_count = int(
                conn.execute(
                    text(f"""
                        {ledger_cte}
                        SELECT COUNT(*)
                        FROM ledger l
                        LEFT JOIN dbo.tblDL d1 ON d1.ID = l.dl1_ref
                        LEFT JOIN dbo.tblDL d2 ON d2.ID = l.dl2_ref
                        {filter_sql}
                    """).bindparams(bindparam("excluded_vkinds", expanding=True)),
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
                    {ledger_cte}
                    SELECT l.voucher_item_id,
                           l.voucher_number,
                           l.voucher_date,
                           l.row_number,
                           l.description,
                           l.voucher_description,
                           l.voucher_type,
                           CASE WHEN l.dl1_ref IS NULL OR l.dl1_ref = 0 THEN N''
                                ELSE LTRIM(RTRIM(ISNULL(CAST(d1.Code AS NVARCHAR(50)), N''))) END AS dl4_code,
                           CASE WHEN l.dl1_ref IS NULL OR l.dl1_ref = 0 THEN N''
                                ELSE LTRIM(RTRIM(ISNULL(d1.Name, N''))) END AS dl4_title,
                           CASE WHEN l.dl2_ref IS NULL OR l.dl2_ref = 0 THEN N''
                                ELSE LTRIM(RTRIM(ISNULL(CAST(d2.Code AS NVARCHAR(50)), N''))) END AS dl5_code,
                           CASE WHEN l.dl2_ref IS NULL OR l.dl2_ref = 0 THEN N''
                                ELSE LTRIM(RTRIM(ISNULL(d2.Name, N''))) END AS dl5_title,
                           l.debit_rial,
                           l.credit_rial,
                           l.net_rial
                    FROM ledger l
                    LEFT JOIN dbo.tblDL d1 ON d1.ID = l.dl1_ref
                    LEFT JOIN dbo.tblDL d2 ON d2.ID = l.dl2_ref
                    {filter_sql}
                    ORDER BY l.voucher_date DESC, l.sort_vno DESC, l.row_number ASC, l.voucher_item_id DESC
                    OFFSET :offset_rows ROWS FETCH NEXT :fetch_rows ROWS ONLY
                """).bindparams(bindparam("excluded_vkinds", expanding=True)),
                item_params,
            ).mappings().all()

        return self._build_sl_detail_response(
            source="karamad",
            sl_meta=sl_meta,
            fy_id=fy_id or 0,
            fy_title=fy_title,
            from_d=from_d,
            to_d=to_d,
            totals_row=totals_row,
            by_dl_rows=by_dl_rows,
            filtered_count=filtered_count,
            item_rows=item_rows,
            limit=limit,
            offset=offset,
        )

    # ---------------------------------------------------- sales vs expenses analysis
    def _rahkaran_sales_and_monthly_expenses(self, fiscal_year: str) -> dict[str, Any]:
        monthly_sales: dict[int, float] = defaultdict(float)
        monthly_expenses: dict[int, float] = defaultdict(float)
        channel_map = self.channel_map
        with self.engine.connect() as conn:
            fy_id, _, _ = self._resolve_fiscal_year(
                conn, None, fiscal_year=fiscal_year, allow_missing=True
            )
            if fy_id is None:
                return {"total_sales_rial": 0.0, "monthly_sales": {}, "monthly_expenses": {}}

            sales_sql = text("""
                SELECT s.Code AS sl_code,
                       LTRIM(RTRIM(ISNULL(vi.DLLevel4, ''))) AS dl_code,
                       LTRIM(RTRIM(ISNULL(d4.Title, ''))) AS dl_title,
                       v.Date AS voucher_date,
                       SUM(ISNULL(vi.Credit, 0) - ISNULL(vi.Debit, 0)) AS credit_minus_debit
                FROM FIN3.VoucherItem vi
                JOIN FIN3.Voucher v ON v.VoucherID = vi.VoucherRef
                JOIN FIN3.SL s ON s.SLID = vi.SLRef
                LEFT JOIN FIN3.DL d4 ON d4.Code = vi.DLLevel4 AND d4.DLTypeRef = vi.DLTypeRef4
                WHERE v.FiscalYearRef = :fy_id
                  AND v.VoucherTypeRef NOT IN :excluded_vtypes
                  AND s.Code IN :sales_sl_codes
                GROUP BY s.Code,
                         LTRIM(RTRIM(ISNULL(vi.DLLevel4, ''))),
                         LTRIM(RTRIM(ISNULL(d4.Title, ''))),
                         v.Date
            """).bindparams(
                bindparam("sales_sl_codes", expanding=True),
                bindparam("excluded_vtypes", expanding=True),
            )
            sales_rows = conn.execute(
                sales_sql,
                {
                    "fy_id": fy_id,
                    "sales_sl_codes": list(RAHKARAN_SALES_SL_CODES),
                    "excluded_vtypes": list(EXCLUDED_VOUCHER_TYPES),
                },
            ).mappings().all()

            expense_sql = text("""
                SELECT v.Date AS voucher_date,
                       SUM(ISNULL(vi.Debit, 0) - ISNULL(vi.Credit, 0)) AS debit_minus_credit
                FROM FIN3.VoucherItem vi
                JOIN FIN3.Voucher v ON v.VoucherID = vi.VoucherRef
                JOIN FIN3.SL s ON s.SLID = vi.SLRef
                JOIN FIN3.GL g ON g.GLID = s.GLRef
                JOIN FIN3.AccountGroup ag ON ag.AccountGroupID = g.AccountGroupRef
                WHERE v.FiscalYearRef = :fy_id
                  AND v.VoucherTypeRef NOT IN :excluded_vtypes
                  AND ag.Code = :expense_group_code
                  AND g.Code NOT IN :excluded_gls
                GROUP BY v.Date
            """).bindparams(
                bindparam("excluded_gls", expanding=True),
                bindparam("excluded_vtypes", expanding=True),
            )
            expense_rows = conn.execute(
                expense_sql,
                {
                    "fy_id": fy_id,
                    "expense_group_code": EXPENSE_GROUP_CODE,
                    "excluded_gls": list(EXCLUDED_GL_CODES),
                    "excluded_vtypes": list(EXCLUDED_VOUCHER_TYPES),
                },
            ).mappings().all()

        for r in sales_rows:
            m = _jalali_month_of(_as_date(r["voucher_date"]))
            if m is None:
                continue
            ch = _classify_rahkaran_sales_channel(
                _clean_code(r["sl_code"]),
                str(r["dl_code"] or "").strip(),
                str(r["dl_title"] or "").strip(),
                channel_map,
            )
            if ch in ("b2b", "export"):
                monthly_sales[m] += float(r["credit_minus_debit"] or 0)

        for r in expense_rows:
            m = _jalali_month_of(_as_date(r["voucher_date"]))
            if m is None:
                continue
            monthly_expenses[m] += float(r["debit_minus_credit"] or 0)

        return {
            "total_sales_rial": _money(sum(monthly_sales.values())),
            "monthly_sales": {m: _money(v) for m, v in monthly_sales.items()},
            "monthly_expenses": {m: _money(v) for m, v in monthly_expenses.items()},
        }

    def _karamad_sales_and_monthly_expenses(self, fiscal_year: str) -> dict[str, Any]:
        monthly_sales: dict[int, float] = defaultdict(float)
        monthly_expenses: dict[int, float] = defaultdict(float)
        with self.karamad_engine.connect().execution_options(
            isolation_level=KARAMAD_READ_ISOLATION
        ) as conn:
            fy_id, _, _ = self._resolve_karamad_fiscal_year(
                conn, None, fiscal_year=fiscal_year, allow_missing=True
            )
            if fy_id is None:
                return {"total_sales_rial": 0.0, "monthly_sales": {}, "monthly_expenses": {}}

            sql = text("""
                WITH ledger AS (
                    SELECT v.BranchRef, vl.SLRef, vl.Debtor, vl.Creditor, v.DateE
                    FROM dbo.tblVoucherLines vl
                    JOIN dbo.tblVoucher v ON v.ID = vl.VoucherRef
                    WHERE v.FiscalYear = :fy_id
                      AND (vl.isDeleted = 0 OR vl.isDeleted IS NULL)
                      AND ISNULL(v.KindRef, 0) NOT IN :excluded_vkinds
                    UNION ALL
                    SELECT t.BranchRef, t.SLRef, t.Debtor, t.Creditor, t.DateE
                    FROM dbo.tblVoucherLinesTemp t
                    WHERE t.FiscalYear = :fy_id
                      AND (t.isDeleted = 0 OR t.isDeleted IS NULL)
                      AND ISNULL(t.Kind, 0) NOT IN :excluded_vkinds
                )
                SELECT gr.Code AS group_code,
                       g.Code AS gl_code,
                       ISNULL(LTRIM(RTRIM(b.Name)), N'') AS branch_name,
                       l.DateE AS voucher_date,
                       SUM(ISNULL(l.Creditor, 0) - ISNULL(l.Debtor, 0)) AS credit_minus_debit,
                       SUM(ISNULL(l.Debtor, 0) - ISNULL(l.Creditor, 0)) AS debit_minus_credit
                FROM ledger l
                JOIN dbo.tblSL s ON s.ID = l.SLRef
                JOIN dbo.tblGL g ON g.ID = s.GLRef
                JOIN dbo.tblGoroh gr ON gr.ID = g.GorohRef
                LEFT JOIN dbo.tblBranch b ON b.ID = l.BranchRef
                WHERE gr.Code = :expense_group_code
                   OR g.Code IN :sales_gl_codes
                GROUP BY gr.Code, g.Code, ISNULL(LTRIM(RTRIM(b.Name)), N''), l.DateE
            """).bindparams(
                bindparam("excluded_vkinds", expanding=True),
                bindparam("sales_gl_codes", expanding=True),
            )
            rows = conn.execute(
                sql,
                {
                    "fy_id": fy_id,
                    "sales_gl_codes": list(KARAMAD_SALES_GL_CODES),
                    "expense_group_code": KARAMAD_EXPENSE_GROUP_CODE,
                    "excluded_vkinds": list(KARAMAD_EXCLUDED_VOUCHER_KINDS),
                },
            ).mappings().all()

        for r in rows:
            m = _jalali_month_of(_as_date(r["voucher_date"]))
            if m is None:
                continue
            grp = int(r["group_code"])
            gl_code = int(r["gl_code"])
            if gl_code in KARAMAD_SALES_GL_CODES:
                if _classify_karamad_sales_branch(str(r["branch_name"] or "")) is not None:
                    monthly_sales[m] += float(r["credit_minus_debit"] or 0)
            elif grp == KARAMAD_EXPENSE_GROUP_CODE:
                monthly_expenses[m] += float(r["debit_minus_credit"] or 0)

        return {
            "total_sales_rial": _money(sum(monthly_sales.values())),
            "monthly_sales": {m: _money(v) for m, v in monthly_sales.items()},
            "monthly_expenses": {m: _money(v) for m, v in monthly_expenses.items()},
        }

    @staticmethod
    def _format_toman_short(rial: float) -> str:
        toman = rial / 10.0
        abs_t = abs(toman)
        sign = "-" if toman < 0 else ""
        if abs_t >= 1e9:
            return f"{sign}{abs_t / 1e9:.2f} میلیارد تومان"
        if abs_t >= 1e6:
            return f"{sign}{abs_t / 1e6:.1f} میلیون تومان"
        return f"{sign}{round(abs_t):,} تومان"

    def sales_analysis(
        self,
        source: str = "all",
        years: tuple[str, ...] = ("1405", "1404"),
    ) -> dict[str, Any]:
        clean_source = _normalize_source(source)
        clean_years = tuple(str(y).strip() for y in years if str(y).strip()) or ("1405", "1404")
        key = ("sales_analysis", clean_source, clean_years)
        return self._cached(
            key,
            lambda: self._build_sales_analysis(clean_source, clean_years),
        )

    def _build_sales_analysis(
        self,
        source: str,
        years: tuple[str, ...],
    ) -> dict[str, Any]:
        year_reports: dict[str, dict[str, Any]] = {}
        for yr in years:
            ov = self.overview(source=source, fiscal_year=yr)
            total_expenses = _money(ov["total_net_rial"])
            m_sales: dict[int, float] = defaultdict(float)
            m_expenses: dict[int, float] = defaultdict(float)
            total_sales = 0.0

            if source in ("rahkaran", "all"):
                rk_se = self._rahkaran_sales_and_monthly_expenses(yr)
                total_sales += rk_se["total_sales_rial"]
                for m, val in rk_se["monthly_sales"].items():
                    m_sales[m] += val
                for m, val in rk_se["monthly_expenses"].items():
                    m_expenses[m] += val

            if source in ("karamad", "all"):
                kd_se = self._karamad_sales_and_monthly_expenses(yr)
                total_sales += kd_se["total_sales_rial"]
                for m, val in kd_se["monthly_sales"].items():
                    m_sales[m] += val
                for m, val in kd_se["monthly_expenses"].items():
                    m_expenses[m] += val

            total_sales = _money(total_sales)
            ratio_pct = _pct(total_expenses, total_sales)
            net_after = _money(total_sales - total_expenses)
            sales_per_expense = round(total_sales / total_expenses, 2) if total_expenses > 0 else 0.0

            top_categories = [
                {
                    "code": g["code"],
                    "title": g["title"],
                    "source": g.get("source", source),
                    "source_label": g.get("source_label", SOURCE_LABELS.get(source, "")),
                    "is_consolidated": bool(g.get("is_consolidated")),
                    "net_rial": g["net_rial"],
                    "share_of_expenses_pct": g["share_percent"],
                    "pct_of_sales": _pct(g["net_rial"], total_sales),
                }
                for g in ov["gls"][:8]
            ]

            monthly = []
            for m in range(2, 13):
                s_val = _money(m_sales.get(m, 0.0))
                e_val = _money(m_expenses.get(m, 0.0))
                if s_val == 0.0 and e_val == 0.0:
                    continue
                monthly.append(
                    {
                        "month": m,
                        "month_label": JALALI_MONTH_NAMES[m - 1],
                        "sales_rial": s_val,
                        "expenses_rial": e_val,
                        "expense_to_sales_pct": _pct(e_val, s_val),
                    }
                )

            year_reports[yr] = {
                "fiscal_year": yr,
                "total_sales_rial": total_sales,
                "total_expenses_rial": total_expenses,
                "expense_to_sales_pct": ratio_pct,
                "net_after_expenses_rial": net_after,
                "sales_per_expense_ratio": sales_per_expense,
                "top_categories": top_categories,
                "monthly": monthly,
            }

        insights: list[str] = []
        comparison: dict[str, Any] = {
            "current_year": years[0] if years else "",
            "previous_year": years[1] if len(years) > 1 else "",
            "ratio_diff_pp": 0.0,
            "status": "stable",
            "insights": insights,
        }

        if len(years) >= 2:
            cur_y, prev_y = years[0], years[1]
            cur = year_reports[cur_y]
            prev = year_reports[prev_y]
            diff_pp = round(cur["expense_to_sales_pct"] - prev["expense_to_sales_pct"], 2)
            status = "improved" if diff_pp < -0.1 else ("worsened" if diff_pp > 0.1 else "stable")
            comparison["ratio_diff_pp"] = diff_pp
            comparison["status"] = status

            if cur["total_sales_rial"] > 0:
                insights.append(
                    f"در سال {cur_y} نسبت کل هزینه‌ها به فروش {cur['expense_to_sales_pct']}٪ بوده است "
                    f"({self._format_toman_short(cur['total_expenses_rial'])} هزینه در برابر "
                    f"{self._format_toman_short(cur['total_sales_rial'])} فروش)."
                )
            if prev["total_sales_rial"] > 0:
                insights.append(
                    f"در سال {prev_y} این نسبت {prev['expense_to_sales_pct']}٪ بوده است "
                    f"({self._format_toman_short(prev['total_expenses_rial'])} هزینه در برابر "
                    f"{self._format_toman_short(prev['total_sales_rial'])} فروش)."
                )
            if cur["total_sales_rial"] > 0 and prev["total_sales_rial"] > 0:
                if status == "improved":
                    insights.append(
                        f"نسبت هزینه به فروش در {cur_y} نسبت به {prev_y} به اندازه {abs(diff_pp)} واحد درصد کاهش (بهبود بهره‌وری) داشته است."
                    )
                elif status == "worsened":
                    insights.append(
                        f"نسبت هزینه به فروش در {cur_y} نسبت به {prev_y} به اندازه {diff_pp} واحد درصد افزایش یافته است."
                    )
                else:
                    insights.append(
                        f"نسبت هزینه به فروش در {cur_y} نسبت به {prev_y} تقریباً ثابت مانده است."
                    )
            if cur["top_categories"]:
                top_cat = cur["top_categories"][0]
                insights.append(
                    f"بزرگ‌ترین سرفصل هزینه در {cur_y} «{top_cat['title']}» است که "
                    f"{top_cat['pct_of_sales']}٪ از فروش ({top_cat['share_of_expenses_pct']}٪ از کل هزینه‌ها) را به خود اختصاص داده است."
                )

        return {
            "status": "success",
            "source": source,
            "source_label": SOURCE_LABELS[source],
            "years": year_reports,
            "comparison": comparison,
            "generated_at_jalali": format_jalali_date(date.today()) or "",
        }
