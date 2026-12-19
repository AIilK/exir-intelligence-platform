"""Core business logic and transactional SQLite operations for Collections."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from db import connect, utc_now_iso

_PERSIAN_ARABIC_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def _to_en_digits(text: str | None) -> str:
    return str(text or "").translate(_PERSIAN_ARABIC_DIGITS)


def _jalali_to_gregorian(jy: int, jm: int, jd: int) -> date:
    jy_adj = jy + 1595
    days = (
        -355668
        + 365 * jy_adj
        + (jy_adj // 33) * 8
        + ((jy_adj % 33) + 3) // 4
        + jd
        + ((jm - 1) * 31 if jm < 7 else (jm - 7) * 30 + 186)
    )
    gy = 400 * (days // 146097)
    days %= 146097
    if days > 36524:
        days -= 1
        gy += 100 * (days // 36524)
        days %= 36524
        if days >= 365:
            days += 1
    gy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        gy += (days - 1) // 365
        days = (days - 1) % 365
    gd = days + 1
    leap = gy % 4 == 0 and (gy % 100 != 0 or gy % 400 == 0)
    m_days = [0, 31, 29 if leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    gm = 1
    while gm <= 12 and gd > m_days[gm]:
        gd -= m_days[gm]
        gm += 1
    return date(gy, gm, gd)


def parse_jalali_to_date(j_str: str | None) -> date | None:
    raw = _to_en_digits(j_str).strip()
    if not raw:
        return None
    m = re.match(r"^(1[34]\d{2})[/.-](\d{1,2})[/.-](\d{1,2})", raw)
    if not m:
        return None
    jy, jm, jd = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= jm <= 12 and 1 <= jd <= 31):
        return None
    try:
        return _jalali_to_gregorian(jy, jm, jd)
    except ValueError:
        return None


def _effective_oldest_debt_date(row: dict[str, Any], fiscal_year: str = "1405") -> tuple[str, str]:
    """Return (parseable_jalali_date, display_jalali_date) aligned with active-FY ledger months when available."""
    raw_oldest = str(row.get("oldest_unpaid_invoice_date_jalali") or "").strip()
    raw_last_inv = str(row.get("last_invoice_date_jalali") or "").strip()
    ledger_months = row.get("ledger_months")
    if isinstance(ledger_months, dict) and ledger_months:
        positive_months: list[int] = []
        for raw_m, raw_amt in ledger_months.items():
            try:
                m_int = int(str(raw_m).strip())
            except (TypeError, ValueError):
                continue
            if 1 <= m_int <= 12 and float(raw_amt or 0) > 0:
                positive_months.append(m_int)
        if positive_months:
            earliest_prefix = f"{fiscal_year}/{min(positive_months):02d}"
            if _to_en_digits(raw_oldest).startswith(earliest_prefix):
                return raw_oldest, raw_oldest
            return f"{earliest_prefix}/01", earliest_prefix
    fallback = raw_oldest or raw_last_inv
    return fallback, raw_oldest


def compute_auto_priority(row: dict[str, Any], today: date | None = None) -> dict[str, Any]:
    """Compute automatic collection priority from debt age, amount, returned cheques, and payment recency."""
    ref_today = today or date.today()
    debt_rial = float(row.get("debt_rial") or 0)
    returned_rial = float(row.get("returned_cheque_rial") or 0)

    oldest_str, display_oldest = _effective_oldest_debt_date(row)
    oldest_dt = parse_jalali_to_date(oldest_str)
    debt_age_days = max(0, (ref_today - oldest_dt).days) if oldest_dt else None

    last_pay_dt = parse_jalali_to_date(row.get("last_payment_date_jalali"))
    last_payment_age_days = max(0, (ref_today - last_pay_dt).days) if last_pay_dt else None

    if debt_rial <= 0:
        return {
            "auto_priority": "low",
            "auto_priority_label": "پایین",
            "priority_score": 0,
            "priority_reasons": [],
            "debt_age_days": debt_age_days,
            "effective_oldest_debt_jalali": display_oldest,
        }

    score = 0
    reasons: list[str] = []

    if debt_age_days is not None:
        if debt_age_days >= 180:
            score += 45
            reasons.append("قدمت بالای ۶ ماه")
        elif debt_age_days >= 90:
            score += 35
            reasons.append("قدمت ۳ تا ۶ ماه")
        elif debt_age_days >= 45:
            score += 22
            reasons.append("قدمت ۱.۵ تا ۳ ماه")
        elif debt_age_days >= 20:
            score += 10
            reasons.append("قدمت ۲۰ تا ۴۵ روز")

    if debt_rial >= 1_000_000_000:
        score += 35
        reasons.append("بدهی بالای ۱۰۰ م.ت")
    elif debt_rial >= 500_000_000:
        score += 28
        reasons.append("بدهی ۵۰ تا ۱۰۰ م.ت")
    elif debt_rial >= 200_000_000:
        score += 20
        reasons.append("بدهی ۲۰ تا ۵۰ م.ت")
    elif debt_rial >= 50_000_000:
        score += 10
        reasons.append("بدهی ۵ تا ۲۰ م.ت")

    if returned_rial >= 100_000_000:
        score += 20
        reasons.append("چک برگشتی سنگین")
    elif returned_rial > 0:
        score += 15
        reasons.append("دارای چک برگشتی")

    if debt_age_days is not None and debt_age_days >= 45 and (
        last_payment_age_days is None or last_payment_age_days >= 90
    ):
        score += 5
        reasons.append("عدم پرداخت اخیر")

    score = min(100, score)
    if score >= 65:
        tier, label = "critical", "فوری"
    elif score >= 45:
        tier, label = "high", "بالا"
    elif score >= 25:
        tier, label = "medium", "متوسط"
    else:
        tier, label = "low", "پایین"

    return {
        "auto_priority": tier,
        "auto_priority_label": label,
        "priority_score": score,
        "priority_reasons": reasons,
        "debt_age_days": debt_age_days,
        "effective_oldest_debt_jalali": display_oldest,
    }


def group_debt_by_month(
    debt_by_date: list[dict[str, Any]] | None,
    ledger_months: dict[str, Any] | None = None,
    fiscal_year: str = "1405",
) -> list[dict[str, Any]]:
    """Group customer receivable into chronological Jalali YYYY/MM buckets (preferring ledger months)."""
    if isinstance(ledger_months, dict) and ledger_months:
        parsed: list[tuple[int, float]] = []
        for raw_m, raw_amt in ledger_months.items():
            try:
                m_int = int(str(raw_m).strip())
            except (TypeError, ValueError):
                continue
            if not (1 <= m_int <= 12):
                continue
            amt = float(raw_amt or 0)
            if amt > 0:
                parsed.append((m_int, amt))
        if parsed:
            parsed.sort(key=lambda pair: pair[0])
            return [
                {
                    "month_key": f"{fiscal_year}/{m_int:02d}",
                    "invoice_rial": 0.0,
                    "returned_cheque_rial": 0.0,
                    "total_rial": round(amt, 2),
                    "source": "ledger",
                    "items": [],
                }
                for m_int, amt in parsed
            ]

    buckets: dict[str, dict[str, Any]] = {}
    for slice_item in debt_by_date or []:
        amt = float(slice_item.get("amount_rial") or 0)
        if amt == 0:
            continue
        kind = str(slice_item.get("kind") or "invoice")
        d_str = _to_en_digits(slice_item.get("date_jalali")).strip()
        m = re.match(r"^(1[34]\d{2})[/.-](\d{1,2})", d_str)
        if m:
            month_key = f"{m.group(1)}/{int(m.group(2)):02d}"
        else:
            month_key = "نامشخص"
        entry = buckets.setdefault(
            month_key,
            {
                "month_key": month_key,
                "invoice_rial": 0.0,
                "returned_cheque_rial": 0.0,
                "total_rial": 0.0,
                "items": [],
            },
        )
        if kind == "returned_cheque":
            entry["returned_cheque_rial"] = round(entry["returned_cheque_rial"] + amt, 2)
        else:
            entry["invoice_rial"] = round(entry["invoice_rial"] + amt, 2)
        entry["total_rial"] = round(entry["total_rial"] + amt, 2)
        entry["items"].append(
            {
                "kind": kind,
                "date_jalali": d_str or "—",
                "amount_rial": round(amt, 2),
            }
        )

    def _month_sort_key(item: dict[str, Any]) -> tuple[int, str]:
        mk = item["month_key"]
        return (1 if mk == "نامشخص" else 0, mk)

    result = sorted(buckets.values(), key=_month_sort_key)
    for entry in result:
        entry["items"].sort(key=lambda x: (x["date_jalali"], x["kind"]))
    return result


def aggregate_monthly_breakdown(
    rows: list[dict[str, Any]],
    year_filter: str | None = "1405",
) -> list[dict[str, Any]]:
    """Aggregate receivables across all customer rows into chronological Jalali YYYY/MM buckets."""
    buckets: dict[str, dict[str, Any]] = {}
    customers_by_month: dict[str, set[str]] = {}
    customers_detail_by_month: dict[str, dict[str, dict[str, Any]]] = {}
    grand_total = 0.0
    year_prefix = f"{year_filter}/" if year_filter else None

    for row in rows:
        ref = str(row.get("external_ref") or row.get("customer_code") or row.get("customer_name") or id(row))
        monthly = row.get("monthly_breakdown")
        if monthly is None:
            monthly = group_debt_by_month(row.get("debt_by_date"), ledger_months=row.get("ledger_months"))

        if not monthly:
            debt_rial = float(row.get("debt_rial") or 0)
            if debt_rial == 0:
                continue
            ret_rial = float(row.get("returned_cheque_rial") or 0)
            inv_rial = round(debt_rial - ret_rial, 2)
            d_str = _to_en_digits(
                row.get("oldest_unpaid_invoice_date_jalali") or row.get("last_invoice_date_jalali")
            ).strip()
            m = re.match(r"^(1[34]\d{2})[/.-](\d{1,2})", d_str)
            mk = f"{m.group(1)}/{int(m.group(2)):02d}" if m else "نامشخص"
            monthly = [
                {
                    "month_key": mk,
                    "invoice_rial": inv_rial,
                    "returned_cheque_rial": round(ret_rial, 2),
                    "total_rial": round(debt_rial, 2),
                }
            ]

        for m_row in monthly:
            mk = str(m_row.get("month_key") or "نامشخص")
            if year_prefix and not mk.startswith(year_prefix):
                continue
            tot = float(m_row.get("total_rial") or 0)
            if tot == 0:
                continue
            inv = float(m_row.get("invoice_rial") or 0)
            ret = float(m_row.get("returned_cheque_rial") or 0)
            entry = buckets.setdefault(
                mk,
                {
                    "month_key": mk,
                    "customer_count": 0,
                    "invoice_rial": 0.0,
                    "returned_cheque_rial": 0.0,
                    "total_rial": 0.0,
                    "source": "slices",
                },
            )
            if m_row.get("source") == "ledger":
                entry["source"] = "ledger"
            entry["invoice_rial"] = round(entry["invoice_rial"] + inv, 2)
            entry["returned_cheque_rial"] = round(entry["returned_cheque_rial"] + ret, 2)
            entry["total_rial"] = round(entry["total_rial"] + tot, 2)
            customers_by_month.setdefault(mk, set()).add(ref)
            month_customers = customers_detail_by_month.setdefault(mk, {})
            cust_entry = month_customers.get(ref)
            if cust_entry is None:
                cust_entry = {
                    "source_system": str(row.get("source_system") or ""),
                    "external_ref": ref,
                    "customer_code": str(row.get("customer_code") or ""),
                    "customer_name": str(row.get("customer_name") or "—"),
                    "branch_id": row.get("branch_id"),
                    "branch_name": str(row.get("branch_name") or ""),
                    "visitor_name": str(row.get("visitor_name") or ""),
                    "mobile": str(row.get("mobile") or ""),
                    "case_id": row.get("case_id"),
                    "workflow_status": str(row.get("workflow_status") or "untracked"),
                    "debt_rial": round(float(row.get("debt_rial") or 0), 2),
                    "returned_cheque_rial": round(float(row.get("returned_cheque_rial") or 0), 2),
                    "month_amount_rial": 0.0,
                }
                month_customers[ref] = cust_entry
            cust_entry["month_amount_rial"] = round(cust_entry["month_amount_rial"] + tot, 2)
            grand_total += tot

    def _month_sort_key(item: dict[str, Any]) -> tuple[int, str]:
        mk = item["month_key"]
        return (1 if mk == "نامشخص" else 0, mk)

    result = sorted(buckets.values(), key=_month_sort_key)
    for entry in result:
        mk = entry["month_key"]
        entry["customer_count"] = len(customers_by_month.get(mk, set()))
        entry["share_pct"] = round((entry["total_rial"] / grand_total) * 100, 1) if grand_total > 0 else 0.0
        entry["customers"] = sorted(
            customers_detail_by_month.get(mk, {}).values(),
            key=lambda c: (-c["month_amount_rial"], c["customer_name"]),
        )
    return result

VALID_WORKFLOW_STATUSES = {"open", "in_progress", "pending_finance_review", "closed"}
VALID_PRIORITIES = {"critical", "high", "normal", "low"}
VALID_CHANNELS = {"call", "whatsapp", "in_person", "sms", "internal"}
VALID_PROMISE_TYPES = {"cash_transfer", "cheque", "sayadi_registration", "return_settlement", "other"}
VALID_PROMISE_STATUSES = {"pending", "fulfilled", "partial", "overdue", "cancelled", "renewed"}
VALID_TASK_STATUSES = {"open", "done", "cancelled"}
ADMIN_ONLY_AUDIT_EVENTS = (
    "followup_edited",
    "followup_deleted",
    "followup_restored",
    "case_deleted",
    "case_restored",
)
_ADMIN_AUDIT_SQL = ", ".join(f"'{e}'" for e in ADMIN_ONLY_AUDIT_EVENTS)

WORKFLOW_STATUS_LABELS = {
    "open": "باز",
    "in_progress": "در حال پیگیری",
    "pending_finance_review": "منتظر بررسی مالی",
    "closed": "بسته",
}


class ConflictError(ValueError):
    """Raised on optimistic lock mismatch or state conflict."""


class NotFoundError(LookupError):
    """Raised when a requested entity does not exist."""


def _user_identity(user: dict[str, Any] | None) -> tuple[str, str]:
    if not user:
        return "unknown", "کاربر ناشناس"
    username = str(user.get("username") or "unknown").strip() or "unknown"
    full_name = str(user.get("full_name") or username).strip() or username
    return username, full_name


def _row_to_outcome(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "code": row["code"],
        "label": row["label"],
        "category": row["category"],
        "fields": json.loads(row["fields_json"] or "[]"),
        "default_workflow_status": row["default_workflow_status"],
        "is_system": bool(row["is_system"]),
        "is_active": bool(row["is_active"]),
        "sort_order": int(row["sort_order"]),
        "created_by": row["created_by"],
        "created_at": row["created_at"],
    }


def _slug_code(label: str) -> str:
    ascii_part = re.sub(r"[^a-zA-Z0-9_]+", "_", label.strip().lower()).strip("_")
    if ascii_part:
        return f"custom_{ascii_part[:36]}"
    return f"custom_{int(abs(hash(label)) % 10_000_000)}"


class CollectionsService:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)

    def _conn(self) -> sqlite3.Connection:
        return connect(self.db_path)

    # ------------------------------------------------------------ outcomes
    def list_outcomes(self, include_inactive: bool = False) -> list[dict[str, Any]]:
        conn = self._conn()
        try:
            sql = "SELECT * FROM outcome_definitions"
            if not include_inactive:
                sql += " WHERE is_active = 1"
            sql += " ORDER BY sort_order ASC, created_at ASC"
            rows = conn.execute(sql).fetchall()
            return [_row_to_outcome(r) for r in rows]
        finally:
            conn.close()

    def create_custom_outcome(self, payload: dict[str, Any], user: dict[str, Any] | None) -> dict[str, Any]:
        label = str(payload.get("label") or "").strip()
        if len(label) < 2:
            raise ValueError("عنوان وضعیت جدید باید حداقل ۲ کاراکتر باشد.")
        category = str(payload.get("category") or "custom").strip() or "custom"
        default_status = payload.get("default_workflow_status") or "in_progress"
        if default_status not in VALID_WORKFLOW_STATUSES:
            raise ValueError("وضعیت پیش‌فرض پرونده نامعتبر است.")
        fields = payload.get("fields") or []
        if not isinstance(fields, list):
            raise ValueError("فهرست فیلدها باید آرایه باشد.")

        code = str(payload.get("code") or "").strip()
        if code:
            if not re.match(r"^[a-zA-Z][a-zA-Z0-9_]{1,48}$", code):
                raise ValueError("کد وضعیت باید انگلیسی و شامل حروف، اعداد یا _ باشد.")
        else:
            code = _slug_code(label)

        username, _ = _user_identity(user)
        now = utc_now_iso()
        conn = self._conn()
        try:
            with conn:
                if code == "other" or conn.execute(
                    "SELECT 1 FROM outcome_definitions WHERE code = ?", (code,)
                ).fetchone():
                    if not payload.get("code"):
                        base = code
                        suffix = 2
                        while conn.execute(
                            "SELECT 1 FROM outcome_definitions WHERE code = ?", (f"{base}_{suffix}",)
                        ).fetchone():
                            suffix += 1
                        code = f"{base}_{suffix}"
                    else:
                        raise ConflictError("کد انتخاب‌شده از قبل وجود دارد.")
                max_order = conn.execute(
                    "SELECT COALESCE(MAX(sort_order), 8) FROM outcome_definitions WHERE code != 'other'"
                ).fetchone()[0]
                sort_order = min(int(max_order) + 1, 900)
                conn.execute(
                    """
                    INSERT INTO outcome_definitions(
                        code, label, category, fields_json, default_workflow_status,
                        is_system, is_active, sort_order, created_by, created_at
                    ) VALUES (?, ?, ?, ?, ?, 0, 1, ?, ?, ?)
                    """,
                    (
                        code,
                        label,
                        category,
                        json.dumps(fields, ensure_ascii=False),
                        default_status,
                        sort_order,
                        username,
                        now,
                    ),
                )
            row = conn.execute("SELECT * FROM outcome_definitions WHERE code = ?", (code,)).fetchone()
            return _row_to_outcome(row)
        finally:
            conn.close()

    def update_custom_outcome(
        self, code: str, payload: dict[str, Any], user: dict[str, Any] | None
    ) -> dict[str, Any]:
        del user
        conn = self._conn()
        try:
            row = conn.execute("SELECT * FROM outcome_definitions WHERE code = ?", (code,)).fetchone()
            if not row:
                raise NotFoundError("وضعیت مورد نظر پیدا نشد.")
            if row["is_system"]:
                raise ConflictError("وضعیت‌های سیستمی قابل ویرایش یا غیرفعال‌سازی نیستند.")

            updates: list[str] = []
            params: list[Any] = []
            if "label" in payload and payload["label"] is not None:
                label = str(payload["label"]).strip()
                if len(label) < 2:
                    raise ValueError("عنوان وضعیت جدید باید حداقل ۲ کاراکتر باشد.")
                updates.append("label = ?")
                params.append(label)
            if "category" in payload and payload["category"] is not None:
                updates.append("category = ?")
                params.append(str(payload["category"]).strip() or "custom")
            if "default_workflow_status" in payload and payload["default_workflow_status"] is not None:
                st = payload["default_workflow_status"]
                if st not in VALID_WORKFLOW_STATUSES:
                    raise ValueError("وضعیت پیش‌فرض پرونده نامعتبر است.")
                updates.append("default_workflow_status = ?")
                params.append(st)
            if "fields" in payload and payload["fields"] is not None:
                updates.append("fields_json = ?")
                params.append(json.dumps(payload["fields"], ensure_ascii=False))
            if "is_active" in payload and payload["is_active"] is not None:
                updates.append("is_active = ?")
                params.append(1 if payload["is_active"] else 0)

            if updates:
                params.append(code)
                with conn:
                    conn.execute(
                        f"UPDATE outcome_definitions SET {', '.join(updates)} WHERE code = ?",
                        params,
                    )
            updated = conn.execute("SELECT * FROM outcome_definitions WHERE code = ?", (code,)).fetchone()
            return _row_to_outcome(updated)
        finally:
            conn.close()

    # ------------------------------------------------------------ validation
    @staticmethod
    def validate_action_outcomes(
        outcomes: list[dict[str, Any]],
        active_defs: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        if not outcomes:
            raise ValueError("حداقل یک نتیجه پیگیری باید انتخاب شود.")

        normalized: list[dict[str, Any]] = []
        returned_invoices: set[str] = set()
        returning_invoices: set[str] = set()

        for item in outcomes:
            code = str(item.get("outcome_code") or "").strip()
            if code not in active_defs:
                raise ValueError(f"نتیجه پیگیری «{code}» معتبر یا فعال نیست.")
            defn = active_defs[code]
            details = item.get("details") or {}
            if not isinstance(details, dict):
                raise ValueError("جزئیات نتیجه باید ساختار دیکشنری داشته باشد.")

            custom_title = str(item.get("custom_title") or details.get("custom_title") or "").strip() or None
            custom_desc = (
                str(item.get("custom_description") or details.get("custom_description") or "").strip() or None
            )

            if code == "other":
                if not custom_title or not custom_desc:
                    raise ValueError("برای گزینه «سایر» وارد کردن عنوان کوتاه و شرح کامل الزامی است.")

            inv_norm = str(details.get("invoice_no") or "").strip().lower()
            if code == "goods_returned":
                returned_invoices.add(inv_norm)
            elif code == "goods_returning":
                returning_invoices.add(inv_norm)

            normalized.append(
                {
                    "outcome_code": code,
                    "outcome_label_snapshot": defn["label"],
                    "custom_title": custom_title,
                    "custom_description": custom_desc,
                    "details": details,
                    "default_workflow_status": defn.get("default_workflow_status"),
                }
            )

        overlap = returned_invoices & returning_invoices
        if overlap:
            raise ValueError(
                "برای یک فاکتور نمی‌توان همزمان هر دو حالت «کالا مرجوع شد» و «کالا در حال مرجوعی میباشد» را ثبت کرد."
            )

        return normalized

    # ------------------------------------------------------------ cases
    def get_or_create_case(self, payload: dict[str, Any], user: dict[str, Any] | None) -> dict[str, Any]:
        source_system = str(payload.get("source_system") or "").strip()
        if source_system not in {"karamad", "rahkaran"}:
            raise ValueError("سیستم مبدأ باید karamad یا rahkaran باشد.")
        external_ref = str(payload.get("external_ref") or "").strip()
        if not external_ref:
            raise ValueError("شناسه تفصیلی مشتری (external_ref) الزامی است.")
        customer_name = str(payload.get("customer_name") or "").strip() or "مشتری بدون نام"
        customer_code = str(payload.get("customer_code") or "").strip() or None
        branch_id = payload.get("branch_id")
        branch_name = str(payload.get("branch_name") or "").strip() or None
        visitor_name = str(payload.get("visitor_name") or "").strip() or None
        debt_rial = float(payload.get("debt_rial") or 0)
        returned_rial = float(payload.get("returned_rial") or 0)
        debt_at = payload.get("debt_at")

        username, full_name = _user_identity(user)
        now = utc_now_iso()
        conn = self._conn()
        try:
            with conn:
                existing = conn.execute(
                    "SELECT * FROM collection_cases WHERE source_system = ? AND external_ref = ?",
                    (source_system, external_ref),
                ).fetchone()
                if existing:
                    was_deleted = bool(existing["is_deleted"])
                    if was_deleted:
                        conn.execute(
                            """
                            UPDATE collection_cases
                            SET customer_code = COALESCE(?, customer_code),
                                customer_name = ?,
                                branch_id = COALESCE(?, branch_id),
                                branch_name = COALESCE(?, branch_name),
                                visitor_name = COALESCE(?, visitor_name),
                                last_debt_rial = CASE WHEN ? IS NOT NULL THEN ? ELSE last_debt_rial END,
                                last_returned_rial = CASE WHEN ? IS NOT NULL THEN ? ELSE last_returned_rial END,
                                last_debt_at = COALESCE(?, last_debt_at),
                                workflow_status = 'open',
                                assignee_username = NULL,
                                assignee_name = NULL,
                                next_action_at = NULL,
                                next_action_note = NULL,
                                is_deleted = 0,
                                deleted_at = NULL,
                                deleted_by_username = NULL,
                                deleted_by_name = NULL,
                                delete_reason = NULL,
                                version = version + 1,
                                updated_at = ?
                            WHERE id = ?
                            """,
                            (
                                customer_code,
                                customer_name,
                                branch_id,
                                branch_name,
                                visitor_name,
                                payload.get("debt_rial"),
                                debt_rial,
                                payload.get("returned_rial"),
                                returned_rial,
                                debt_at,
                                now,
                                existing["id"],
                            ),
                        )
                    else:
                        conn.execute(
                            """
                            UPDATE collection_cases
                            SET customer_code = COALESCE(?, customer_code),
                                customer_name = ?,
                                branch_id = COALESCE(?, branch_id),
                                branch_name = COALESCE(?, branch_name),
                                visitor_name = COALESCE(?, visitor_name),
                                last_debt_rial = CASE WHEN ? IS NOT NULL THEN ? ELSE last_debt_rial END,
                                last_returned_rial = CASE WHEN ? IS NOT NULL THEN ? ELSE last_returned_rial END,
                                last_debt_at = COALESCE(?, last_debt_at)
                            WHERE id = ?
                            """,
                            (
                                customer_code,
                                customer_name,
                                branch_id,
                                branch_name,
                                visitor_name,
                                payload.get("debt_rial"),
                                debt_rial,
                                payload.get("returned_rial"),
                                returned_rial,
                                debt_at,
                                existing["id"],
                            ),
                        )
                    case_id = int(existing["id"])
                    if was_deleted:
                        conn.execute(
                            """
                            INSERT INTO case_audit_log(
                                case_id, event_type, actor_username, actor_name,
                                old_value_json, new_value_json, reason, created_at
                            ) VALUES (?, 'case_created', ?, ?, NULL, ?, 'باز شدن پرونده وصول', ?)
                            """,
                            (
                                case_id,
                                username,
                                full_name,
                                json.dumps(
                                    {
                                        "source_system": source_system,
                                        "external_ref": external_ref,
                                        "customer_name": customer_name,
                                    },
                                    ensure_ascii=False,
                                ),
                                now,
                            ),
                        )
                else:
                    cur = conn.execute(
                        """
                        INSERT INTO collection_cases(
                            source_system, external_ref, customer_code, customer_name,
                            branch_id, branch_name, visitor_name,
                            workflow_status, priority,
                            last_debt_rial, last_returned_rial, last_debt_at,
                            version, created_by, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', 'normal', ?, ?, ?, 1, ?, ?, ?)
                        """,
                        (
                            source_system,
                            external_ref,
                            customer_code,
                            customer_name,
                            branch_id,
                            branch_name,
                            visitor_name,
                            debt_rial,
                            returned_rial,
                            debt_at or now,
                            username,
                            now,
                            now,
                        ),
                    )
                    case_id = int(cur.lastrowid)
                    conn.execute(
                        """
                        INSERT INTO case_audit_log(
                            case_id, event_type, actor_username, actor_name,
                            old_value_json, new_value_json, reason, created_at
                        ) VALUES (?, 'case_created', ?, ?, NULL, ?, 'باز شدن پرونده وصول', ?)
                        """,
                        (
                            case_id,
                            username,
                            full_name,
                            json.dumps(
                                {
                                    "source_system": source_system,
                                    "external_ref": external_ref,
                                    "customer_name": customer_name,
                                },
                                ensure_ascii=False,
                            ),
                            now,
                        ),
                    )
            return self.get_case_detail(case_id, include_admin_audit=((user or {}).get("role") == "admin"))
        finally:
            conn.close()

    def get_case_detail(self, case_id: int, *, include_admin_audit: bool = False) -> dict[str, Any]:
        conn = self._conn()
        try:
            case_row = conn.execute(
                "SELECT * FROM collection_cases WHERE id = ? AND is_deleted = 0",
                (case_id,),
            ).fetchone()
            if not case_row:
                raise NotFoundError("پرونده پیدا نشد.")

            actions_rows = conn.execute(
                "SELECT * FROM followup_actions WHERE case_id = ? AND is_deleted = 0 ORDER BY occurred_at DESC, id DESC",
                (case_id,),
            ).fetchall()
            outcomes_rows = conn.execute(
                """
                SELECT ao.*
                FROM action_outcomes ao
                JOIN followup_actions fa ON fa.id = ao.action_id
                WHERE ao.case_id = ? AND fa.is_deleted = 0
                ORDER BY ao.id ASC
                """,
                (case_id,),
            ).fetchall()
            outcomes_by_action: dict[int, list[dict[str, Any]]] = {}
            for o in outcomes_rows:
                outcomes_by_action.setdefault(int(o["action_id"]), []).append(
                    {
                        "id": o["id"],
                        "outcome_code": o["outcome_code"],
                        "outcome_label": o["outcome_label_snapshot"],
                        "custom_title": o["custom_title"],
                        "custom_description": o["custom_description"],
                        "details": json.loads(o["details_json"] or "{}"),
                    }
                )

            actions = []
            for a in actions_rows:
                item: dict[str, Any] = {
                    "id": a["id"],
                    "case_id": a["case_id"],
                    "channel": a["channel"],
                    "occurred_at": a["occurred_at"],
                    "created_at": a["created_at"],
                    "created_by_username": a["created_by_username"],
                    "created_by_name": a["created_by_name"],
                    "note": a["note"],
                    "observed_debt_rial": a["observed_debt_rial"],
                    "observed_returned_rial": a["observed_returned_rial"],
                    "observed_data_at": a["observed_data_at"],
                    "workflow_status_after": a["workflow_status_after"],
                    "outcomes": outcomes_by_action.get(int(a["id"]), []),
                }
                if include_admin_audit:
                    item["edited_at"] = a["edited_at"]
                    item["edited_by_username"] = a["edited_by_username"]
                    item["edited_by_name"] = a["edited_by_name"]
                actions.append(item)

            promises_rows = conn.execute(
                "SELECT * FROM payment_promises WHERE case_id = ? AND is_deleted = 0 ORDER BY due_date DESC, id DESC",
                (case_id,),
            ).fetchall()
            promises = [dict(r) for r in promises_rows]

            tasks_rows = conn.execute(
                "SELECT * FROM worklist_tasks WHERE case_id = ? AND is_deleted = 0 ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, due_date ASC, id DESC",
                (case_id,),
            ).fetchall()
            tasks = [dict(r) for r in tasks_rows]

            audit_filter = "" if include_admin_audit else f" AND event_type NOT IN ({_ADMIN_AUDIT_SQL})"
            audit_rows = conn.execute(
                f"SELECT * FROM case_audit_log WHERE case_id = ?{audit_filter} ORDER BY id DESC LIMIT 100",
                (case_id,),
            ).fetchall()
            audit_log = [
                {
                    "id": r["id"],
                    "event_type": r["event_type"],
                    "actor_username": r["actor_username"],
                    "actor_name": r["actor_name"],
                    "old_value": json.loads(r["old_value_json"]) if r["old_value_json"] else None,
                    "new_value": json.loads(r["new_value_json"]) if r["new_value_json"] else None,
                    "reason": r["reason"],
                    "created_at": r["created_at"],
                }
                for r in audit_rows
            ]

            case_dict = dict(case_row)
            case_dict["workflow_status_label"] = WORKFLOW_STATUS_LABELS.get(
                case_dict["workflow_status"], case_dict["workflow_status"]
            )
            return {
                "case": case_dict,
                "actions": actions,
                "promises": promises,
                "tasks": tasks,
                "audit_log": audit_log,
            }
        finally:
            conn.close()

    def update_case(self, case_id: int, payload: dict[str, Any], user: dict[str, Any] | None) -> dict[str, Any]:
        username, full_name = _user_identity(user)
        now = utc_now_iso()
        conn = self._conn()
        try:
            with conn:
                row = conn.execute("SELECT * FROM collection_cases WHERE id = ? AND is_deleted = 0", (case_id,)).fetchone()
                if not row:
                    raise NotFoundError("پرونده پیدا نشد.")

                expected_version = payload.get("version")
                if expected_version is not None and int(expected_version) != int(row["version"]):
                    raise ConflictError(
                        "پرونده همزمان توسط کاربر دیگری تغییر کرده است. لطفاً صفحه را تازه کنید و دوباره تلاش کنید."
                    )

                old_snapshot: dict[str, Any] = {}
                new_snapshot: dict[str, Any] = {}
                updates: list[str] = []
                params: list[Any] = []

                for field in (
                    "workflow_status",
                    "priority",
                    "assignee_username",
                    "assignee_name",
                    "next_action_at",
                    "next_action_note",
                ):
                    if field in payload and payload[field] is not None:
                        val = payload[field]
                        if field == "workflow_status" and val not in VALID_WORKFLOW_STATUSES:
                            raise ValueError("وضعیت پرونده نامعتبر است.")
                        if field == "priority" and val not in VALID_PRIORITIES:
                            raise ValueError("اولویت پرونده نامعتبر است.")
                        if row[field] != val:
                            old_snapshot[field] = row[field]
                            new_snapshot[field] = val
                            updates.append(f"{field} = ?")
                            params.append(val)

                if updates:
                    updates.append("version = version + 1")
                    updates.append("updated_at = ?")
                    params.append(now)
                    params.append(case_id)
                    conn.execute(f"UPDATE collection_cases SET {', '.join(updates)} WHERE id = ?", params)
                    conn.execute(
                        """
                        INSERT INTO case_audit_log(
                            case_id, event_type, actor_username, actor_name,
                            old_value_json, new_value_json, reason, created_at
                        ) VALUES (?, 'case_updated', ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            case_id,
                            username,
                            full_name,
                            json.dumps(old_snapshot, ensure_ascii=False),
                            json.dumps(new_snapshot, ensure_ascii=False),
                            str(payload.get("reason") or "به‌روزرسانی مشخصات پرونده"),
                            now,
                        ),
                    )
            return self.get_case_detail(case_id, include_admin_audit=((user or {}).get("role") == "admin"))
        finally:
            conn.close()

    def finance_review_case(
        self, case_id: int, decision: str, note: str | None, user: dict[str, Any] | None
    ) -> dict[str, Any]:
        if decision not in {"approve", "reject"}:
            raise ValueError("تصمیم بررسی مالی باید approve یا reject باشد.")
        username, full_name = _user_identity(user)
        now = utc_now_iso()
        target_status = "closed" if decision == "approve" else "in_progress"
        event_type = "finance_review_approved" if decision == "approve" else "finance_review_rejected"
        reason_text = (
            f"تأیید مدیر مالی و بستن پرونده{f': {note.strip()}' if note and note.strip() else ''}"
            if decision == "approve"
            else f"برگشت پرونده توسط مدیر مالی به کارشناس وصول{f': {note.strip()}' if note and note.strip() else ''}"
        )

        conn = self._conn()
        try:
            with conn:
                row = conn.execute("SELECT * FROM collection_cases WHERE id = ? AND is_deleted = 0", (case_id,)).fetchone()
                if not row:
                    raise NotFoundError("پرونده پیدا نشد.")
                old_status = row["workflow_status"]
                conn.execute(
                    """
                    UPDATE collection_cases
                    SET workflow_status = ?, version = version + 1, updated_at = ?
                    WHERE id = ?
                    """,
                    (target_status, now, case_id),
                )
                conn.execute(
                    """
                    INSERT INTO case_audit_log(
                        case_id, event_type, actor_username, actor_name,
                        old_value_json, new_value_json, reason, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        case_id,
                        event_type,
                        username,
                        full_name,
                        json.dumps({"workflow_status": old_status}, ensure_ascii=False),
                        json.dumps({"workflow_status": target_status, "decision": decision}, ensure_ascii=False),
                        reason_text,
                        now,
                    ),
                )
            return self.get_case_detail(case_id, include_admin_audit=((user or {}).get("role") == "admin"))
        finally:
            conn.close()

    def list_cases(
        self,
        *,
        search: str | None = None,
        workflow_status: str | None = None,
        outcome_code: str | None = None,
        assignee: str | None = None,
        source_system: str | None = None,
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        conn = self._conn()
        try:
            where = ["c.is_deleted = 0"]
            params: list[Any] = []
            if search:
                q = f"%{search.strip()}%"
                where.append("(c.customer_name LIKE ? OR c.customer_code LIKE ? OR c.external_ref LIKE ?)")
                params.extend([q, q, q])
            if workflow_status:
                where.append("c.workflow_status = ?")
                params.append(workflow_status)
            if assignee:
                where.append("c.assignee_username = ?")
                params.append(assignee)
            if source_system:
                where.append("c.source_system = ?")
                params.append(source_system)
            if outcome_code:
                where.append(
                    "EXISTS (SELECT 1 FROM action_outcomes ao JOIN followup_actions fa ON fa.id = ao.action_id WHERE ao.case_id = c.id AND fa.is_deleted = 0 AND ao.outcome_code = ?)"
                )
                params.append(outcome_code)

            where_sql = " AND ".join(where)
            total = conn.execute(f"SELECT COUNT(*) FROM collection_cases c WHERE {where_sql}", params).fetchone()[0]
            offset = (max(1, page) - 1) * page_size
            rows = conn.execute(
                f"""
                SELECT c.*,
                    (SELECT COUNT(*) FROM followup_actions fa WHERE fa.case_id = c.id AND fa.is_deleted = 0) AS action_count,
                    (SELECT fa.occurred_at FROM followup_actions fa WHERE fa.case_id = c.id AND fa.is_deleted = 0 ORDER BY fa.id DESC LIMIT 1) AS last_action_at
                FROM collection_cases c
                WHERE {where_sql}
                ORDER BY c.updated_at DESC, c.id DESC
                LIMIT ? OFFSET ?
                """,
                [*params, page_size, offset],
            ).fetchall()

            case_ids = [int(r["id"]) for r in rows]
            latest_outcomes = self._latest_outcomes_for_cases(conn, case_ids)
            items = []
            for r in rows:
                d = dict(r)
                d["workflow_status_label"] = WORKFLOW_STATUS_LABELS.get(d["workflow_status"], d["workflow_status"])
                d["latest_outcomes"] = latest_outcomes.get(int(r["id"]), [])
                items.append(d)

            return {"total": total, "page": page, "page_size": page_size, "items": items}
        finally:
            conn.close()

    # ------------------------------------------------------------ actions, promises, tasks
    def create_followup_action(
        self, case_id: int, payload: dict[str, Any], user: dict[str, Any] | None
    ) -> dict[str, Any]:
        channel = str(payload.get("channel") or "call").strip()
        if channel not in VALID_CHANNELS:
            raise ValueError("کانال ارتباطی نامعتبر است.")

        idempotency_key = str(payload.get("idempotency_key") or "").strip() or None
        occurred_at = str(payload.get("occurred_at") or "").strip() or utc_now_iso()
        note = str(payload.get("note") or "").strip() or None
        workflow_status_after = payload.get("workflow_status_after")
        if workflow_status_after and workflow_status_after not in VALID_WORKFLOW_STATUSES:
            raise ValueError("وضعیت جدید پرونده نامعتبر است.")

        promise_payload = payload.get("promise")
        if promise_payload is not None:
            p_type = str(promise_payload.get("promise_type") or "cash_transfer")
            if p_type not in VALID_PROMISE_TYPES:
                raise ValueError("نوع تعهد پرداخت نامعتبر است.")
            if float(promise_payload.get("amount_rial") or 0) < 0:
                raise ValueError("مبلغ تعهد نمی‌تواند منفی باشد.")
            if not str(promise_payload.get("due_date") or "").strip():
                raise ValueError("تاریخ سررسید تعهد الزامی است.")

        task_payload = payload.get("next_task")
        if task_payload is not None:
            if not str(task_payload.get("title") or "").strip():
                raise ValueError("عنوان کار بعدی الزامی است.")
            if not str(task_payload.get("due_date") or "").strip():
                raise ValueError("موعد کار بعدی الزامی است.")

        username, full_name = _user_identity(user)
        now = utc_now_iso()

        conn = self._conn()
        try:
            with conn:
                case_row = conn.execute(
                    "SELECT * FROM collection_cases WHERE id = ? AND is_deleted = 0",
                    (case_id,),
                ).fetchone()
                if not case_row:
                    raise NotFoundError("پرونده پیدا نشد.")

                if idempotency_key:
                    dup = conn.execute(
                        "SELECT id FROM followup_actions WHERE idempotency_key = ? AND case_id = ? AND is_deleted = 0",
                        (idempotency_key, case_id),
                    ).fetchone()
                    if dup:
                        return {
                            "duplicate": True,
                            "action_id": int(dup["id"]),
                            "detail": self.get_case_detail(
                                case_id, include_admin_audit=((user or {}).get("role") == "admin")
                            ),
                        }

                active_rows = conn.execute(
                    "SELECT * FROM outcome_definitions WHERE is_active = 1"
                ).fetchall()
                active_defs = {r["code"]: _row_to_outcome(r) for r in active_rows}
                normalized_outcomes = self.validate_action_outcomes(payload.get("outcomes") or [], active_defs)

                target_status = workflow_status_after
                if not target_status:
                    defaults = [o["default_workflow_status"] for o in normalized_outcomes if o["default_workflow_status"]]
                    if "pending_finance_review" in defaults:
                        target_status = "pending_finance_review"
                    elif case_row["workflow_status"] == "open":
                        target_status = defaults[0] if defaults else "in_progress"
                    else:
                        target_status = case_row["workflow_status"]

                obs_debt = payload.get("observed_debt_rial")
                obs_ret = payload.get("observed_returned_rial")
                obs_at = payload.get("observed_data_at")

                cur = conn.execute(
                    """
                    INSERT INTO followup_actions(
                        case_id, idempotency_key, channel, occurred_at, created_at,
                        created_by_username, created_by_name, note,
                        observed_debt_rial, observed_returned_rial, observed_data_at,
                        workflow_status_after
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        case_id,
                        idempotency_key,
                        channel,
                        occurred_at,
                        now,
                        username,
                        full_name,
                        note,
                        obs_debt if obs_debt is not None else case_row["last_debt_rial"],
                        obs_ret if obs_ret is not None else case_row["last_returned_rial"],
                        obs_at or case_row["last_debt_at"],
                        target_status,
                    ),
                )
                action_id = int(cur.lastrowid)

                for o in normalized_outcomes:
                    conn.execute(
                        """
                        INSERT INTO action_outcomes(
                            action_id, case_id, outcome_code, outcome_label_snapshot,
                            custom_title, custom_description, details_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            action_id,
                            case_id,
                            o["outcome_code"],
                            o["outcome_label_snapshot"],
                            o["custom_title"],
                            o["custom_description"],
                            json.dumps(o["details"], ensure_ascii=False),
                        ),
                    )

                if promise_payload is not None:
                    conn.execute(
                        """
                        INSERT INTO payment_promises(
                            case_id, action_id, promise_type, amount_rial, due_date,
                            status, fulfilled_amount_rial, note,
                            created_by_username, created_by_name, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, 'pending', 0, ?, ?, ?, ?, ?)
                        """,
                        (
                            case_id,
                            action_id,
                            promise_payload.get("promise_type") or "cash_transfer",
                            float(promise_payload.get("amount_rial") or 0),
                            str(promise_payload["due_date"]).strip(),
                            str(promise_payload.get("note") or "").strip() or None,
                            username,
                            full_name,
                            now,
                            now,
                        ),
                    )

                next_action_at = case_row["next_action_at"]
                next_action_note = case_row["next_action_note"]
                if task_payload is not None:
                    t_title = str(task_payload["title"]).strip()
                    t_due = str(task_payload["due_date"]).strip()
                    t_assignee_u = str(task_payload.get("assignee_username") or case_row["assignee_username"] or username)
                    t_assignee_n = str(task_payload.get("assignee_name") or case_row["assignee_name"] or full_name)
                    conn.execute(
                        """
                        INSERT INTO worklist_tasks(
                            case_id, action_id, title, due_date,
                            assignee_username, assignee_name, status,
                            created_by_username, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?)
                        """,
                        (case_id, action_id, t_title, t_due, t_assignee_u, t_assignee_n, username, now),
                    )
                    next_action_at = t_due
                    next_action_note = t_title

                conn.execute(
                    """
                    UPDATE collection_cases
                    SET workflow_status = ?,
                        assignee_username = COALESCE(assignee_username, ?),
                        assignee_name = COALESCE(assignee_name, ?),
                        next_action_at = ?,
                        next_action_note = ?,
                        last_debt_rial = COALESCE(?, last_debt_rial),
                        last_returned_rial = COALESCE(?, last_returned_rial),
                        last_debt_at = COALESCE(?, last_debt_at),
                        version = version + 1,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        target_status,
                        username,
                        full_name,
                        next_action_at,
                        next_action_note,
                        obs_debt,
                        obs_ret,
                        obs_at,
                        now,
                        case_id,
                    ),
                )

                conn.execute(
                    """
                    INSERT INTO case_audit_log(
                        case_id, event_type, actor_username, actor_name,
                        old_value_json, new_value_json, reason, created_at
                    ) VALUES (?, 'followup_logged', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        case_id,
                        username,
                        full_name,
                        json.dumps({"workflow_status": case_row["workflow_status"]}, ensure_ascii=False),
                        json.dumps(
                            {
                                "action_id": action_id,
                                "workflow_status": target_status,
                                "outcomes": [o["outcome_code"] for o in normalized_outcomes],
                            },
                            ensure_ascii=False,
                        ),
                        "ثبت پیگیری وصول",
                        now,
                    ),
                )
            return {
                "duplicate": False,
                "action_id": action_id,
                "detail": self.get_case_detail(
                    case_id, include_admin_audit=((user or {}).get("role") == "admin")
                ),
            }
        finally:
            conn.close()

    def edit_followup_action(
        self, action_id: int, payload: dict[str, Any], user: dict[str, Any] | None
    ) -> dict[str, Any]:
        channel = str(payload.get("channel") or "").strip()
        if channel and channel not in VALID_CHANNELS:
            raise ValueError("کانال ارتباطی نامعتبر است.")

        workflow_status_after = payload.get("workflow_status_after")
        if workflow_status_after and workflow_status_after not in VALID_WORKFLOW_STATUSES:
            raise ValueError("وضعیت جدید پرونده نامعتبر است.")

        username, full_name = _user_identity(user)
        now = utc_now_iso()
        edit_reason = str(payload.get("reason") or "").strip() or "ویرایش پیگیری وصول"

        conn = self._conn()
        try:
            with conn:
                action_row = conn.execute(
                    "SELECT * FROM followup_actions WHERE id = ? AND is_deleted = 0",
                    (action_id,),
                ).fetchone()
                if not action_row:
                    raise NotFoundError("پیگیری مورد نظر پیدا نشد یا حذف شده است.")

                case_id = int(action_row["case_id"])
                case_row = conn.execute(
                    "SELECT * FROM collection_cases WHERE id = ? AND is_deleted = 0",
                    (case_id,),
                ).fetchone()
                if not case_row:
                    raise NotFoundError("پرونده پیدا نشد.")

                old_outcomes_rows = conn.execute(
                    "SELECT * FROM action_outcomes WHERE action_id = ? ORDER BY id ASC",
                    (action_id,),
                ).fetchall()
                old_snapshot = {
                    "action_id": action_id,
                    "channel": action_row["channel"],
                    "note": action_row["note"],
                    "workflow_status_after": action_row["workflow_status_after"],
                    "outcomes": [
                        {
                            "outcome_code": o["outcome_code"],
                            "outcome_label": o["outcome_label_snapshot"],
                            "custom_title": o["custom_title"],
                            "custom_description": o["custom_description"],
                            "details": json.loads(o["details_json"] or "{}"),
                        }
                        for o in old_outcomes_rows
                    ],
                }

                active_rows = conn.execute("SELECT * FROM outcome_definitions WHERE is_active = 1").fetchall()
                active_defs = {r["code"]: _row_to_outcome(r) for r in active_rows}
                normalized_outcomes = self.validate_action_outcomes(payload.get("outcomes") or [], active_defs)

                next_channel = channel or action_row["channel"]
                next_note = (
                    (str(payload.get("note") or "").strip() or None)
                    if "note" in payload
                    else action_row["note"]
                )
                next_status = workflow_status_after or action_row["workflow_status_after"] or case_row["workflow_status"]

                conn.execute(
                    """
                    UPDATE followup_actions
                    SET channel = ?, note = ?, workflow_status_after = ?,
                        edited_at = ?, edited_by_username = ?, edited_by_name = ?
                    WHERE id = ?
                    """,
                    (next_channel, next_note, next_status, now, username, full_name, action_id),
                )
                conn.execute("DELETE FROM action_outcomes WHERE action_id = ?", (action_id,))
                for o in normalized_outcomes:
                    conn.execute(
                        """
                        INSERT INTO action_outcomes(
                            action_id, case_id, outcome_code, outcome_label_snapshot,
                            custom_title, custom_description, details_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            action_id,
                            case_id,
                            o["outcome_code"],
                            o["outcome_label_snapshot"],
                            o["custom_title"],
                            o["custom_description"],
                            json.dumps(o["details"], ensure_ascii=False),
                        ),
                    )

                latest_act = conn.execute(
                    "SELECT id FROM followup_actions WHERE case_id = ? AND is_deleted = 0 ORDER BY occurred_at DESC, id DESC LIMIT 1",
                    (case_id,),
                ).fetchone()
                if latest_act and int(latest_act["id"]) == action_id and next_status:
                    conn.execute(
                        """
                        UPDATE collection_cases
                        SET workflow_status = ?, version = version + 1, updated_at = ?
                        WHERE id = ?
                        """,
                        (next_status, now, case_id),
                    )

                new_snapshot = {
                    "action_id": action_id,
                    "channel": next_channel,
                    "note": next_note,
                    "workflow_status_after": next_status,
                    "outcomes": [
                        {
                            "outcome_code": o["outcome_code"],
                            "outcome_label": o["outcome_label_snapshot"],
                            "custom_title": o["custom_title"],
                            "custom_description": o["custom_description"],
                            "details": o["details"],
                        }
                        for o in normalized_outcomes
                    ],
                }
                conn.execute(
                    """
                    INSERT INTO case_audit_log(
                        case_id, event_type, actor_username, actor_name,
                        old_value_json, new_value_json, reason, created_at
                    ) VALUES (?, 'followup_edited', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        case_id,
                        username,
                        full_name,
                        json.dumps(old_snapshot, ensure_ascii=False),
                        json.dumps(new_snapshot, ensure_ascii=False),
                        edit_reason,
                        now,
                    ),
                )
            return self.get_case_detail(case_id, include_admin_audit=((user or {}).get("role") == "admin"))
        finally:
            conn.close()

    def soft_delete_followup_action(
        self, action_id: int, reason: str | None, user: dict[str, Any] | None
    ) -> dict[str, Any]:
        username, full_name = _user_identity(user)
        now = utc_now_iso()
        del_reason = str(reason or "").strip() or "حذف پیگیری وصول"
        conn = self._conn()
        try:
            with conn:
                action_row = conn.execute(
                    "SELECT * FROM followup_actions WHERE id = ? AND is_deleted = 0",
                    (action_id,),
                ).fetchone()
                if not action_row:
                    raise NotFoundError("پیگیری مورد نظر پیدا نشد یا قبلاً حذف شده است.")
                case_id = int(action_row["case_id"])
                outcomes_rows = conn.execute(
                    "SELECT * FROM action_outcomes WHERE action_id = ? ORDER BY id ASC",
                    (action_id,),
                ).fetchall()
                snapshot = {
                    "action_id": action_id,
                    "channel": action_row["channel"],
                    "occurred_at": action_row["occurred_at"],
                    "note": action_row["note"],
                    "created_by_name": action_row["created_by_name"],
                    "workflow_status_after": action_row["workflow_status_after"],
                    "outcomes": [
                        {
                            "outcome_code": o["outcome_code"],
                            "outcome_label": o["outcome_label_snapshot"],
                            "custom_title": o["custom_title"],
                        }
                        for o in outcomes_rows
                    ],
                }
                conn.execute(
                    """
                    UPDATE followup_actions
                    SET is_deleted = 1, deleted_at = ?, deleted_by_username = ?,
                        deleted_by_name = ?, delete_reason = ?
                    WHERE id = ?
                    """,
                    (now, username, full_name, del_reason, action_id),
                )
                conn.execute("UPDATE payment_promises SET is_deleted = 1 WHERE action_id = ?", (action_id,))
                conn.execute("UPDATE worklist_tasks SET is_deleted = 1 WHERE action_id = ?", (action_id,))
                conn.execute(
                    """
                    INSERT INTO case_audit_log(
                        case_id, event_type, actor_username, actor_name,
                        old_value_json, new_value_json, reason, created_at
                    ) VALUES (?, 'followup_deleted', ?, ?, ?, NULL, ?, ?)
                    """,
                    (case_id, username, full_name, json.dumps(snapshot, ensure_ascii=False), del_reason, now),
                )
            return self.get_case_detail(case_id, include_admin_audit=((user or {}).get("role") == "admin"))
        finally:
            conn.close()

    def restore_followup_action(self, action_id: int, user: dict[str, Any] | None) -> dict[str, Any]:
        username, full_name = _user_identity(user)
        now = utc_now_iso()
        conn = self._conn()
        try:
            with conn:
                action_row = conn.execute("SELECT * FROM followup_actions WHERE id = ?", (action_id,)).fetchone()
                if not action_row:
                    raise NotFoundError("پیگیری مورد نظر پیدا نشد.")
                case_id = int(action_row["case_id"])
                conn.execute(
                    """
                    UPDATE followup_actions
                    SET is_deleted = 0, deleted_at = NULL, deleted_by_username = NULL,
                        deleted_by_name = NULL, delete_reason = NULL
                    WHERE id = ?
                    """,
                    (action_id,),
                )
                conn.execute("UPDATE payment_promises SET is_deleted = 0 WHERE action_id = ?", (action_id,))
                conn.execute("UPDATE worklist_tasks SET is_deleted = 0 WHERE action_id = ?", (action_id,))
                conn.execute(
                    """
                    UPDATE collection_cases
                    SET is_deleted = 0, deleted_at = NULL, deleted_by_username = NULL,
                        deleted_by_name = NULL, delete_reason = NULL, updated_at = ?
                    WHERE id = ? AND is_deleted = 1
                    """,
                    (now, case_id),
                )
                conn.execute(
                    """
                    INSERT INTO case_audit_log(
                        case_id, event_type, actor_username, actor_name,
                        old_value_json, new_value_json, reason, created_at
                    ) VALUES (?, 'followup_restored', ?, ?, NULL, ?, 'بازیابی پیگیری حذف‌شده توسط مدیر سیستم', ?)
                    """,
                    (case_id, username, full_name, json.dumps({"action_id": action_id}), now),
                )
            return self.get_case_detail(case_id, include_admin_audit=True)
        finally:
            conn.close()

    def soft_delete_case(
        self, case_id: int, reason: str | None, user: dict[str, Any] | None
    ) -> dict[str, Any]:
        username, full_name = _user_identity(user)
        now = utc_now_iso()
        del_reason = str(reason or "").strip() or "پاک کردن وضعیت پرونده"
        conn = self._conn()
        try:
            with conn:
                row = conn.execute(
                    "SELECT * FROM collection_cases WHERE id = ? AND is_deleted = 0",
                    (case_id,),
                ).fetchone()
                if not row:
                    raise NotFoundError("پرونده پیدا نشد.")
                snapshot = {
                    "case_id": case_id,
                    "customer_name": row["customer_name"],
                    "branch_name": row["branch_name"],
                    "workflow_status": row["workflow_status"],
                    "assignee_username": row["assignee_username"],
                    "assignee_name": row["assignee_name"],
                }
                conn.execute(
                    """
                    UPDATE collection_cases
                    SET is_deleted = 1, deleted_at = ?, deleted_by_username = ?,
                        deleted_by_name = ?, delete_reason = ?, version = version + 1, updated_at = ?
                    WHERE id = ?
                    """,
                    (now, username, full_name, del_reason, now, case_id),
                )
                conn.execute(
                    """
                    UPDATE followup_actions
                    SET is_deleted = 1, deleted_at = ?, deleted_by_username = ?,
                        deleted_by_name = ?, delete_reason = ?
                    WHERE case_id = ? AND is_deleted = 0
                    """,
                    (now, username, full_name, del_reason, case_id),
                )
                conn.execute(
                    "UPDATE payment_promises SET is_deleted = 1 WHERE case_id = ? AND is_deleted = 0",
                    (case_id,),
                )
                conn.execute(
                    "UPDATE worklist_tasks SET is_deleted = 1 WHERE case_id = ? AND is_deleted = 0",
                    (case_id,),
                )
                conn.execute(
                    """
                    INSERT INTO case_audit_log(
                        case_id, event_type, actor_username, actor_name,
                        old_value_json, new_value_json, reason, created_at
                    ) VALUES (?, 'case_deleted', ?, ?, ?, NULL, ?, ?)
                    """,
                    (case_id, username, full_name, json.dumps(snapshot, ensure_ascii=False), del_reason, now),
                )
            return {"status": "deleted", "case_id": case_id}
        finally:
            conn.close()

    def restore_case(self, case_id: int, user: dict[str, Any] | None) -> dict[str, Any]:
        username, full_name = _user_identity(user)
        now = utc_now_iso()
        conn = self._conn()
        try:
            with conn:
                row = conn.execute("SELECT * FROM collection_cases WHERE id = ?", (case_id,)).fetchone()
                if not row:
                    raise NotFoundError("پرونده پیدا نشد.")
                conn.execute(
                    """
                    UPDATE collection_cases
                    SET is_deleted = 0, deleted_at = NULL, deleted_by_username = NULL,
                        deleted_by_name = NULL, delete_reason = NULL, version = version + 1, updated_at = ?
                    WHERE id = ?
                    """,
                    (now, case_id),
                )
                conn.execute(
                    """
                    UPDATE followup_actions
                    SET is_deleted = 0, deleted_at = NULL, deleted_by_username = NULL,
                        deleted_by_name = NULL, delete_reason = NULL
                    WHERE case_id = ?
                    """,
                    (case_id,),
                )
                conn.execute("UPDATE payment_promises SET is_deleted = 0 WHERE case_id = ?", (case_id,))
                conn.execute("UPDATE worklist_tasks SET is_deleted = 0 WHERE case_id = ?", (case_id,))
                conn.execute(
                    """
                    INSERT INTO case_audit_log(
                        case_id, event_type, actor_username, actor_name,
                        old_value_json, new_value_json, reason, created_at
                    ) VALUES (?, 'case_restored', ?, ?, NULL, ?, 'بازیابی پرونده حذف‌شده توسط مدیر سیستم', ?)
                    """,
                    (case_id, username, full_name, json.dumps({"case_id": case_id}), now),
                )
            return self.get_case_detail(case_id, include_admin_audit=True)
        finally:
            conn.close()

    def get_admin_audit_history(self, limit: int = 200) -> dict[str, Any]:
        """Admin-only recoverable audit log of edits, soft-deletes, and restores."""
        conn = self._conn()
        try:
            event_rows = conn.execute(
                f"""
                SELECT al.*, c.customer_name, c.customer_code, c.branch_name,
                       c.source_system, c.external_ref, c.is_deleted AS case_is_deleted
                FROM case_audit_log al
                JOIN collection_cases c ON c.id = al.case_id
                WHERE al.event_type IN ({_ADMIN_AUDIT_SQL})
                ORDER BY al.id DESC
                LIMIT ?
                """,
                (max(1, min(500, int(limit))),),
            ).fetchall()
            events = [
                {
                    "id": int(r["id"]),
                    "case_id": int(r["case_id"]),
                    "customer_name": r["customer_name"],
                    "customer_code": r["customer_code"],
                    "branch_name": r["branch_name"],
                    "source_system": r["source_system"],
                    "external_ref": r["external_ref"],
                    "case_is_deleted": bool(r["case_is_deleted"]),
                    "event_type": r["event_type"],
                    "actor_username": r["actor_username"],
                    "actor_name": r["actor_name"],
                    "old_value": json.loads(r["old_value_json"]) if r["old_value_json"] else None,
                    "new_value": json.loads(r["new_value_json"]) if r["new_value_json"] else None,
                    "reason": r["reason"],
                    "created_at": r["created_at"],
                }
                for r in event_rows
            ]

            del_case_rows = conn.execute(
                """
                SELECT id, source_system, external_ref, customer_code, customer_name,
                       branch_name, workflow_status, last_debt_rial,
                       deleted_at, deleted_by_username, deleted_by_name, delete_reason
                FROM collection_cases
                WHERE is_deleted = 1
                ORDER BY deleted_at DESC, id DESC
                LIMIT 200
                """
            ).fetchall()
            deleted_cases = [dict(r) for r in del_case_rows]

            del_action_rows = conn.execute(
                """
                SELECT fa.id, fa.case_id, fa.channel, fa.occurred_at, fa.note,
                       fa.created_by_name, fa.deleted_at, fa.deleted_by_username,
                       fa.deleted_by_name, fa.delete_reason,
                       c.customer_name, c.customer_code, c.branch_name, c.is_deleted AS case_is_deleted
                FROM followup_actions fa
                JOIN collection_cases c ON c.id = fa.case_id
                WHERE fa.is_deleted = 1
                ORDER BY fa.deleted_at DESC, fa.id DESC
                LIMIT 200
                """
            ).fetchall()
            del_ids = [int(r["id"]) for r in del_action_rows]
            outcomes_map: dict[int, list[dict[str, Any]]] = {}
            if del_ids:
                ph = ",".join("?" for _ in del_ids)
                for o in conn.execute(
                    f"SELECT * FROM action_outcomes WHERE action_id IN ({ph}) ORDER BY id ASC",
                    del_ids,
                ).fetchall():
                    outcomes_map.setdefault(int(o["action_id"]), []).append(
                        {
                            "outcome_code": o["outcome_code"],
                            "outcome_label": o["outcome_label_snapshot"],
                            "custom_title": o["custom_title"],
                        }
                    )
            deleted_actions = [
                {
                    **dict(r),
                    "case_is_deleted": bool(r["case_is_deleted"]),
                    "outcomes": outcomes_map.get(int(r["id"]), []),
                }
                for r in del_action_rows
            ]
            return {
                "events": events,
                "deleted_cases": deleted_cases,
                "deleted_actions": deleted_actions,
            }
        finally:
            conn.close()

    def update_promise(self, promise_id: int, payload: dict[str, Any], user: dict[str, Any] | None) -> dict[str, Any]:
        status = str(payload.get("status") or "").strip()
        if status and status not in VALID_PROMISE_STATUSES:
            raise ValueError("وضعیت تعهد نامعتبر است.")
        username, full_name = _user_identity(user)
        now = utc_now_iso()
        conn = self._conn()
        try:
            with conn:
                row = conn.execute("SELECT * FROM payment_promises WHERE id = ? AND is_deleted = 0", (promise_id,)).fetchone()
                if not row:
                    raise NotFoundError("تعهد پیدا نشد.")
                new_status = status or row["status"]
                fulfilled_amt = (
                    float(payload["fulfilled_amount_rial"])
                    if payload.get("fulfilled_amount_rial") is not None
                    else float(row["fulfilled_amount_rial"])
                )
                new_note = payload["note"] if "note" in payload and payload["note"] is not None else row["note"]
                conn.execute(
                    """
                    UPDATE payment_promises
                    SET status = ?, fulfilled_amount_rial = ?, note = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (new_status, fulfilled_amt, new_note, now, promise_id),
                )
                conn.execute(
                    """
                    INSERT INTO case_audit_log(
                        case_id, event_type, actor_username, actor_name,
                        old_value_json, new_value_json, reason, created_at
                    ) VALUES (?, 'promise_updated', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row["case_id"],
                        username,
                        full_name,
                        json.dumps({"status": row["status"], "fulfilled_amount_rial": row["fulfilled_amount_rial"]}),
                        json.dumps({"status": new_status, "fulfilled_amount_rial": fulfilled_amt}),
                        "به‌روزرسانی وضعیت تعهد پرداخت",
                        now,
                    ),
                )
            updated = conn.execute("SELECT * FROM payment_promises WHERE id = ?", (promise_id,)).fetchone()
            return dict(updated)
        finally:
            conn.close()

    def update_task(self, task_id: int, payload: dict[str, Any], user: dict[str, Any] | None) -> dict[str, Any]:
        status = str(payload.get("status") or "").strip()
        if status and status not in VALID_TASK_STATUSES:
            raise ValueError("وضعیت کار نامعتبر است.")
        username, full_name = _user_identity(user)
        now = utc_now_iso()
        conn = self._conn()
        try:
            with conn:
                row = conn.execute("SELECT * FROM worklist_tasks WHERE id = ? AND is_deleted = 0", (task_id,)).fetchone()
                if not row:
                    raise NotFoundError("کار مورد نظر پیدا نشد.")
                new_status = status or row["status"]
                completed_at = now if new_status == "done" else None
                conn.execute(
                    "UPDATE worklist_tasks SET status = ?, completed_at = ? WHERE id = ?",
                    (new_status, completed_at, task_id),
                )
                conn.execute(
                    """
                    INSERT INTO case_audit_log(
                        case_id, event_type, actor_username, actor_name,
                        old_value_json, new_value_json, reason, created_at
                    ) VALUES (?, 'task_updated', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row["case_id"],
                        username,
                        full_name,
                        json.dumps({"status": row["status"]}),
                        json.dumps({"status": new_status}),
                        f"به‌روزرسانی کار کارتابل: {row['title']}",
                        now,
                    ),
                )
            updated = conn.execute("SELECT * FROM worklist_tasks WHERE id = ?", (task_id,)).fetchone()
            return dict(updated)
        finally:
            conn.close()

    # ------------------------------------------------------------ worklist & reports
    def get_worklist(self, tab: str = "overdue", assignee_username: str | None = None) -> dict[str, Any]:
        today = date.today().isoformat()
        conn = self._conn()
        try:
            assignee_sql = " AND LOWER(t.assignee_username) = LOWER(?)" if assignee_username else ""
            assignee_params = [assignee_username] if assignee_username else []

            def fetch_tasks(date_cond: str, date_params: list[Any]) -> list[dict[str, Any]]:
                rows = conn.execute(
                    f"""
                    SELECT t.*, c.customer_name, c.customer_code, c.source_system, c.external_ref,
                           c.branch_name, c.last_debt_rial, c.last_returned_rial, c.workflow_status
                    FROM worklist_tasks t
                    JOIN collection_cases c ON c.id = t.case_id
                    WHERE t.is_deleted = 0 AND c.is_deleted = 0 AND t.status = 'open' AND {date_cond} {assignee_sql}
                    ORDER BY t.due_date ASC, c.last_debt_rial DESC
                    """,
                    [*date_params, *assignee_params],
                ).fetchall()
                return [dict(r) for r in rows]

            overdue_tasks = fetch_tasks("substr(t.due_date, 1, 10) < ?", [today])
            today_tasks = fetch_tasks("substr(t.due_date, 1, 10) = ?", [today])
            upcoming_tasks = fetch_tasks("substr(t.due_date, 1, 10) > ?", [today])

            review_sql = "SELECT * FROM collection_cases WHERE is_deleted = 0 AND workflow_status = 'pending_finance_review'"
            review_params: list[Any] = []
            if assignee_username:
                review_sql += " AND LOWER(assignee_username) = LOWER(?)"
                review_params.append(assignee_username)
            review_sql += " ORDER BY updated_at DESC"
            review_rows = conn.execute(review_sql, review_params).fetchall()
            review_ids = [int(r["id"]) for r in review_rows]
            latest_outcomes = self._latest_outcomes_for_cases(conn, review_ids)
            pending_review = []
            for r in review_rows:
                d = dict(r)
                d["latest_outcomes"] = latest_outcomes.get(int(r["id"]), [])
                pending_review.append(d)

            promise_sql = """
                SELECT p.*, c.customer_name, c.customer_code, c.source_system, c.external_ref,
                       c.branch_name, c.last_debt_rial
                FROM payment_promises p
                JOIN collection_cases c ON c.id = p.case_id
                WHERE p.is_deleted = 0 AND c.is_deleted = 0 AND p.status IN ('pending', 'partial', 'overdue')
            """
            promise_params: list[Any] = []
            if assignee_username:
                promise_sql += " AND (LOWER(c.assignee_username) = LOWER(?) OR LOWER(p.created_by_username) = LOWER(?))"
                promise_params.extend([assignee_username, assignee_username])
            promise_sql += " ORDER BY p.due_date ASC"
            promises = [dict(r) for r in conn.execute(promise_sql, promise_params).fetchall()]

            counts = {
                "overdue": len(overdue_tasks),
                "today": len(today_tasks),
                "upcoming": len(upcoming_tasks),
                "pending_finance_review": len(pending_review),
                "promises": len(promises),
            }
            buckets = {
                "overdue": overdue_tasks,
                "today": today_tasks,
                "upcoming": upcoming_tasks,
                "pending_finance_review": pending_review,
                "promises": promises,
            }
            return {
                "today": today,
                "tab": tab,
                "counts": counts,
                "items": buckets.get(tab, overdue_tasks),
                "buckets": buckets,
            }
        finally:
            conn.close()

    def get_reports(self) -> dict[str, Any]:
        today = date.today().isoformat()
        conn = self._conn()
        try:
            outcome_rows = conn.execute(
                """
                SELECT ao.outcome_code,
                       MAX(ao.outcome_label_snapshot) AS outcome_label,
                       COUNT(*) AS action_count,
                       COUNT(DISTINCT ao.case_id) AS case_count,
                       COALESCE((
                           SELECT SUM(c2.last_debt_rial)
                           FROM collection_cases c2
                           WHERE c2.is_deleted = 0
                             AND c2.id IN (
                                 SELECT DISTINCT ao2.case_id
                                 FROM action_outcomes ao2
                                 JOIN followup_actions fa2 ON fa2.id = ao2.action_id
                                 WHERE fa2.is_deleted = 0 AND ao2.outcome_code = ao.outcome_code
                             )
                       ), 0) AS distinct_case_debt_rial
                FROM action_outcomes ao
                JOIN followup_actions fa ON fa.id = ao.action_id
                JOIN collection_cases c ON c.id = ao.case_id
                WHERE fa.is_deleted = 0 AND c.is_deleted = 0
                GROUP BY ao.outcome_code
                ORDER BY action_count DESC
                """
            ).fetchall()

            status_rows = conn.execute(
                """
                SELECT workflow_status,
                       COUNT(*) AS case_count,
                       COALESCE(SUM(last_debt_rial), 0) AS total_debt_rial
                FROM collection_cases
                WHERE is_deleted = 0
                GROUP BY workflow_status
                """
            ).fetchall()

            branch_rows = conn.execute(
                """
                SELECT COALESCE(branch_name, CASE source_system WHEN 'rahkaran' THEN 'راهکاران' ELSE 'نامشخص' END) AS branch_name,
                       source_system,
                       COUNT(*) AS case_count,
                       COALESCE(SUM(last_debt_rial), 0) AS total_debt_rial,
                       COALESCE(SUM(last_returned_rial), 0) AS total_returned_rial
                FROM collection_cases
                WHERE is_deleted = 0
                GROUP BY source_system, branch_name
                ORDER BY total_debt_rial DESC
                """
            ).fetchall()

            officer_rows = conn.execute(
                """
                SELECT fa.created_by_username AS username,
                       MAX(fa.created_by_name) AS full_name,
                       COUNT(*) AS total_actions,
                       COUNT(DISTINCT fa.case_id) AS followed_cases
                FROM followup_actions fa
                JOIN collection_cases c ON c.id = fa.case_id
                WHERE fa.is_deleted = 0 AND c.is_deleted = 0
                GROUP BY fa.created_by_username
                ORDER BY total_actions DESC
                """
            ).fetchall()

            promise_by_user = {
                r["created_by_username"]: dict(r)
                for r in conn.execute(
                    """
                    SELECT p.created_by_username,
                           COUNT(*) AS total_promises,
                           SUM(CASE WHEN p.status = 'fulfilled' THEN 1 ELSE 0 END) AS fulfilled_count,
                           SUM(CASE WHEN p.status = 'pending' AND substr(p.due_date, 1, 10) < ? THEN 1 ELSE 0 END) AS overdue_count,
                           COALESCE(SUM(p.amount_rial), 0) AS promised_amount_rial,
                           COALESCE(SUM(p.fulfilled_amount_rial), 0) AS fulfilled_amount_rial
                    FROM payment_promises p
                    JOIN collection_cases c ON c.id = p.case_id
                    WHERE p.is_deleted = 0 AND c.is_deleted = 0
                    GROUP BY p.created_by_username
                    """,
                    (today,),
                ).fetchall()
            }

            officers = []
            for r in officer_rows:
                p = promise_by_user.get(r["username"], {})
                officers.append(
                    {
                        "username": r["username"],
                        "full_name": r["full_name"],
                        "total_actions": r["total_actions"],
                        "followed_cases": r["followed_cases"],
                        "total_promises": int(p.get("total_promises") or 0),
                        "fulfilled_promises": int(p.get("fulfilled_count") or 0),
                        "overdue_promises": int(p.get("overdue_count") or 0),
                        "promised_amount_rial": float(p.get("promised_amount_rial") or 0),
                        "fulfilled_amount_rial": float(p.get("fulfilled_amount_rial") or 0),
                    }
                )

            summary_row = conn.execute(
                """
                SELECT COUNT(*) AS total_cases,
                       SUM(CASE WHEN workflow_status != 'closed' THEN 1 ELSE 0 END) AS active_cases,
                       SUM(CASE WHEN workflow_status = 'pending_finance_review' THEN 1 ELSE 0 END) AS pending_finance_review,
                       (SELECT COUNT(*) FROM followup_actions fa JOIN collection_cases c2 ON c2.id = fa.case_id WHERE fa.is_deleted = 0 AND c2.is_deleted = 0) AS total_actions,
                       (SELECT COUNT(*) FROM worklist_tasks t JOIN collection_cases c3 ON c3.id = t.case_id WHERE t.is_deleted = 0 AND c3.is_deleted = 0 AND t.status = 'open' AND substr(t.due_date, 1, 10) < ?) AS overdue_tasks
                FROM collection_cases
                WHERE is_deleted = 0
                """,
                (today,),
            ).fetchone()

            return {
                "summary": dict(summary_row) if summary_row else {},
                "by_outcome": [dict(r) for r in outcome_rows],
                "by_status": [
                    {
                        **dict(r),
                        "workflow_status_label": WORKFLOW_STATUS_LABELS.get(
                            r["workflow_status"], r["workflow_status"]
                        ),
                    }
                    for r in status_rows
                ],
                "by_branch": [dict(r) for r in branch_rows],
                "by_officer": officers,
                "note": "آمار پیگیری و تعهدات صرفاً بیانگر فعالیت تیم وصول است و تسویه قطعی مالی تنها پس از ثبت در سیستم مالی (ERP) محاسبه می‌شود.",
            }
        finally:
            conn.close()

    def get_report_by_date(self, selected_date: str | None = None) -> dict[str, Any]:
        """Return active dates summary and full chronological events for the selected date."""
        conn = self._conn()
        try:
            date_stats: dict[str, dict[str, Any]] = {}

            def _ensure_day(d: str) -> dict[str, Any]:
                return date_stats.setdefault(
                    d,
                    {
                        "date": d,
                        "action_count": 0,
                        "audit_count": 0,
                        "case_ids": set(),
                        "officers": set(),
                    },
                )

            for r in conn.execute(
                """
                SELECT substr(fa.occurred_at, 1, 10) AS d, fa.case_id, fa.created_by_name
                FROM followup_actions fa
                JOIN collection_cases c ON c.id = fa.case_id
                WHERE fa.is_deleted = 0 AND c.is_deleted = 0
                  AND fa.occurred_at IS NOT NULL AND length(fa.occurred_at) >= 10
                """
            ).fetchall():
                st = _ensure_day(r["d"])
                st["action_count"] += 1
                st["case_ids"].add(int(r["case_id"]))
                if r["created_by_name"]:
                    st["officers"].add(r["created_by_name"])

            for r in conn.execute(
                f"""
                SELECT substr(al.created_at, 1, 10) AS d, al.case_id, al.actor_name
                FROM case_audit_log al
                JOIN collection_cases c ON c.id = al.case_id
                WHERE al.event_type != 'followup_logged'
                  AND al.event_type NOT IN ({_ADMIN_AUDIT_SQL})
                  AND c.is_deleted = 0
                  AND al.created_at IS NOT NULL AND length(al.created_at) >= 10
                """
            ).fetchall():
                st = _ensure_day(r["d"])
                st["audit_count"] += 1
                st["case_ids"].add(int(r["case_id"]))
                if r["actor_name"]:
                    st["officers"].add(r["actor_name"])

            dates = [
                {
                    "date": d,
                    "action_count": info["action_count"],
                    "audit_count": info["audit_count"],
                    "unique_cases": len(info["case_ids"]),
                    "officers": sorted(info["officers"]),
                }
                for d, info in sorted(date_stats.items(), key=lambda kv: kv[0], reverse=True)
            ]

            active_date = (
                selected_date.strip()[:10]
                if selected_date and selected_date.strip()
                else (dates[0]["date"] if dates else date.today().isoformat())
            )

            action_rows = conn.execute(
                """
                SELECT fa.*, c.customer_name, c.customer_code, c.branch_name,
                       c.source_system, c.external_ref, c.last_debt_rial
                FROM followup_actions fa
                JOIN collection_cases c ON c.id = fa.case_id
                WHERE fa.is_deleted = 0 AND c.is_deleted = 0
                  AND substr(fa.occurred_at, 1, 10) = ?
                ORDER BY fa.occurred_at DESC, fa.id DESC
                """,
                (active_date,),
            ).fetchall()

            action_ids = [int(a["id"]) for a in action_rows]
            outcomes_by_action: dict[int, list[dict[str, Any]]] = {}
            if action_ids:
                placeholders = ",".join("?" for _ in action_ids)
                for o in conn.execute(
                    f"SELECT * FROM action_outcomes WHERE action_id IN ({placeholders}) ORDER BY id ASC",
                    action_ids,
                ).fetchall():
                    outcomes_by_action.setdefault(int(o["action_id"]), []).append(
                        {
                            "outcome_code": o["outcome_code"],
                            "outcome_label": o["outcome_label_snapshot"],
                            "custom_title": o["custom_title"],
                            "custom_description": o["custom_description"],
                        }
                    )

            events: list[dict[str, Any]] = []
            for a in action_rows:
                outs = outcomes_by_action.get(int(a["id"]), [])
                out_titles = ", ".join(
                    f"{o['outcome_label']}{': ' + o['custom_title'] if o['custom_title'] else ''}"
                    for o in outs
                )
                events.append(
                    {
                        "id": f"action-{a['id']}",
                        "kind": "followup",
                        "timestamp": a["occurred_at"],
                        "case_id": int(a["case_id"]),
                        "customer_name": a["customer_name"],
                        "customer_code": a["customer_code"],
                        "branch_name": a["branch_name"],
                        "source_system": a["source_system"],
                        "external_ref": a["external_ref"],
                        "last_debt_rial": float(a["last_debt_rial"] or 0),
                        "actor_username": a["created_by_username"],
                        "actor_name": a["created_by_name"],
                        "summary": out_titles or "ثبت پیگیری",
                        "details": {
                            "channel": a["channel"],
                            "note": a["note"],
                            "workflow_status_after": a["workflow_status_after"],
                            "workflow_status_after_label": WORKFLOW_STATUS_LABELS.get(
                                a["workflow_status_after"], a["workflow_status_after"]
                            ),
                            "outcomes": outs,
                        },
                    }
                )

            audit_rows = conn.execute(
                f"""
                SELECT al.*, c.customer_name, c.customer_code, c.branch_name,
                       c.source_system, c.external_ref, c.last_debt_rial
                FROM case_audit_log al
                JOIN collection_cases c ON c.id = al.case_id
                WHERE al.event_type != 'followup_logged'
                  AND al.event_type NOT IN ({_ADMIN_AUDIT_SQL})
                  AND c.is_deleted = 0
                  AND substr(al.created_at, 1, 10) = ?
                ORDER BY al.created_at DESC, al.id DESC
                """,
                (active_date,),
            ).fetchall()

            for r in audit_rows:
                events.append(
                    {
                        "id": f"audit-{r['id']}",
                        "kind": "audit",
                        "event_type": r["event_type"],
                        "timestamp": r["created_at"],
                        "case_id": int(r["case_id"]),
                        "customer_name": r["customer_name"],
                        "customer_code": r["customer_code"],
                        "branch_name": r["branch_name"],
                        "source_system": r["source_system"],
                        "external_ref": r["external_ref"],
                        "last_debt_rial": float(r["last_debt_rial"] or 0),
                        "actor_username": r["actor_username"],
                        "actor_name": r["actor_name"],
                        "summary": r["reason"] or r["event_type"],
                        "details": {
                            "old_value": json.loads(r["old_value_json"]) if r["old_value_json"] else None,
                            "new_value": json.loads(r["new_value_json"]) if r["new_value_json"] else None,
                            "reason": r["reason"],
                        },
                    }
                )

            events.sort(key=lambda e: str(e["timestamp"] or ""), reverse=True)
            return {
                "dates": dates,
                "selected_date": active_date,
                "events": events,
            }
        finally:
            conn.close()

    def get_report_by_officer(
        self, username: str | None = None, period: str = "all"
    ) -> dict[str, Any]:
        """Return per-officer activity summary and detailed actions/cases for a selected officer."""
        today_dt = date.today()
        today_str = today_dt.isoformat()
        since_date: str | None = None
        if period == "today":
            since_date = today_str
        elif period == "7d":
            since_date = (today_dt - timedelta(days=6)).isoformat()
        elif period == "30d":
            since_date = (today_dt - timedelta(days=29)).isoformat()
        else:
            period = "all"

        conn = self._conn()
        try:
            people: dict[str, str] = {}
            for r in conn.execute("SELECT username, full_name FROM collection_users").fetchall():
                if r["username"]:
                    people[r["username"]] = r["full_name"] or r["username"]
            for r in conn.execute(
                "SELECT fa.created_by_username AS u, MAX(fa.created_by_name) AS n FROM followup_actions fa JOIN collection_cases c ON c.id = fa.case_id WHERE fa.is_deleted = 0 AND c.is_deleted = 0 GROUP BY fa.created_by_username"
            ).fetchall():
                if r["u"] and r["u"] not in people:
                    people[r["u"]] = r["n"] or r["u"]
            for r in conn.execute(
                "SELECT assignee_username AS u, MAX(assignee_name) AS n FROM collection_cases WHERE is_deleted = 0 AND assignee_username IS NOT NULL GROUP BY assignee_username"
            ).fetchall():
                if r["u"] and r["u"] not in people:
                    people[r["u"]] = r["n"] or r["u"]

            date_cond = "AND substr(fa.occurred_at, 1, 10) >= ?" if since_date else ""
            date_params: list[Any] = [since_date] if since_date else []

            period_stats = {
                r["username"]: dict(r)
                for r in conn.execute(
                    f"""
                    SELECT fa.created_by_username AS username,
                           COUNT(*) AS total_actions,
                           COUNT(DISTINCT fa.case_id) AS followed_cases,
                           MAX(fa.occurred_at) AS last_activity_at
                    FROM followup_actions fa
                    JOIN collection_cases c ON c.id = fa.case_id
                    WHERE fa.is_deleted = 0 AND c.is_deleted = 0 {date_cond}
                    GROUP BY fa.created_by_username
                    """,
                    date_params,
                ).fetchall()
            }

            today_stats = {
                r["username"]: int(r["today_actions"] or 0)
                for r in conn.execute(
                    """
                    SELECT fa.created_by_username AS username, COUNT(*) AS today_actions
                    FROM followup_actions fa
                    JOIN collection_cases c ON c.id = fa.case_id
                    WHERE fa.is_deleted = 0 AND c.is_deleted = 0
                      AND substr(fa.occurred_at, 1, 10) = ?
                    GROUP BY fa.created_by_username
                    """,
                    (today_str,),
                ).fetchall()
            }

            promise_cond = "AND substr(p.created_at, 1, 10) >= ?" if since_date else ""
            promise_stats = {
                r["created_by_username"]: dict(r)
                for r in conn.execute(
                    f"""
                    SELECT p.created_by_username,
                           COUNT(*) AS total_promises,
                           SUM(CASE WHEN p.status = 'fulfilled' THEN 1 ELSE 0 END) AS fulfilled_promises,
                           SUM(CASE WHEN p.status = 'pending' AND substr(p.due_date, 1, 10) < ? THEN 1 ELSE 0 END) AS overdue_promises,
                           COALESCE(SUM(p.amount_rial), 0) AS promised_amount_rial
                    FROM payment_promises p
                    JOIN collection_cases c ON c.id = p.case_id
                    WHERE p.is_deleted = 0 AND c.is_deleted = 0 {promise_cond}
                    GROUP BY p.created_by_username
                    """,
                    [today_str, *date_params],
                ).fetchall()
            }

            officers: list[dict[str, Any]] = []
            for uname, fname in people.items():
                ps = period_stats.get(uname, {})
                pr = promise_stats.get(uname, {})
                officers.append(
                    {
                        "username": uname,
                        "full_name": fname,
                        "total_actions": int(ps.get("total_actions") or 0),
                        "followed_cases": int(ps.get("followed_cases") or 0),
                        "today_actions": today_stats.get(uname, 0),
                        "last_activity_at": ps.get("last_activity_at"),
                        "total_promises": int(pr.get("total_promises") or 0),
                        "fulfilled_promises": int(pr.get("fulfilled_promises") or 0),
                        "overdue_promises": int(pr.get("overdue_promises") or 0),
                        "promised_amount_rial": float(pr.get("promised_amount_rial") or 0),
                    }
                )
            officers.sort(key=lambda o: (-o["total_actions"], -o["today_actions"], o["full_name"]))

            selected_username = username.strip() if username and username.strip() else None
            selected_officer = next((o for o in officers if o["username"] == selected_username), None)

            actions: list[dict[str, Any]] = []
            cases: list[dict[str, Any]] = []
            if selected_username:
                act_rows = conn.execute(
                    f"""
                    SELECT fa.*, c.customer_name, c.customer_code, c.branch_name,
                           c.source_system, c.external_ref, c.last_debt_rial
                    FROM followup_actions fa
                    JOIN collection_cases c ON c.id = fa.case_id
                    WHERE fa.is_deleted = 0 AND c.is_deleted = 0
                      AND fa.created_by_username = ? {date_cond}
                    ORDER BY fa.occurred_at DESC, fa.id DESC
                    LIMIT 200
                    """,
                    [selected_username, *date_params],
                ).fetchall()
                act_ids = [int(a["id"]) for a in act_rows]
                outcomes_map: dict[int, list[dict[str, Any]]] = {}
                if act_ids:
                    placeholders = ",".join("?" for _ in act_ids)
                    for o in conn.execute(
                        f"SELECT * FROM action_outcomes WHERE action_id IN ({placeholders}) ORDER BY id ASC",
                        act_ids,
                    ).fetchall():
                        outcomes_map.setdefault(int(o["action_id"]), []).append(
                            {
                                "outcome_code": o["outcome_code"],
                                "outcome_label": o["outcome_label_snapshot"],
                                "custom_title": o["custom_title"],
                            }
                        )
                for a in act_rows:
                    actions.append(
                        {
                            "id": int(a["id"]),
                            "case_id": int(a["case_id"]),
                            "customer_name": a["customer_name"],
                            "customer_code": a["customer_code"],
                            "branch_name": a["branch_name"],
                            "source_system": a["source_system"],
                            "last_debt_rial": float(a["last_debt_rial"] or 0),
                            "channel": a["channel"],
                            "occurred_at": a["occurred_at"],
                            "note": a["note"],
                            "workflow_status_after": a["workflow_status_after"],
                            "workflow_status_after_label": WORKFLOW_STATUS_LABELS.get(
                                a["workflow_status_after"], a["workflow_status_after"]
                            ),
                            "outcomes": outcomes_map.get(int(a["id"]), []),
                        }
                    )

                case_rows = conn.execute(
                    """
                    SELECT DISTINCT c.*,
                           (SELECT COUNT(*) FROM followup_actions fa2 WHERE fa2.case_id = c.id AND fa2.is_deleted = 0) AS action_count,
                           (SELECT fa2.occurred_at FROM followup_actions fa2 WHERE fa2.case_id = c.id AND fa2.is_deleted = 0 ORDER BY fa2.id DESC LIMIT 1) AS last_action_at
                    FROM collection_cases c
                    WHERE c.is_deleted = 0
                      AND (
                          c.assignee_username = ?
                          OR EXISTS (SELECT 1 FROM followup_actions fa WHERE fa.case_id = c.id AND fa.is_deleted = 0 AND fa.created_by_username = ?)
                      )
                    ORDER BY c.updated_at DESC
                    LIMIT 200
                    """,
                    (selected_username, selected_username),
                ).fetchall()
                case_ids = [int(r["id"]) for r in case_rows]
                latest_outcomes = self._latest_outcomes_for_cases(conn, case_ids)
                for r in case_rows:
                    d = dict(r)
                    d["workflow_status_label"] = WORKFLOW_STATUS_LABELS.get(d["workflow_status"], d["workflow_status"])
                    d["latest_outcomes"] = latest_outcomes.get(int(r["id"]), [])
                    cases.append(d)

            return {
                "period": period,
                "officers": officers,
                "selected_username": selected_username,
                "selected_officer": selected_officer,
                "actions": actions,
                "cases": cases,
            }
        finally:
            conn.close()

    def get_report_by_customer(
        self, search: str | None = None, case_id: int | None = None
    ) -> dict[str, Any]:
        """Search tracked customer cases and return full chronological history for the selected customer."""
        conn = self._conn()
        try:
            where = ["c.is_deleted = 0"]
            params: list[Any] = []
            if search and search.strip():
                q = f"%{search.strip()}%"
                where.append(
                    "(c.customer_name LIKE ? OR c.customer_code LIKE ? OR c.external_ref LIKE ? OR c.branch_name LIKE ?)"
                )
                params.extend([q, q, q, q])

            rows = conn.execute(
                f"""
                SELECT c.*,
                       (SELECT COUNT(*) FROM followup_actions fa WHERE fa.case_id = c.id AND fa.is_deleted = 0) AS action_count,
                       (SELECT fa.occurred_at FROM followup_actions fa WHERE fa.case_id = c.id AND fa.is_deleted = 0 ORDER BY fa.id DESC LIMIT 1) AS last_action_at
                FROM collection_cases c
                WHERE {' AND '.join(where)}
                ORDER BY c.updated_at DESC, c.id DESC
                LIMIT 200
                """,
                params,
            ).fetchall()

            case_ids = [int(r["id"]) for r in rows]
            latest_outcomes = self._latest_outcomes_for_cases(conn, case_ids)
            customers: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["workflow_status_label"] = WORKFLOW_STATUS_LABELS.get(d["workflow_status"], d["workflow_status"])
                d["latest_outcomes"] = latest_outcomes.get(int(r["id"]), [])
                customers.append(d)
        finally:
            conn.close()

        detail: dict[str, Any] | None = None
        timeline: list[dict[str, Any]] = []
        if case_id is not None:
            detail = self.get_case_detail(case_id)
            for a in detail.get("actions") or []:
                outs = a.get("outcomes") or []
                out_titles = ", ".join(
                    f"{o['outcome_label']}{': ' + o['custom_title'] if o.get('custom_title') else ''}"
                    for o in outs
                )
                timeline.append(
                    {
                        "id": f"action-{a['id']}",
                        "kind": "followup",
                        "timestamp": a["occurred_at"],
                        "actor_name": a["created_by_name"],
                        "summary": out_titles or "ثبت پیگیری",
                        "note": a.get("note"),
                        "channel": a.get("channel"),
                        "outcomes": outs,
                        "workflow_status_after_label": WORKFLOW_STATUS_LABELS.get(
                            a.get("workflow_status_after"), a.get("workflow_status_after")
                        ),
                    }
                )
            for p in detail.get("promises") or []:
                timeline.append(
                    {
                        "id": f"promise-{p['id']}",
                        "kind": "promise",
                        "timestamp": p["created_at"],
                        "actor_name": p["created_by_name"],
                        "summary": f"تعهد پرداخت ({p['promise_type']})",
                        "amount_rial": float(p.get("amount_rial") or 0),
                        "due_date": p.get("due_date"),
                        "status": p.get("status"),
                        "note": p.get("note"),
                    }
                )
            for al in detail.get("audit_log") or []:
                if al["event_type"] == "followup_logged":
                    continue
                timeline.append(
                    {
                        "id": f"audit-{al['id']}",
                        "kind": "audit",
                        "event_type": al["event_type"],
                        "timestamp": al["created_at"],
                        "actor_name": al["actor_name"],
                        "summary": al.get("reason") or al["event_type"],
                        "old_value": al.get("old_value"),
                        "new_value": al.get("new_value"),
                    }
                )
            timeline.sort(key=lambda e: str(e.get("timestamp") or ""), reverse=True)

        return {
            "customers": customers,
            "selected_case_id": case_id,
            "detail": detail,
            "timeline": timeline,
        }

    # ------------------------------------------------------------ receivables overlay & filtering
    def _latest_outcomes_for_cases(
        self, conn: sqlite3.Connection, case_ids: list[int]
    ) -> dict[int, list[dict[str, Any]]]:
        if not case_ids:
            return {}
        placeholders = ",".join("?" for _ in case_ids)
        rows = conn.execute(
            f"""
            SELECT ao.case_id, ao.action_id, ao.outcome_code, ao.outcome_label_snapshot,
                   ao.custom_title, fa.occurred_at
            FROM action_outcomes ao
            JOIN followup_actions fa ON fa.id = ao.action_id
            WHERE ao.case_id IN ({placeholders})
              AND fa.is_deleted = 0
              AND ao.action_id = (
                  SELECT MAX(fa2.id) FROM followup_actions fa2 WHERE fa2.case_id = ao.case_id AND fa2.is_deleted = 0
              )
            ORDER BY ao.id ASC
            """,
            case_ids,
        ).fetchall()
        out: dict[int, list[dict[str, Any]]] = {}
        for r in rows:
            out.setdefault(int(r["case_id"]), []).append(
                {
                    "outcome_code": r["outcome_code"],
                    "outcome_label": r["outcome_label_snapshot"],
                    "custom_title": r["custom_title"],
                    "occurred_at": r["occurred_at"],
                }
            )
        return out

    def _cases_map(self, source_system: str) -> dict[str, dict[str, Any]]:
        conn = self._conn()
        try:
            rows = conn.execute(
                """
                SELECT c.*,
                    (SELECT COUNT(*) FROM followup_actions fa WHERE fa.case_id = c.id AND fa.is_deleted = 0) AS action_count,
                    (SELECT fa.occurred_at FROM followup_actions fa WHERE fa.case_id = c.id AND fa.is_deleted = 0 ORDER BY fa.id DESC LIMIT 1) AS last_action_at
                FROM collection_cases c
                WHERE c.source_system = ? AND c.is_deleted = 0
                """,
                (source_system,),
            ).fetchall()
            case_ids = [int(r["id"]) for r in rows]
            latest_outcomes = self._latest_outcomes_for_cases(conn, case_ids)
            all_outcome_codes: dict[int, set[str]] = {}
            if case_ids:
                placeholders = ",".join("?" for _ in case_ids)
                for o in conn.execute(
                    f"""
                    SELECT DISTINCT ao.case_id, ao.outcome_code
                    FROM action_outcomes ao
                    JOIN followup_actions fa ON fa.id = ao.action_id
                    WHERE ao.case_id IN ({placeholders}) AND fa.is_deleted = 0
                    """,
                    case_ids,
                ).fetchall():
                    all_outcome_codes.setdefault(int(o["case_id"]), set()).add(o["outcome_code"])

            result: dict[str, dict[str, Any]] = {}
            for r in rows:
                cid = int(r["id"])
                result[str(r["external_ref"])] = {
                    "case_id": cid,
                    "workflow_status": r["workflow_status"],
                    "workflow_status_label": WORKFLOW_STATUS_LABELS.get(r["workflow_status"], r["workflow_status"]),
                    "priority": r["priority"],
                    "assignee_username": r["assignee_username"],
                    "assignee_name": r["assignee_name"],
                    "next_action_at": r["next_action_at"],
                    "next_action_note": r["next_action_note"],
                    "action_count": int(r["action_count"] or 0),
                    "last_action_at": r["last_action_at"],
                    "latest_outcomes": latest_outcomes.get(cid, []),
                    "all_outcome_codes": sorted(all_outcome_codes.get(cid, set())),
                }
            return result
        finally:
            conn.close()

    @staticmethod
    def _is_pre_1404_small_debt(row: dict[str, Any]) -> bool:
        debt_rial = float(row.get("debt_rial") or 0)
        if debt_rial >= 10_000_000:
            return False
        raw_date = str(
            row.get("oldest_unpaid_invoice_date_jalali")
            or row.get("last_invoice_date_jalali")
            or ""
        ).strip()
        if not raw_date:
            return False
        norm = raw_date.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
        m = re.match(r"^(1[34]\d{2})\b", norm)
        return bool(m and int(m.group(1)) < 1404)

    def merge_and_filter_customers(
        self,
        *,
        source_system: str,
        raw_customers: list[dict[str, Any]],
        search: str | None = None,
        visitor: str | None = None,
        workflow_status: str | None = None,
        outcome_code: str | None = None,
        priority: str | None = None,
        assignee: str | None = None,
        min_debt_rial: float | None = None,
        has_returned_cheque: bool = False,
        hide_old_small: bool = True,
        sort: str = "debt_desc",
        page: int = 1,
        page_size: int = 25,
        paginate: bool = True,
    ) -> dict[str, Any]:
        cases_by_ref = self._cases_map(source_system)
        today = date.today()
        merged: list[dict[str, Any]] = []
        for item in raw_customers:
            if hide_old_small and self._is_pre_1404_small_debt(item):
                continue
            ref = str(item["external_ref"])
            c = cases_by_ref.get(ref)
            prio_info = compute_auto_priority(item, today=today)
            monthly = group_debt_by_month(item.get("debt_by_date"), ledger_months=item.get("ledger_months"))
            merged.append(
                {
                    **item,
                    **prio_info,
                    "oldest_unpaid_invoice_date_jalali": prio_info.get("effective_oldest_debt_jalali")
                    or item.get("oldest_unpaid_invoice_date_jalali")
                    or "",
                    "monthly_breakdown": monthly,
                    "case_id": c["case_id"] if c else None,
                    "workflow_status": c["workflow_status"] if c else "untracked",
                    "workflow_status_label": c["workflow_status_label"] if c else "ثبت‌نشده",
                    "priority": prio_info["auto_priority"],
                    "assignee_username": c["assignee_username"] if c else None,
                    "assignee_name": c["assignee_name"] if c else None,
                    "next_action_at": c["next_action_at"] if c else None,
                    "next_action_note": c["next_action_note"] if c else None,
                    "action_count": c["action_count"] if c else 0,
                    "last_action_at": c["last_action_at"] if c else None,
                    "latest_outcomes": c["latest_outcomes"] if c else [],
                    "all_outcome_codes": c["all_outcome_codes"] if c else [],
                }
            )

        filtered = merged
        if search:
            q = search.strip().lower()
            filtered = [
                r
                for r in filtered
                if q in str(r.get("customer_name") or "").lower()
                or q in str(r.get("customer_code") or "").lower()
                or q in str(r.get("external_ref") or "").lower()
                or q in str(r.get("mobile") or "").lower()
                or q in str(r.get("tel") or "").lower()
                or q in str(r.get("branch_name") or "").lower()
            ]
        if visitor:
            v_q = visitor.strip()
            filtered = [
                r
                for r in filtered
                if v_q == str(r.get("visitor_name") or "")
                or any(v_q == str(v.get("visitor_name") or "") for v in (r.get("visitors") or []))
            ]
        if workflow_status:
            filtered = [r for r in filtered if r["workflow_status"] == workflow_status]
        if outcome_code:
            filtered = [r for r in filtered if outcome_code in (r.get("all_outcome_codes") or [])]
        if priority:
            filtered = [r for r in filtered if r.get("auto_priority") == priority]
        if assignee:
            filtered = [r for r in filtered if r.get("assignee_username") == assignee]
        if min_debt_rial is not None:
            filtered = [r for r in filtered if float(r.get("debt_rial") or 0) >= min_debt_rial]
        if has_returned_cheque:
            filtered = [r for r in filtered if float(r.get("returned_cheque_rial") or 0) > 0]

        def _sort_by_date_field(rows: list[dict[str, Any]], field: str, *, desc: bool, fallback_field: str | None = None) -> list[dict[str, Any]]:
            def _extract(r: dict[str, Any]) -> str:
                val = str(r.get(field) or "").strip()
                if not val and fallback_field:
                    val = str(r.get(fallback_field) or "").strip()
                return val

            if not desc:
                return sorted(
                    rows,
                    key=lambda r: (0 if _extract(r) else 1, _extract(r) or "9999/99/99", -float(r.get("debt_rial") or 0)),
                )
            with_date = [r for r in rows if _extract(r)]
            without_date = [r for r in rows if not _extract(r)]
            with_date.sort(key=lambda r: (_extract(r), float(r.get("debt_rial") or 0)), reverse=True)
            without_date.sort(key=lambda r: float(r.get("debt_rial") or 0), reverse=True)
            return with_date + without_date

        if sort == "priority_desc":
            filtered.sort(key=lambda r: (-int(r.get("priority_score") or 0), -float(r.get("debt_rial") or 0)))
        elif sort == "priority_asc":
            filtered.sort(key=lambda r: (int(r.get("priority_score") or 0), float(r.get("debt_rial") or 0)))
        elif sort == "debt_asc":
            filtered.sort(key=lambda r: float(r.get("debt_rial") or 0))
        elif sort == "returned_desc":
            filtered.sort(key=lambda r: float(r.get("returned_cheque_rial") or 0), reverse=True)
        elif sort == "returned_asc":
            filtered.sort(key=lambda r: float(r.get("returned_cheque_rial") or 0))
        elif sort == "name_asc":
            filtered.sort(key=lambda r: str(r.get("customer_name") or ""))
        elif sort == "oldest_date_asc":
            filtered = _sort_by_date_field(filtered, "oldest_unpaid_invoice_date_jalali", desc=False, fallback_field="last_invoice_date_jalali")
        elif sort == "oldest_date_desc":
            filtered = _sort_by_date_field(filtered, "oldest_unpaid_invoice_date_jalali", desc=True, fallback_field="last_invoice_date_jalali")
        elif sort == "last_invoice_asc":
            filtered = _sort_by_date_field(filtered, "last_invoice_date_jalali", desc=False)
        elif sort == "last_invoice_desc":
            filtered = _sort_by_date_field(filtered, "last_invoice_date_jalali", desc=True)
        elif sort == "last_payment_asc":
            filtered = _sort_by_date_field(filtered, "last_payment_date_jalali", desc=False)
        elif sort == "last_payment_desc":
            filtered = _sort_by_date_field(filtered, "last_payment_date_jalali", desc=True)
        elif sort.startswith("month:"):
            parts = sort.split(":")
            m_key = parts[1] if len(parts) > 1 else ""
            m_dir = parts[2] if len(parts) > 2 else "desc"

            def _month_val(r: dict[str, Any]) -> float:
                for mb in r.get("monthly_breakdown") or []:
                    if str(mb.get("month_key") or "") == m_key:
                        return float(mb.get("total_rial") or 0)
                return 0.0

            if m_dir == "asc":
                filtered.sort(
                    key=lambda r: (0 if _month_val(r) > 0 else 1, _month_val(r), -float(r.get("debt_rial") or 0))
                )
            else:
                filtered.sort(key=lambda r: (-_month_val(r), -float(r.get("debt_rial") or 0)))
        else:
            filtered.sort(key=lambda r: float(r.get("debt_rial") or 0), reverse=True)

        total = len(filtered)
        monthly_summary = aggregate_monthly_breakdown(filtered)
        if not paginate:
            return {
                "total": total,
                "page": 1,
                "page_size": total,
                "items": filtered,
                "monthly_summary": monthly_summary,
            }
        page = max(1, page)
        page_size = max(1, min(200, page_size))
        start = (page - 1) * page_size
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "items": filtered[start : start + page_size],
            "monthly_summary": monthly_summary,
        }
