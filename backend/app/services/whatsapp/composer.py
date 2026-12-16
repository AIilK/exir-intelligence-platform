"""ساختن پیام‌ها و فایل‌های اکسل واتساپ از داده زنده کارآمد و گزارش‌ساز اکسل (/reports).

- گزارش ویزیتور و سرپرست هیبرید: مستقیم از backend/app/services/excel_reports_service.py
  (بازه از اول ماه شمسی جاری تا امروز، همه مبالغ به ریال، با حفظ تمام ستون‌ها، ردیف‌های غیرفعال
  و اضافه شدن «چک‌های در شرف سررسید»).
- بازیابی شماره موبایل با ترتیب اولویت:
  ۱) دفترچه recipients در whatsapp.db (همراه با احترام به opted_out)
  ۲) ستون Mobile در tblVisitor / tblSupervisor
  ۳) شماره درج‌شده داخل نام
  ۴) tblUser.Mobile
  ۵) تطبیق غیرمبهم با dbo.tblPR_Employee.Mobile (با DLRef / AttendanceEmployeeRef / نام یکتا)
- تمام کوئری‌های ERP فقط خواندنی (SELECT با OPTION(MAXDOP 1)) هستند.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date
from typing import Any, Callable, Protocol

import jdatetime

from app.core.config import settings
from app.services.whatsapp import store
from app.services.whatsapp.waha_client import normalize_mobile
from app.utils.jalali import format_jalali_date

OPEN_UPCOMING_STATUSES = (1, 2, 3)  # غیرقطعی، نزد صندوق، واگذار شده (به بانک)
_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def fa_num(value: float | int) -> str:
    return f"{int(round(value or 0)):,}".replace(",", "٬").translate(_FA_DIGITS)


def toman(rial: float | int) -> str:
    return fa_num((rial or 0) / 10)


def rial_str(rial: float | int) -> str:
    return fa_num(rial or 0)


def pct_str(val: Any) -> str:
    if val is None:
        return "—"
    return f"{float(val) * 100:.1f}٪".translate(_FA_DIGITS)


def fa_text(value: Any) -> str:
    return str(value or "").translate(_FA_DIGITS)


_PHONE_IN_NAME = re.compile(r"[\s/\-–—،,]*(?:\+?98|0)?9\d{9}|[\s/\-–—،,]*(?:\+?98|0)9\d{2}[\s-]?\d{3}[\s-]?\d{4}")


def _norm(s: Any) -> str:
    return " ".join(str(s or "").replace("ي", "ی").replace("ك", "ک").replace("‌", " ").replace("\xa0", " ").split())


def _bkey(s: Any) -> str:
    return re.sub(r"^هیبریدی(?= )", "هیبرید", _norm(s))


def clean_name(raw: Any) -> str:
    """نام برای پیام: ی/ک فارسی، بدون شماره موبایلی که در کارآمد داخل نام نوشته شده."""
    name = str(raw or "").replace("ي", "ی").replace("ك", "ک")
    name = _PHONE_IN_NAME.sub("", name.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")))
    return re.sub(r"\s+", " ", name).strip(" /-–—،,") or str(raw or "")


def _pname(raw: Any) -> str:
    t = _norm(raw).translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))
    t = _PHONE_IN_NAME.sub(" ", t)
    return " ".join(re.sub(r"[-/]", " ", t).split())


_GIVEN_NAMES = {
    "علی", "محمد", "حسین", "حسن", "رضا", "مهدی", "سعید", "امیر", "فرشید", "اشکان", "کاوه", "فرزاد",
    "یاسین", "رسول", "شهرام", "حبیب", "مسعود", "مجید", "حمید", "وحید", "نوید", "فرهاد", "بهزاد",
    "بهنام", "پویا", "پدرام", "پرهام", "پارسا", "آرش", "آرمان", "احسان", "ایمان", "عرفان",
    "کیوان", "کامران", "کامیار", "مازیار", "مهرداد", "مهران", "میلاد", "میثم", "مصطفی", "مرتضی",
    "مجتبی", "محسن", "منصور", "ناصر", "نادر", "نیما", "سینا", "سهیل", "سجاد", "سامان", "سیاوش",
    "ساسان", "شاهین", "شهاب", "شایان", "صادق", "صالح", "طارق", "طاها", "عادل", "عباس", "عثمان",
    "غلام", "فواد", "فرید", "فریدون", "فرخ", "فیروز", "قادر", "قاسم", "کریم", "کیومرث", "گرشاسب",
    "لقمان", "محمود", "مختار", "مراد", "مسلم", "مظفر", "منوچهر", "موسی", "نبی", "نصرالله", "نعمت",
    "هادی", "هاشم", "هومن", "هوشنگ", "یوسف", "یونس", "اکبر", "اصغر", "جواد", "باقر", "تقی", "نقی",
    "جعفر", "جلال", "جمال", "جمشید", "حامد", "حجت", "حکمت", "حمزه", "خسرو", "دارا", "داریوش",
    "داود", "داوود", "رحیم", "رحمان", "رشید", "رامین", "روح", "زکریا", "زیاد", "سلمان", "سلیمان",
    "سیروس", "شاپور", "شکرالله", "ضیا", "عبدالله", "علیرضا", "محمدرضا", "محمدصالح", "محمدحسین",
    "محمدمهدی", "محمدعلی", "محمدامین", "محمدجواد", "امیرحسین", "امیرعلی", "امیرمحمد", "حمیدرضا",
    "غلامرضا", "علی‌اکبر", "علیاکبر", "سیدعلی", "سیدمحمد", "سیدرضا", "کاروان", "ابراهیم", "اسماعیل",
    "اسحاق", "الیاس", "ایوب", "بابک", "بهمن", "بهروز", "بیژن", "تورج", "تیمور", "جابر",
    "جاسم", "جهانگیر", "چنگیز", "حبیب‌الله", "حشمت", "حیدر", "خشایار", "دانیال", "ذبیح", "رامتین",
    "رستم", "زاهد", "زبیر", "سپهر", "سروش", "شریف", "شعبان", "شهریار", "شهروز", "صبور", "صفا",
    "طاهر", "طیب", "ظفر", "عارف", "عزیز", "عطا", "عظیم", "عمران", "عنایت", "عیسی", "غفار",
    "زهرا", "فاطمه", "مریم", "سارا", "نگین", "نگار", "نازنین", "مهسا", "شیما", "شیدا", "سمیرا",
    "سپیده", "سحر", "ساناز", "الهام", "الناز", "آزاده", "آرزو", "افسانه", "اکرم", "امینه",
    "بهاره", "بهناز", "پریسا", "پرستو", "پگاه", "ترانه", "تهمینه", "ثمین", "حدیث", "حسنا",
    "خاطره", "دریا", "دنیا", "راحله", "راضیه", "رویا", "ریحانه", "زهره", "زینب", "ژاله",
    "سمانه", "سمیه", "سودابه", "سوسن", "سهیلا", "سیما", "شبنم", "شراره", "شهره", "شهرزاد",
    "شیوا", "صدیقه", "صفورا", "طاهره", "عاطفه", "عذرا", "غزاله", "فرزانه", "فرشته", "فریبا",
    "فائزه", "کتایون", "کیانا", "گلناز", "لاله", "لیلا", "مائده", "مرجان", "مرضیه", "مژده",
    "مژگان", "معصومه", "ملیحه", "مونا", "مهتاب", "مهدیه", "مهرناز", "مهری", "مینا", "نادیا",
    "نرگس", "نسرین", "نسترن", "نفیسه", "نوشین", "نیلوفر", "هاجر", "هدیه", "هستی", "هنگامه", "یاسمن", "یلدا",
}
_COMPOUND_GIVEN_PREFIX = {"محمد", "علی", "امیر", "سید", "غلام", "حسین", "حسن", "ابو", "عبد"}
_SURNAME_SUFFIXES = (
    "زاده", "پور", "نژاد", "بیگی", "مقدم", "منش", "بخش", "خانی", "آبادی", "لو", "وند", "فر", "نیا", "چی", "یان",
)
_REGION_WORDS = {
    "هیبرید", "هیبریدی", "تهران", "اصفهان", "شیراز", "مشهد", "تبریز", "قم", "کرمان", "کرمانشاه",
    "گیلان", "مازندران", "اردبیل", "قزوین", "مرکزی", "یزد", "بوشهر", "کردستان", "لرستان", "همدان",
    "زنجان", "سمنان", "گلستان", "هرمزگان", "خوزستان", "فارس", "خراسان", "البرز", "آذربایجان",
    "شرقی", "غربی", "شرق", "غرب", "شمال", "جنوب", "دفتر",
}


def _strip_region_affix(cleaned: str) -> str:
    parts = [p.strip() for p in re.split(r"\s*[-–—]\s*", cleaned) if p.strip()]
    if len(parts) <= 1:
        return cleaned
    kept = [p for p in parts if not all(w in _REGION_WORDS for w in p.split())]
    return " ".join(kept) if kept else cleaned


def format_person_name(raw_name: Any, *, dl_ref: Any = None, resolver: "PhoneResolver | None" = None) -> str:
    """تبدیل نام شخص به «نام + نام خانوادگی» بدون پسوند منطقه/شماره موبایل."""
    cleaned = _strip_region_affix(clean_name(raw_name))
    words = cleaned.split()
    if not words:
        return clean_name(raw_name)
    if resolver is not None:
        if dl_ref is not None:
            fn = resolver.full_name_by_dl.get(int(dl_ref))
            if fn:
                fn_words = set(fn.split())
                if fn_words & set(words) or len(words) <= 2:
                    return fn
        if len(words) >= 2:
            fn_tok = resolver.full_name_by_tokens.get(frozenset(words))
            if fn_tok:
                return fn_tok
    if len(words) == 1:
        return cleaned
    if words[0] not in _GIVEN_NAMES:
        if len(words) >= 3 and words[-2] in _COMPOUND_GIVEN_PREFIX and words[-1] in _GIVEN_NAMES:
            return " ".join([*words[-2:], *words[:-2]])
        if words[-1] in _GIVEN_NAMES or words[0].endswith(_SURNAME_SUFFIXES):
            return " ".join([words[-1], *words[:-1]])
    return cleaned


def mobile_in_name(raw: Any) -> str | None:
    m = re.search(r"(?:\+?98|0)?9\d{9}", re.sub(r"[\s-]", "", str(raw or "").translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))))
    return normalize_mobile(m.group(0)) if m else None


class _Blank(dict):
    def __missing__(self, key: str) -> str:
        return ""


def render(template: str, values: dict[str, Any]) -> str:
    try:
        return template.format_map(_Blank(values)).strip()
    except (ValueError, IndexError):
        # آکولاد نامتوازن در متن قالب؛ متن خام را بدون جایگذاری نمی‌فرستیم
        raise ValueError("متن قالب نامعتبر است: آکولادهای { } را بررسی کنید.")


class Source(Protocol):
    def customers(self) -> list[dict[str, Any]]: ...
    def positions(self) -> dict[int, dict[str, Any]]: ...
    def upcoming_cheques(self, days_ahead: int) -> list[dict[str, Any]]: ...
    def visitors(self) -> list[dict[str, Any]]: ...
    def customer_visitor(self) -> dict[int, int]: ...
    def branches(self) -> list[dict[str, Any]]: ...


class KaramadSource:
    """خواندن فقط-خواندنی از SQL Server کارآمد (همه کوئری‌ها با OPTION(MAXDOP 1))."""

    def __init__(self, engine=None):
        self._engine = engine

    @property
    def engine(self):
        if self._engine is None:
            from app.database.karamad_sqlserver import get_karamad_sqlserver_engine
            self._engine = get_karamad_sqlserver_engine()
        return self._engine

    def _rows(self, sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        from sqlalchemy import text
        with self.engine.connect().execution_options(isolation_level="READ UNCOMMITTED") as c:
            return [dict(r) for r in c.execute(text(sql), params or {}).mappings().all()]

    def customers(self) -> list[dict[str, Any]]:
        return self._rows("""
            SELECT cu.[ID] AS id, cu.[DLRef] AS dl_ref, cu.[Name] AS name, cu.[Code] AS code, cu.[Mobile] AS mobile,
                   cu.[BranchRef] AS branch_ref, b.[Name] AS branch
            FROM dbo.[tblCustomer] cu
            OUTER APPLY (SELECT TOP (1) x.[Name] FROM dbo.[tblBranch] x WHERE x.[ID] = cu.[BranchRef]) b
            WHERE cu.[DLRef] IS NOT NULL
            OPTION(MAXDOP 1)
        """)

    def positions(self) -> dict[int, dict[str, Any]]:
        from app.services.karamad_sales_network_service import ledger_positions
        return ledger_positions()

    def upcoming_cheques(self, days_ahead: int) -> list[dict[str, Any]]:
        from app.services.karamad_live_received_cheque_service import not_guarantee_cheque
        statuses = ", ".join(str(s) for s in OPEN_UPCOMING_STATUSES)
        return self._rows(f"""
            SELECT d.[inx] AS id, d.[Code] AS number, d.[DueDate] AS due_date, d.[Price] AS amount_rial,
                   d.[DLRef] AS dl_ref, d.[DL2Ref] AS dl2_ref, d.[DL3Ref] AS dl3_ref, d.[StatusRef] AS status_ref,
                   st.[Name] AS status, bk.[Name] AS bank
            FROM dbo.[tblChequeD] d
            OUTER APPLY (SELECT TOP (1) s.[Name] FROM dbo.[tblChequeDStatus] s WHERE s.[Code] = d.[StatusRef]) st
            OUTER APPLY (SELECT TOP (1) b.[Name] FROM dbo.[tblBankList] b WHERE b.[Code] = d.[BankIDRef]) bk
            WHERE d.[StatusRef] IN ({statuses}) AND {not_guarantee_cheque('d')}
              AND d.[DueDate] >= CAST(GETDATE() AS date)
              AND d.[DueDate] < DATEADD(day, :days, CAST(GETDATE() AS date))
            ORDER BY d.[DueDate], d.[inx]
            OPTION(MAXDOP 1)
        """, {"days": int(days_ahead) + 1})

    def visitors(self) -> list[dict[str, Any]]:
        return self._rows("""
            SELECT v.[ID] AS id, v.[Name] AS name, v.[Code] AS code, v.[Mobile] AS mobile,
                   v.[BranchRef] AS branch_ref, b.[Code] AS branch_code, b.[Name] AS branch,
                   v.[DLRef] AS dl_ref, v.[UserRef] AS user_ref,
                   CONCAT(CAST(b.[Code] AS varchar(20)), '-', CAST(v.[Code] AS varchar(20))) AS seller_key
            FROM dbo.[tblVisitor] v
            OUTER APPLY (SELECT TOP (1) x.[Code], x.[Name] FROM dbo.[tblBranch] x WHERE x.[ID] = v.[BranchRef]) b
            WHERE v.[Status] = 1
            OPTION(MAXDOP 1)
        """)

    def supervisors(self) -> list[dict[str, Any]]:
        return self._rows("""
            SELECT s.[ID] AS id, s.[Name] AS name, s.[Code] AS code, s.[Mobile] AS mobile,
                   s.[BranchRef] AS branch_ref, b.[Code] AS branch_code, b.[Name] AS branch,
                   s.[DLRef] AS dl_ref
            FROM dbo.[tblSupervisor] s
            OUTER APPLY (SELECT TOP (1) x.[Code], x.[Name] FROM dbo.[tblBranch] x WHERE x.[ID] = s.[BranchRef]) b
            WHERE s.[Status] = 1
            OPTION(MAXDOP 1)
        """)

    def user_phones(self) -> list[dict[str, Any]]:
        return self._rows("""
            SELECT [ID] AS id, [Name] AS name, [Mobile] AS mobile, [AttendanceEmployeeRef] AS emp_ref
            FROM dbo.[tblUser]
            WHERE [Status] = 1 AND ([Mobile] IS NOT NULL OR [AttendanceEmployeeRef] IS NOT NULL)
            OPTION(MAXDOP 1)
        """)

    def employee_phones(self) -> list[dict[str, Any]]:
        return self._rows("""
            SELECT [ID] AS id, [Code] AS code, [Name] AS name, [FirstName] AS first_name, [LastName] AS last_name,
                   [Mobile] AS mobile, [DLRef] AS dl_ref, [BranchRef] AS branch_ref, [LeaveDate] AS leave_date
            FROM dbo.[tblPR_Employee]
            OPTION(MAXDOP 1)
        """)

    def customer_visitor(self) -> dict[int, int]:
        rows = self._rows("""
            SELECT cu.[DLRef] AS dl_ref, last.[VisitorRef] AS visitor_id FROM dbo.[tblCustomer] cu
            CROSS APPLY (SELECT TOP (1) f.[VisitorRef] FROM dbo.[tblFactorF] f WHERE f.[CustomerRef] = cu.[ID]
                         ORDER BY f.[DateE] DESC) last
            WHERE cu.[DLRef] IS NOT NULL AND last.[VisitorRef] IS NOT NULL
            OPTION(MAXDOP 1)
        """)
        return {int(r["dl_ref"]): int(r["visitor_id"]) for r in rows}

    def branches(self) -> list[dict[str, Any]]:
        return self._rows("SELECT [ID] AS id, [Code] AS code, [Name] AS name FROM dbo.[tblBranch] ORDER BY [ID] OPTION(MAXDOP 1)")


# ---------------------------------------------------------------------------
def _branch_ok(branch_ref: Any, branch_ids: list[Any]) -> bool:
    return not branch_ids or str(branch_ref) in {str(b) for b in branch_ids}


def _cheques_by_customer(cheques: list[dict[str, Any]], customer_dls: set[int]) -> dict[int, list[dict[str, Any]]]:
    out: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for ch in cheques:
        dl = next((int(d) for d in (ch.get("dl_ref"), ch.get("dl2_ref"), ch.get("dl3_ref")) if d and int(d) in customer_dls), None)
        if dl is not None:
            out[dl].append(ch)
    return out


def _cheque_line(ch: dict[str, Any]) -> str:
    bank = f" ({ch['bank']})" if ch.get("bank") else ""
    return f"• چک {fa_text(ch.get('number'))} — سررسید {fa_text(format_jalali_date(ch.get('due_date')))} — {toman(ch.get('amount_rial') or 0)} تومان{bank}"


def _unique_mobile_map(entries: list[tuple[Any, str | None, bool]]) -> dict[Any, str]:
    """نقشه کلید به موبایل فقط وقتی که برای یک کلید دقیقاً یک شماره یکتا وجود داشته باشد (در اولویت‌بندی، افراد فعال مقدم‌اند)."""
    active: dict[Any, set[str]] = defaultdict(set)
    all_m: dict[Any, set[str]] = defaultdict(set)
    for key, phone, is_active in entries:
        if key is None or key == "" or not phone:
            continue
        all_m[key].add(phone)
        if is_active:
            active[key].add(phone)
    out: dict[Any, str] = {}
    for key, phones in all_m.items():
        act = active.get(key)
        if act and len(act) == 1:
            out[key] = next(iter(act))
        elif not act and len(phones) == 1:
            out[key] = next(iter(phones))
    return out


class PhoneResolver:
    """بازیابی چندمنبعی و غیرمبهم شماره موبایل برای ویزیتور و سرپرست."""

    def __init__(self, source: Any):
        users = source.user_phones() if hasattr(source, "user_phones") else []
        emps = source.employee_phones() if hasattr(source, "employee_phones") else []

        self.user_by_id: dict[int, str] = {}
        self.user_emp_ref: dict[int, int] = {}
        user_name_entries: list[tuple[str, str | None, bool]] = []
        user_emp_entries: list[tuple[str, int]] = []
        for u in users:
            uid = u.get("id")
            mob = normalize_mobile(u.get("mobile"))
            if uid is not None:
                if mob:
                    self.user_by_id[int(uid)] = mob
                if u.get("emp_ref") is not None:
                    self.user_emp_ref[int(uid)] = int(u["emp_ref"])
            pname = _pname(u.get("name"))
            if pname:
                if mob:
                    user_name_entries.append((pname, mob, True))
                if u.get("emp_ref") is not None:
                    user_emp_entries.append((pname, int(u["emp_ref"])))
        self.user_by_name = _unique_mobile_map(user_name_entries)
        emp_ref_by_uname: dict[str, set[int]] = defaultdict(set)
        for pname, eid in user_emp_entries:
            emp_ref_by_uname[pname].add(eid)
        self.unique_emp_ref_by_uname = {k: next(iter(v)) for k, v in emp_ref_by_uname.items() if len(v) == 1}

        emp_id_entries: list[tuple[int, str | None, bool]] = []
        emp_dl_entries: list[tuple[int, str | None, bool]] = []
        emp_name_entries: list[tuple[str, str | None, bool]] = []
        emp_fullname_dl_entries: list[tuple[int, str | None, bool]] = []
        emp_fullname_tok_entries: list[tuple[frozenset[str], str | None, bool]] = []
        for e in emps:
            is_act = e.get("leave_date") is None
            fn = clean_name(e.get("first_name")) if e.get("first_name") else ""
            ln = clean_name(e.get("last_name")) if e.get("last_name") else ""
            if fn and ln:
                full = f"{fn} {ln}"
                if e.get("dl_ref") is not None:
                    emp_fullname_dl_entries.append((int(e["dl_ref"]), full, is_act))
                toks = frozenset(_pname(full).split())
                if len(toks) >= 2:
                    emp_fullname_tok_entries.append((toks, full, is_act))
            mob = normalize_mobile(e.get("mobile"))
            if not mob:
                continue
            if e.get("id") is not None:
                emp_id_entries.append((int(e["id"]), mob, is_act))
            if e.get("dl_ref") is not None:
                emp_dl_entries.append((int(e["dl_ref"]), mob, is_act))
            for cand in {
                _pname(e.get("name")),
                _pname(f"{e.get('first_name') or ''} {e.get('last_name') or ''}"),
                _pname(f"{e.get('last_name') or ''} {e.get('first_name') or ''}"),
            }:
                if cand and len(cand) >= 4:
                    emp_name_entries.append((cand, mob, is_act))
        self.emp_by_id = _unique_mobile_map(emp_id_entries)
        self.emp_by_dl = _unique_mobile_map(emp_dl_entries)
        self.emp_by_name = _unique_mobile_map(emp_name_entries)
        self.full_name_by_dl = _unique_mobile_map(emp_fullname_dl_entries)
        self.full_name_by_tokens = _unique_mobile_map(emp_fullname_tok_entries)

    def resolve(
        self,
        kind: str,
        ref: Any,
        *,
        branch: str | None = None,
        raw_name: Any = None,
        raw_mobile: Any = None,
        dl_ref: Any = None,
        user_ref: Any = None,
        overrides: dict[tuple[str, str], dict[str, Any]] | None = None,
    ) -> tuple[str | None, bool, str]:
        """خروجی: (شماره_نرمال‌شده | None, آیا_لغو_ارسال_شده, منبع_شماره)."""
        ov_map = overrides or {}
        pname = _pname(raw_name)
        ov = ov_map.get((kind, str(ref))) if ref is not None else None
        if ov is None and branch and pname:
            ov = ov_map.get((kind, f"by_name:{_bkey(branch)}:{pname}"))
        if ov and ov.get("opted_out"):
            return None, True, "opted_out"
        if ov and ov.get("phone"):
            p = normalize_mobile(ov["phone"])
            if p:
                return p, False, "recipients_db"

        p = normalize_mobile(raw_mobile)
        if p:
            return p, False, "karamad_mobile"

        p = mobile_in_name(raw_name)
        if p:
            return p, False, "name_mobile"

        if user_ref is not None and int(user_ref) in self.user_by_id:
            return self.user_by_id[int(user_ref)], False, "tblUser_ref"
        if pname and pname in self.user_by_name:
            return self.user_by_name[pname], False, "tblUser_name"

        if dl_ref is not None and int(dl_ref) in self.emp_by_dl:
            return self.emp_by_dl[int(dl_ref)], False, "tblPR_Employee_dl"
        if user_ref is not None:
            eid = self.user_emp_ref.get(int(user_ref))
            if eid is not None and eid in self.emp_by_id:
                return self.emp_by_id[eid], False, "tblPR_Employee_user_att"
        if pname and pname in self.unique_emp_ref_by_uname:
            eid = self.unique_emp_ref_by_uname[pname]
            if eid in self.emp_by_id:
                return self.emp_by_id[eid], False, "tblPR_Employee_user_name"
        if pname and pname in self.emp_by_name:
            return self.emp_by_name[pname], False, "tblPR_Employee_name"

        return None, False, "missing"


def _format_target_summary(kind: str, row: dict[str, Any], fallback_branch_row: dict[str, Any] | None = None) -> str:
    if kind == "hybrid_report":
        bt = row.get("branch_target_rial")
        bp = row.get("branch_progress")
        ba = row.get("branch_ach")
        br = row.get("branch_remaining")
        if bt:
            return (
                f"تارگت ماه شعبه: {rial_str(bt)} ریال | "
                f"پیشرفت کل: {pct_str(bp)} (تحقق تا امروز: {pct_str(ba)}) | "
                f"مانده: {rial_str(br or 0)} ریال"
            )
        return f"تحقق شعبه: {pct_str(ba)}" if ba is not None else "تارگت ماه شعبه: ثبت نشده"

    tr = row.get("target_rial")
    tp = row.get("target_progress")
    ta = row.get("target_ach")
    trem = row.get("target_remaining")
    label = "تارگت ماه" if kind == "visitor_report" else "تارگت ماه سرپرست"
    if tr:
        return (
            f"{label}: {rial_str(tr)} ریال | "
            f"پیشرفت کل: {pct_str(tp)} (تحقق تا امروز: {pct_str(ta)}) | "
            f"مانده: {rial_str(trem or 0)} ریال"
        )
    src_b = row if row.get("branch_target_rial") else (fallback_branch_row or {})
    bt = src_b.get("branch_target_rial")
    if bt:
        return (
            f"تارگت فردی ثبت نشده — تارگت ماه شعبه: {rial_str(bt)} ریال | "
            f"پیشرفت کل: {pct_str(src_b.get('branch_progress'))} "
            f"(تحقق تا امروز: {pct_str(src_b.get('branch_ach'))}) | "
            f"مانده شعبه: {rial_str(src_b.get('branch_remaining') or 0)} ریال"
        )
    return "تارگت ماه: ثبت نشده"


def _match_karamad_person(
    rows: list[dict[str, Any]],
    *,
    seller_key: str | None = None,
    branch: str | None = None,
    label: str | None = None,
) -> dict[str, Any] | None:
    if seller_key:
        for r in rows:
            if str(r.get("seller_key") or "") == str(seller_key):
                return r
    b = _bkey(branch)
    p = _pname(label)
    if not p:
        return None
    if b:
        exact = [r for r in rows if _bkey(r.get("branch")) == b and _pname(r.get("name")) == p]
        if len(exact) == 1:
            return exact[0]
        fuzzy = [r for r in rows if _bkey(r.get("branch")) == b and (p in _pname(r.get("name")) or _pname(r.get("name")) in p)]
        if len(fuzzy) == 1:
            return fuzzy[0]
    global_exact = [r for r in rows if _pname(r.get("name")) == p]
    if len(global_exact) == 1:
        return global_exact[0]
    return None


class Composer:
    def __init__(
        self,
        source: Source | None = None,
        today: date | None = None,
        excel_loader: Callable[..., dict[str, Any]] | None = None,
        excel_builder: Callable[..., tuple[bytes, str]] | None = None,
    ):
        self.source = source or KaramadSource()
        self.today = today or date.today()
        self.today_jalali = format_jalali_date(self.today) or self.today.isoformat()
        self._excel_loader = excel_loader
        self._excel_builder = excel_builder

    def _jalali_range(self) -> tuple[str, str]:
        jt = jdatetime.date.fromgregorian(date=self.today)
        return f"{jt.year}/{jt.month:02d}/01", jt.strftime("%Y/%m/%d")

    def _get_excel_fns(self) -> tuple[Callable[..., dict[str, Any]], Callable[..., tuple[bytes, str]]]:
        if self._excel_loader is not None and self._excel_builder is not None:
            return self._excel_loader, self._excel_builder
        from app.services import excel_reports_service
        return (
            self._excel_loader or excel_reports_service.load,
            self._excel_builder or excel_reports_service.build,
        )

    def _resolve(self, kind: str, ref: Any, raw_mobile: Any, overrides: dict, raw_name: Any = None) -> tuple[str | None, bool]:
        ov = overrides.get((kind, str(ref)))
        if ov and ov.get("opted_out"):
            return None, True
        phone = normalize_mobile(ov.get("phone")) if ov and ov.get("phone") else None
        return phone or normalize_mobile(raw_mobile) or mobile_in_name(raw_name), False

    def compose(self, rule: dict[str, Any], *, dedupe_suffix: str = "") -> dict[str, Any]:
        kind = rule["kind"]
        fn = {
            "customer_debt": self._customer_debt,
            "customer_cheques": self._customer_cheques,
            "visitor_report": self._visitor_report,
            "supervisor_report": self._supervisor_report,
            "hybrid_report": self._hybrid_report,
        }[kind]
        stats: dict[str, Any] = {
            "candidates": 0,
            "ready": 0,
            "no_phone": 0,
            "opted_out": 0,
            "no_phone_names": [],
            "phone_sources": {},
        }
        items = fn(rule, rule.get("params") or {}, stats)
        for it in items:
            it["rule_id"] = rule.get("id")
            it["kind"] = kind
            it["dedupe_key"] = f"{rule.get('id')}:{it['recipient_kind']}:{it['recipient_ref']}:{self.today.isoformat()}{dedupe_suffix}"
        stats["ready"] = len(items)
        stats["no_phone_names"] = stats["no_phone_names"][:50]
        return {"items": items, "stats": stats}

    def _skip(self, stats: dict[str, Any], name: str, opted_out: bool) -> None:
        if opted_out:
            stats["opted_out"] += 1
        else:
            stats["no_phone"] += 1
            stats["no_phone_names"].append(name)

    def _track_source(self, stats: dict[str, Any], src: str) -> None:
        counts = stats["phone_sources"]
        counts[src] = counts.get(src, 0) + 1

    def _effective_display_name(
        self,
        overrides: dict[tuple[str, str], dict[str, Any]],
        kind: str,
        ref: Any,
        branch: str,
        raw_name: Any,
        fallback: str,
    ) -> str:
        pname = _pname(raw_name)
        ov = overrides.get((kind, str(ref))) if ref is not None else None
        if ov is None and branch and pname:
            ov = overrides.get((kind, f"by_name:{_bkey(branch)}:{pname}"))
        if ov and ov.get("name") and "نام تاییدشده" in str(ov.get("note") or ""):
            return str(ov["name"]).strip()
        return fallback

    def _allowed_branch_names(self, branch_ids: list[Any]) -> set[str] | None:
        if not branch_ids:
            return None
        wanted = {str(b) for b in branch_ids}
        return {_bkey(b.get("name")) for b in self.source.branches() if str(b.get("id")) in wanted or str(b.get("code")) in wanted}

    # ---- بدهی مشتری ----
    def _customer_debt(self, rule, params, stats) -> list[dict[str, Any]]:
        min_rial = float(params.get("min_debt_toman") or 0) * 10
        branch_ids = params.get("branch_ids") or []
        positions = self.source.positions()
        overrides = store.recipient_overrides("customer")
        items = []
        for cu in self.source.customers():
            if not _branch_ok(cu.get("branch_ref"), branch_ids):
                continue
            debt = float((positions.get(int(cu["dl_ref"])) or {}).get("balance_rial") or 0)
            if debt <= 0 or debt < min_rial:
                continue
            stats["candidates"] += 1
            phone, opted = self._resolve("customer", cu["dl_ref"], cu.get("mobile"), overrides, cu.get("name"))
            if not phone:
                self._skip(stats, cu.get("name") or "", opted)
                continue
            items.append({
                "recipient_kind": "customer", "recipient_ref": cu["dl_ref"], "recipient_name": clean_name(cu.get("name")),
                "branch": cu.get("branch"), "phone": phone, "amount_rial": debt,
                "message": render(rule["template"], {"name": clean_name(cu.get("name")), "code": cu.get("code"), "debt": toman(debt),
                                                     "date": fa_text(self.today_jalali), "branch": cu.get("branch")}),
            })
        return items

    # ---- چک‌های پیش‌رو مشتری ----
    def _customer_cheques(self, rule, params, stats) -> list[dict[str, Any]]:
        days = max(0, int(params.get("days_ahead") or 3))
        branch_ids = params.get("branch_ids") or []
        customers = {int(c["dl_ref"]): c for c in self.source.customers()}
        by_customer = _cheques_by_customer(self.source.upcoming_cheques(days), set(customers))
        overrides = store.recipient_overrides("customer")
        items = []
        for dl, cheques in by_customer.items():
            cu = customers[dl]
            if not _branch_ok(cu.get("branch_ref"), branch_ids):
                continue
            stats["candidates"] += 1
            phone, opted = self._resolve("customer", dl, cu.get("mobile"), overrides, cu.get("name"))
            if not phone:
                self._skip(stats, cu.get("name") or "", opted)
                continue
            total = sum(float(c.get("amount_rial") or 0) for c in cheques)
            items.append({
                "recipient_kind": "customer", "recipient_ref": dl, "recipient_name": clean_name(cu.get("name")),
                "branch": cu.get("branch"), "phone": phone, "amount_rial": total,
                "message": render(rule["template"], {
                    "name": clean_name(cu.get("name")), "code": cu.get("code"), "days": fa_num(days), "count": fa_num(len(cheques)),
                    "cheques": "\n".join(_cheque_line(c) for c in cheques), "total": toman(total),
                    "date": fa_text(self.today_jalali), "branch": cu.get("branch")}),
            })
        return items

    # ---- گزارش کامل اکسل ویزیتورهای هیبرید (/reports -> visitors) ----
    def _visitor_report(self, rule, params, stats) -> list[dict[str, Any]]:
        upcoming_days = max(0, int(params.get("upcoming_days") or params.get("days_ahead") or settings.whatsapp_upcoming_cheque_days))
        hybrid_only = params.get("hybrid_only", True)
        attach = params.get("attach_excel", True)
        allowed_branches = self._allowed_branch_names(params.get("branch_ids") or [])
        date_from, date_to = self._jalali_range()
        load_fn, build_fn = self._get_excel_fns()
        data = load_fn(date_from, date_to, upcoming_days=upcoming_days)
        people = data["people"]
        k_visitors = self.source.visitors()
        overrides = store.recipient_overrides("visitor")
        resolver = PhoneResolver(self.source)

        pool = list(people.get("sellers") or []) + list(people.get("listed_idle") or [])
        seen_keys: set[str] = set()
        items = []
        for v in pool:
            if v.get("inactive"):
                continue
            branch = v.get("branch") or ""
            if hybrid_only and "هیبرید" not in _norm(branch):
                continue
            if allowed_branches is not None and _bkey(branch) not in allowed_branches:
                continue
            vkey = str(v.get("key") or "")
            if vkey in seen_keys:
                continue
            seen_keys.add(vkey)

            label = str(v.get("label") or vkey)
            kv = _match_karamad_person(k_visitors, seller_key=vkey if not v.get("listed_only") else None, branch=branch, label=label)
            ref = str(kv["id"]) if kv and kv.get("id") is not None else vkey
            stats["candidates"] += 1
            phone, opted, src = resolver.resolve(
                "visitor",
                ref,
                branch=branch,
                raw_name=kv.get("name") if kv else label,
                raw_mobile=kv.get("mobile") if kv else None,
                dl_ref=kv.get("dl_ref") if kv else None,
                user_ref=kv.get("user_ref") if kv else None,
                overrides=overrides,
            )
            if not phone:
                self._skip(stats, clean_name(label), opted)
                continue
            self._track_source(stats, src)
            net = float(v.get("net") or 0)
            ar = float(v.get("ar_rial") or 0)
            ret_cnt = int(v.get("ret_cheque_count") or 0)
            ret_rial = float(v.get("ret_cheque_rial") or 0)
            up_cnt = int(v.get("up_cheque_count") or 0)
            up_rial = float(v.get("up_cheque_rial") or 0)
            computed_name = format_person_name(label, dl_ref=kv.get("dl_ref") if kv else None, resolver=resolver)
            display_name = self._effective_display_name(overrides, "visitor", ref, branch, label, computed_name)
            item: dict[str, Any] = {
                "recipient_kind": "visitor",
                "recipient_ref": ref,
                "recipient_name": display_name,
                "branch": branch,
                "phone": phone,
                "amount_rial": net,
                "phone_source": src,
                "message": render(rule["template"], {
                    "name": display_name,
                    "branch": branch,
                    "date": fa_text(self.today_jalali),
                    "date_from": fa_text(date_from),
                    "date_to": fa_text(date_to),
                    "days": fa_num(upcoming_days),
                    "net": rial_str(net),
                    "gross": rial_str(v.get("gross") or 0),
                    "target_summary": _format_target_summary("visitor_report", v),
                    "target_rial": rial_str(v.get("target_rial") or 0) if v.get("target_rial") else "—",
                    "target_day": rial_str(v.get("target_day") or 0) if v.get("target_day") else "—",
                    "target_progress": pct_str(v.get("target_progress")),
                    "target_ach": pct_str(v.get("target_ach")),
                    "target_remaining": rial_str(v.get("target_remaining") or 0) if v.get("target_remaining") is not None else "—",
                    "branch_ach": pct_str(v.get("branch_ach")),
                    "branch_target_rial": rial_str(v.get("branch_target_rial") or 0) if v.get("branch_target_rial") else "—",
                    "branch_progress": pct_str(v.get("branch_progress")),
                    "branch_remaining": rial_str(v.get("branch_remaining") or 0) if v.get("branch_remaining") is not None else "—",
                    "ar": rial_str(ar),
                    "debt": rial_str(ar),
                    "debtor_count": fa_num(v.get("debtors") or 0),
                    "ret_cheque_count": fa_num(ret_cnt),
                    "ret_cheque_rial": rial_str(ret_rial),
                    "up_cheque_count": fa_num(up_cnt),
                    "up_cheque_rial": rial_str(up_rial),
                    "cheque_count": fa_num(up_cnt),
                    "cheque_total": rial_str(up_rial),
                }),
            }
            if attach:
                xl_bytes, xl_name = build_fn(
                    "visitors",
                    date_from,
                    date_to,
                    branch=branch or None,
                    visitor=label,
                    upcoming_days=upcoming_days,
                    data=data,
                )
                safe_ref = re.sub(r"[^A-Za-z0-9_-]", "_", ref)
                path = store.files_dir() / f"visitor_{safe_ref}_{self.today.isoformat()}_{rule.get('id')}.xlsx"
                path.write_bytes(xl_bytes)
                item.update(file_path=str(path), file_name=xl_name.replace(" ", "-"))
            items.append(item)
        return items

    # ---- گزارش کامل اکسل سرپرستان هیبرید (/reports -> supervisors) ----
    def _supervisor_report(self, rule, params, stats) -> list[dict[str, Any]]:
        from app.services.excel_reports_service import _apply_supervisor_targets, _enrich_branch_target, _sum_visitors

        upcoming_days = max(0, int(params.get("upcoming_days") or params.get("days_ahead") or settings.whatsapp_upcoming_cheque_days))
        hybrid_only = params.get("hybrid_only", True)
        attach = params.get("attach_excel", True)
        allowed_branches = self._allowed_branch_names(params.get("branch_ids") or [])
        date_from, date_to = self._jalali_range()
        load_fn, build_fn = self._get_excel_fns()
        data = load_fn(date_from, date_to, upcoming_days=upcoming_days)
        people = data["people"]
        k_sups = self.source.supervisors() if hasattr(self.source, "supervisors") else []
        overrides = store.recipient_overrides("supervisor")
        resolver = PhoneResolver(self.source)
        branches_by_key = {_bkey(b.get("label") or b.get("key")): dict(b) for b in people.get("branches") or []}

        team: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for v in list(people.get("sellers") or []) + list(people.get("listed_idle") or []) + list(people.get("idle") or []):
            team[_norm(v.get("supervisor"))].append(v)

        seen_sups: set[str] = set()
        items = []
        for s_raw in people.get("supervisors") or []:
            if s_raw.get("inactive"):
                continue
            branch = s_raw.get("branch") or ""
            if hybrid_only and "هیبرید" not in _norm(branch):
                continue
            if allowed_branches is not None and _bkey(branch) not in allowed_branches:
                continue
            label = str(s_raw.get("label") or s_raw.get("key") or "")
            snorm = _norm(label)
            if not snorm or snorm in seen_sups:
                continue
            seen_sups.add(snorm)

            s = _apply_supervisor_targets(dict(s_raw), team.get(snorm, []))
            ks = _match_karamad_person(k_sups, branch=branch, label=label)
            ref = str(ks["id"]) if ks and ks.get("id") is not None else label
            stats["candidates"] += 1
            phone, opted, src = resolver.resolve(
                "supervisor",
                ref,
                branch=branch,
                raw_name=ks.get("name") if ks else label,
                raw_mobile=ks.get("mobile") if ks else None,
                dl_ref=ks.get("dl_ref") if ks else None,
                overrides=overrides,
            )
            if not phone:
                self._skip(stats, clean_name(label), opted)
                continue
            self._track_source(stats, src)
            net = float(s.get("net") or 0)
            ar = float(s.get("ar_rial") or 0)
            ret_cnt = int(s.get("ret_cheque_count") or 0)
            ret_rial = float(s.get("ret_cheque_rial") or 0)
            up_cnt = int(s.get("up_cheque_count") or 0)
            up_rial = float(s.get("up_cheque_rial") or 0)
            computed_name = format_person_name(label, dl_ref=ks.get("dl_ref") if ks else None, resolver=resolver)
            display_name = self._effective_display_name(overrides, "supervisor", ref, branch, label, computed_name)
            b_fb = branches_by_key.get(_bkey(branch))
            item: dict[str, Any] = {
                "recipient_kind": "supervisor",
                "recipient_ref": ref,
                "recipient_name": display_name,
                "branch": branch,
                "phone": phone,
                "amount_rial": net,
                "phone_source": src,
                "message": render(rule["template"], {
                    "name": display_name,
                    "branch": branch,
                    "date": fa_text(self.today_jalali),
                    "date_from": fa_text(date_from),
                    "date_to": fa_text(date_to),
                    "days": fa_num(upcoming_days),
                    "net": rial_str(net),
                    "gross": rial_str(s.get("gross") or 0),
                    "target_summary": _format_target_summary("supervisor_report", s, b_fb),
                    "target_rial": rial_str(s.get("target_rial") or 0) if s.get("target_rial") else "—",
                    "target_day": rial_str(s.get("target_day") or 0) if s.get("target_day") else "—",
                    "target_progress": pct_str(s.get("target_progress")),
                    "target_ach": pct_str(s.get("target_ach")),
                    "target_remaining": rial_str(s.get("target_remaining") or 0) if s.get("target_remaining") is not None else "—",
                    "branch_ach": pct_str(s.get("branch_ach")),
                    "branch_target_rial": rial_str(s.get("branch_target_rial") or 0) if s.get("branch_target_rial") else "—",
                    "branch_progress": pct_str(s.get("branch_progress")),
                    "branch_remaining": rial_str(s.get("branch_remaining") or 0) if s.get("branch_remaining") is not None else "—",
                    "ar": rial_str(ar),
                    "ret_cheque_count": fa_num(ret_cnt),
                    "ret_cheque_rial": rial_str(ret_rial),
                    "up_cheque_count": fa_num(up_cnt),
                    "up_cheque_rial": rial_str(up_rial),
                }),
            }
            if attach:
                xl_bytes, xl_name = build_fn(
                    "supervisors",
                    date_from,
                    date_to,
                    supervisor=label,
                    upcoming_days=upcoming_days,
                    data=data,
                )
                safe_ref = re.sub(r"[^A-Za-z0-9_-]", "_", ref)
                path = store.files_dir() / f"supervisor_{safe_ref}_{self.today.isoformat()}_{rule.get('id')}.xlsx"
                path.write_bytes(xl_bytes)
                item.update(file_path=str(path), file_name=xl_name.replace(" ", "-"))
            items.append(item)

        # سرپرست کل شعبه (مثل سرپرست کل تهران با کلید branch_all:<branch_id>)
        k_branches = self.source.branches()
        for (_, k_ref), ov in overrides.items():
            if not k_ref.startswith("branch_all:") or ov.get("opted_out"):
                continue
            bid = k_ref.split(":", 1)[1]
            kb = next((b for b in k_branches if str(b.get("id")) == bid or str(b.get("code")) == bid), None)
            if not kb:
                continue
            b_label = str(kb.get("name") or "")
            if hybrid_only and "هیبرید" not in _norm(b_label):
                continue
            if allowed_branches is not None and _bkey(b_label) not in allowed_branches:
                continue
            phone = normalize_mobile(ov.get("phone"))
            stats["candidates"] += 1
            if not phone:
                self._skip(stats, clean_name(ov.get("name") or b_label), False)
                continue
            self._track_source(stats, "recipients_db")
            crew_b = [v for v in list(people.get("sellers") or []) + list(people.get("listed_idle") or []) + list(people.get("idle") or [])
                      if _bkey(v.get("branch")) == _bkey(b_label)]
            tot_b = _sum_visitors(crew_b)
            b_row = dict(branches_by_key.get(_bkey(b_label)) or {})
            if b_row:
                _enrich_branch_target(b_row, fallback_gross=b_row.get("gross"))
                tot_b.update({
                    "branch_ach": b_row.get("branch_ach"),
                    "branch_target_rial": b_row.get("branch_target_rial"),
                    "branch_progress": b_row.get("branch_progress"),
                    "branch_remaining": b_row.get("branch_remaining"),
                })
                if not tot_b.get("target_rial") and b_row.get("branch_target_rial"):
                    tot_b.update({
                        "target_rial": b_row.get("branch_target_rial"),
                        "target_day": b_row.get("branch_target_day"),
                        "target_progress": b_row.get("branch_progress"),
                        "target_ach": b_row.get("branch_ach"),
                        "target_remaining": b_row.get("branch_remaining"),
                    })
            net_b = sum(float(v.get("net") or 0) for v in crew_b)
            gross_b = sum(float(v.get("gross") or 0) for v in crew_b)
            display_name = str(ov.get("name") or b_label).strip()
            item = {
                "recipient_kind": "supervisor",
                "recipient_ref": k_ref,
                "recipient_name": display_name,
                "branch": b_label,
                "phone": phone,
                "amount_rial": net_b,
                "phone_source": "recipients_db",
                "message": render(rule["template"], {
                    "name": display_name,
                    "branch": b_label,
                    "date": fa_text(self.today_jalali),
                    "date_from": fa_text(date_from),
                    "date_to": fa_text(date_to),
                    "days": fa_num(upcoming_days),
                    "net": rial_str(net_b),
                    "gross": rial_str(gross_b),
                    "target_summary": _format_target_summary("supervisor_report", tot_b, b_row),
                    "target_rial": rial_str(tot_b.get("target_rial") or 0) if tot_b.get("target_rial") else "—",
                    "target_day": rial_str(tot_b.get("target_day") or 0) if tot_b.get("target_day") else "—",
                    "target_progress": pct_str(tot_b.get("target_progress")),
                    "target_ach": pct_str(tot_b.get("target_ach")),
                    "target_remaining": rial_str(tot_b.get("target_remaining") or 0) if tot_b.get("target_remaining") is not None else "—",
                    "branch_ach": pct_str(tot_b.get("branch_ach")),
                    "branch_target_rial": rial_str(tot_b.get("branch_target_rial") or 0) if tot_b.get("branch_target_rial") else "—",
                    "branch_progress": pct_str(tot_b.get("branch_progress")),
                    "branch_remaining": rial_str(tot_b.get("branch_remaining") or 0) if tot_b.get("branch_remaining") is not None else "—",
                    "ar": rial_str(tot_b.get("ar_rial") or 0),
                    "ret_cheque_count": fa_num(tot_b.get("ret_cheque_count") or 0),
                    "ret_cheque_rial": rial_str(tot_b.get("ret_cheque_rial") or 0),
                    "up_cheque_count": fa_num(tot_b.get("up_cheque_count") or 0),
                    "up_cheque_rial": rial_str(tot_b.get("up_cheque_rial") or 0),
                }),
            }
            if attach:
                xl_bytes, xl_name = build_fn(
                    "supervisors",
                    date_from,
                    date_to,
                    branch=b_label,
                    upcoming_days=upcoming_days,
                    data=data,
                )
                safe_ref = re.sub(r"[^A-Za-z0-9_-]", "_", k_ref)
                path = store.files_dir() / f"supervisor_{safe_ref}_{self.today.isoformat()}_{rule.get('id')}.xlsx"
                path.write_bytes(xl_bytes)
                item.update(file_path=str(path), file_name=xl_name.replace(" ", "-"))
            items.append(item)
        return items

    # ---- گزارش کامل اکسل هیبرید من‌ها (/reports -> hybrids) ----
    def _hybrid_report(self, rule, params, stats) -> list[dict[str, Any]]:
        from app.services.excel_reports_service import _enrich_branch_target, _sum_visitors

        upcoming_days = max(0, int(params.get("upcoming_days") or params.get("days_ahead") or settings.whatsapp_upcoming_cheque_days))
        attach = params.get("attach_excel", True)
        allowed_branches = self._allowed_branch_names(params.get("branch_ids") or [])
        date_from, date_to = self._jalali_range()
        load_fn, build_fn = self._get_excel_fns()
        data = load_fn(date_from, date_to, upcoming_days=upcoming_days)
        people = data["people"]
        k_branches = self.source.branches()
        branch_id_by_key = {_bkey(b.get("name")): str(b.get("id")) for b in k_branches if b.get("id") is not None}
        overrides = store.recipient_overrides("hybrid")

        crew_by_bkey: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for v in list(people.get("sellers") or []) + list(people.get("listed_idle") or []):
            crew_by_bkey[_bkey(v.get("branch"))].append(v)

        seen_branches: set[str] = set()
        items = []
        for b_raw in people.get("branches") or []:
            branch = str(b_raw.get("label") or b_raw.get("key") or "")
            bkey = _bkey(branch)
            if "هیبرید" not in _norm(branch) or bkey in seen_branches:
                continue
            seen_branches.add(bkey)
            if allowed_branches is not None and bkey not in allowed_branches:
                continue
            ref = branch_id_by_key.get(bkey, bkey)
            ov = overrides.get(("hybrid", ref)) or overrides.get(("hybrid", f"by_branch:{bkey}"))
            if not ov:
                continue
            stats["candidates"] += 1
            if ov.get("opted_out"):
                self._skip(stats, clean_name(ov.get("name") or branch), True)
                continue
            phone = normalize_mobile(ov.get("phone"))
            if not phone:
                self._skip(stats, clean_name(ov.get("name") or branch), False)
                continue
            self._track_source(stats, "recipients_db")

            b_info = dict(b_raw)
            _enrich_branch_target(b_info, fallback_gross=b_info.get("gross"))
            crew = crew_by_bkey.get(bkey, [])
            tot = _sum_visitors(crew)
            net = float(b_info.get("net") or 0)
            debt = ((data.get("branch_debt") or {}).get(_norm(branch)) or {}).get("debt") or {}
            ar = float(debt["open_account_receivable_rial"]) if debt.get("open_account_receivable_rial") is not None else float(tot.get("ar_rial") or 0)
            ret_cnt = int(tot.get("ret_cheque_count") or 0)
            ret_rial = float(tot.get("ret_cheque_rial") or 0)
            up_cnt = int(tot.get("up_cheque_count") or 0)
            up_rial = float(tot.get("up_cheque_rial") or 0)
            display_name = str(ov.get("name") or branch).strip()
            item: dict[str, Any] = {
                "recipient_kind": "hybrid",
                "recipient_ref": ref,
                "recipient_name": display_name,
                "branch": branch,
                "phone": phone,
                "amount_rial": net,
                "phone_source": "recipients_db",
                "message": render(rule["template"], {
                    "name": display_name,
                    "branch": branch,
                    "date": fa_text(self.today_jalali),
                    "date_from": fa_text(date_from),
                    "date_to": fa_text(date_to),
                    "days": fa_num(upcoming_days),
                    "net": rial_str(net),
                    "gross": rial_str(b_info.get("gross") or 0),
                    "target_summary": _format_target_summary("hybrid_report", b_info),
                    "branch_ach": pct_str(b_info.get("branch_ach")),
                    "branch_target_rial": rial_str(b_info.get("branch_target_rial") or 0) if b_info.get("branch_target_rial") else "—",
                    "branch_progress": pct_str(b_info.get("branch_progress")),
                    "branch_remaining": rial_str(b_info.get("branch_remaining") or 0) if b_info.get("branch_remaining") is not None else "—",
                    "ar": rial_str(ar),
                    "ret_cheque_count": fa_num(ret_cnt),
                    "ret_cheque_rial": rial_str(ret_rial),
                    "up_cheque_count": fa_num(up_cnt),
                    "up_cheque_rial": rial_str(up_rial),
                }),
            }
            if attach:
                xl_bytes, xl_name = build_fn(
                    "hybrids",
                    date_from,
                    date_to,
                    branch=branch,
                    upcoming_days=upcoming_days,
                    data=data,
                )
                safe_ref = re.sub(r"[^A-Za-z0-9_-]", "_", ref)
                path = store.files_dir() / f"hybrid_{safe_ref}_{self.today.isoformat()}_{rule.get('id')}.xlsx"
                path.write_bytes(xl_bytes)
                item.update(file_path=str(path), file_name=xl_name.replace(" ", "-"))
            items.append(item)
        return items
