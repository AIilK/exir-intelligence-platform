"""گزارش زنده پیش‌پرداخت تامین‌کنندگان راهکاران (فقط خواندنی).

۱) «تامین‌کنندگان داخلی (۵۱۱۰۰۲)»: مانده بدهکار معین ۵۱۱۰۰۲ (حساب‌های پرداختنی تجاری کوتاه‌مدت)
   به تفکیک تامین‌کننده، همراه با پرداخت‌های نقدی/بانکی، چک‌های پرداختی (کل و در جریان)،
   شماره پیش‌فاکتورهای استخراج‌شده از شرح اسناد، پیش‌فاکتور/سفارش خرید، ورود کالا به انبار (دائم/موقت) و فاکتور خرید.
۲) «سفارشات خارجی (۱۲۱۰۰۶)»: مانده معین ۱۲۱۰۰۶ (پیش‌پرداخت سفارشات خارجی) به تفکیک تفصیلی ۴ (پرونده/PI)
   و تفصیلی ۵ (ماده اولیه/کالا)، همراه با جزئیات اسناد حسابداری و پرداخت‌ها.
"""

from __future__ import annotations

import mimetypes
import re
import threading
import time
from collections import defaultdict
from datetime import date, datetime
from io import BytesIO
from typing import Any

import jdatetime
from sqlalchemy import text

from app.utils.jalali import format_jalali_date

DOMESTIC_SL = "511002"
FOREIGN_SL = "121006"
RECEIPT_SPECS = (2, 3)       # رسید خرید دائم داخلی/خارجی
TEMP_RECEIPT_SPEC = 10001    # رسید موقت خرید
INVENTORY_VOIDED = 3         # LGS3.InventoryVoucher: باطل‌شده
PRC_INVOICE_VOIDED = 4       # PRC3.Invoice: باطل‌شده (State=3 قطعی/تأییدشده است)
PRC_DOC_VOIDED = (5, 6)      # PRC3.Quotation / Order / Delivery: لغو/باطل (State=3 تأییدشده است)
CACHE_SECONDS = 300

ATTACHMENT_ENTITY_LABELS = {
    419: "دستور پرداخت",
    468: "پرداخت",
    413: "درخواست پرداخت",
    713: "استعلام قیمت",
    735: "پیش‌فاکتور / پیشنهاد",
    747: "فاکتور خرید",
    319: "سند حسابداری",
}
NOTE_ENTITY_LABELS = {
    "PaymentOrder": "دستور پرداخت",
    "Inquiry": "استعلام قیمت",
    "Quotation": "پیش‌فاکتور / پیشنهاد",
    "PurchaseOrder": "دستور خرید",
    "InventoryVoucher": "رسید انبار",
    "PaymentRequest": "درخواست پرداخت",
}

_DIGIT_TRANS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_PROFORMA_RE = re.compile(
    r"(?:پ\s*\.?\s*ف|پیش\s*فاکتور|ش\s*\.?\s*ف|شماره\s*فاکتور|PI\s*:?)\s*([0-9A-Za-z][0-9A-Za-z\-/]{1,20})",
    re.IGNORECASE,
)
_REG_NO_RE = re.compile(r"ثبت\s*سفارش\s*:?\s*([0-9]{5,12})")
_PI_RE = re.compile(r"PI\s*:?\s*([A-Za-z0-9\-/]{2,30})", re.IGNORECASE)
_WEIGHT_RE = re.compile(r"([0-9]+(?:[./,][0-9]+)?)\s*(?:kg|کیلوگرم|کیلو)", re.IGNORECASE)
_CURR_AFTER_RE = re.compile(r"([0-9]+(?:[./,][0-9]+)?)\s*(eur|usd|euro|dollar|یورو|دلار|درهم|یوان)", re.IGNORECASE)
_CURR_BEFORE_RE = re.compile(r"(eur|usd|euro|dollar|یورو|دلار|درهم|یوان)\s*([0-9]+(?:[./,][0-9]+)?)", re.IGNORECASE)

_cache: dict[Any, tuple[float, Any]] = {}
_lock = threading.Lock()


def year_start() -> date:
    return jdatetime.date(jdatetime.date.today().year, 1, 1).togregorian()


def _as_date(value: Any) -> date | None:
    if value is None:
        return None
    return value.date() if isinstance(value, datetime) else value


def _t(value: Any) -> str:
    return " ".join(str(value or "").split())


def _norm_digits(value: Any) -> str:
    return _t(value).translate(_DIGIT_TRANS)


def _ids(values) -> str:
    return ",".join(str(int(v)) for v in values)


def _codes(values) -> str:
    return ",".join("'" + str(v).replace("'", "''") + "'" for v in values)


def extract_proforma_refs(description: str | None) -> list[str]:
    """استخراج شماره پیش‌فاکتور / شماره فاکتور / PI از شرح پرداخت یا چک."""
    norm = _norm_digits(description)
    if not norm:
        return []
    seen: list[str] = []
    for m in _PROFORMA_RE.finditer(norm):
        ref = m.group(1).strip("-/.")
        if ref and ref not in seen:
            seen.append(ref)
    return seen


def parse_foreign_dl4(title: str | None) -> dict[str, Any]:
    """استخراج PI، شماره ثبت سفارش، وزن، ارز و شرکت مقصد از عنوان تفصیلی ۴ سفارش خارجی."""
    norm = _norm_digits(title)
    pi_m = _PI_RE.search(norm)
    reg_m = _REG_NO_RE.search(norm)
    wt_m = _WEIGHT_RE.search(norm)
    curr_m = _CURR_AFTER_RE.search(norm)
    if curr_m:
        amt_str, cur_str = curr_m.group(1), curr_m.group(2)
    else:
        curr_b = _CURR_BEFORE_RE.search(norm)
        amt_str, cur_str = (curr_b.group(2), curr_b.group(1)) if curr_b else ("", "")

    cur_map = {"eur": "EUR", "euro": "EUR", "یورو": "EUR", "usd": "USD", "dollar": "USD", "دلار": "USD"}
    currency = cur_map.get(cur_str.lower(), cur_str.upper()) if cur_str else ""

    company = ""
    for comp in ("اکسیر", "کادوس", "فراز"):
        if comp in norm:
            company = comp
            break

    return {
        "pi_number": pi_m.group(1).strip("-/.") if pi_m else "",
        "registration_no": reg_m.group(1) if reg_m else "",
        "weight_kg": wt_m.group(1) if wt_m else "",
        "foreign_amount": amt_str,
        "currency": currency,
        "company": company,
    }


def _open_cheque_condition(alias: str = "pn") -> str:
    """شرط چک پرداختی در جریان — هم‌خوان با issued_cheques.py."""
    return f"""
        {alias}.NoteType = 1
        AND {alias}.State = 11
        AND {alias}.NormalORGuarantee = 1
        AND {alias}.DueDate IS NOT NULL
        AND ISNULL({alias}.Description, N'') NOT LIKE N'%ضمانت%'
        AND ISNULL({alias}.Description, N'') NOT LIKE N'%تضمین%'
        AND ISNULL({alias}.Description, N'') NOT LIKE N'%حسن انجام%'
        AND NOT EXISTS (
            SELECT 1 FROM RPA3.PayableNoteTransaction pnt
            WHERE pnt.PayableNoteRef = {alias}.PayableNoteID
              AND pnt.State = 11 AND pnt.DocumentItemType IN (24, 26) AND pnt.DocumentState = 3
              AND (ISNULL(pnt.Description, N'') LIKE N'%تعیین وضعیت چک%'
                OR ISNULL(pnt.Description, N'') LIKE N'%تعین وضعیت چک%'
                OR ISNULL(pnt.Description, N'') LIKE N'%وصول چ%'
                OR ISNULL(pnt.Description, N'') LIKE N'%پرداخت چک%'
                OR ISNULL(pnt.Description, N'') LIKE N'%برداشت وجه چک%')
        )
        AND NOT EXISTS (
            SELECT 1 FROM RPA3.DurationChangePayableNote dcp
            JOIN RPA3.DurationChange dc ON dc.DurationChangeID = dcp.DurationChangeRef
            WHERE dcp.PayableNoteRef = {alias}.PayableNoteID
              AND dc.ApproveState = 3
              AND CAST(dcp.DueDate AS date) = CAST({alias}.DueDate AS date)
        )
    """


class SupplierPrepaymentsService:
    def __init__(self, engine=None):
        self._engine = engine

    @property
    def engine(self):
        if self._engine is None:
            from app.database.sqlserver import get_sqlserver_engine
            self._engine = get_sqlserver_engine()
        return self._engine

    def _cached(self, key, build, refresh: bool = False):
        with _lock:
            hit = _cache.get(key)
            if hit and not refresh and time.time() - hit[0] < CACHE_SECONDS:
                return hit[1]
        value = build()
        with _lock:
            _cache[key] = (time.time(), value)
        return value

    def _load_notes_and_attachments(
        self,
        c,
        att_docs: dict[int, dict[int, str]],
        note_docs: dict[str, dict[int, str]],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[tuple[int, int], list[dict[str, Any]]]]:
        """خواندن متادیتای فایل‌های پیوست (SYS3.Attachment) و یادداشت‌ها (SYS3.Note) برای اسناد مرتبط."""
        att_clauses: list[str] = []
        for code, id_map in att_docs.items():
            if id_map:
                att_clauses.append(f"(EntityCode = {int(code)} AND RecordID IN ({_ids(id_map.keys())}))")

        attachments: list[dict[str, Any]] = []
        att_by_key: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
        if att_clauses:
            rows = c.execute(text(f"""
                SELECT AttachmentID, EntityCode, RecordID, Title, FileName,
                       DATALENGTH(FileContents) AS SizeBytes, CreationDate
                FROM SYS3.Attachment
                WHERE {' OR '.join(att_clauses)}
                ORDER BY AttachmentID DESC
            """)).mappings().all()
            seen_ids: set[int] = set()
            for r in rows:
                aid = int(r["AttachmentID"])
                if aid in seen_ids:
                    continue
                seen_ids.add(aid)
                ecode = int(r["EntityCode"])
                rid = int(r["RecordID"])
                item = {
                    "attachment_id": aid,
                    "entity_code": ecode,
                    "entity_label": ATTACHMENT_ENTITY_LABELS.get(ecode, str(ecode)),
                    "record_id": rid,
                    "doc_label": att_docs.get(ecode, {}).get(rid, str(rid)),
                    "title": _t(r["Title"]),
                    "file_name": _t(r["FileName"]),
                    "size_bytes": int(r["SizeBytes"] or 0),
                    "date_jalali": format_jalali_date(_as_date(r["CreationDate"])) or "",
                }
                attachments.append(item)
                att_by_key[(ecode, rid)].append(item)

        note_clauses: list[str] = []
        for ename, id_map in note_docs.items():
            if id_map:
                safe_name = ename.replace("'", "''")
                note_clauses.append(f"(EntityName = N'{safe_name}' AND EntityRef IN ({_ids(id_map.keys())}))")

        notes: list[dict[str, Any]] = []
        if note_clauses:
            rows = c.execute(text(f"""
                SELECT NoteID, EntityName, EntityRef, Title, Description, Date, CreationDate
                FROM SYS3.Note
                WHERE {' OR '.join(note_clauses)}
                ORDER BY NoteID DESC
            """)).mappings().all()
            seen_notes: set[int] = set()
            for r in rows:
                nid = int(r["NoteID"])
                if nid in seen_notes:
                    continue
                seen_notes.add(nid)
                ename = _t(r["EntityName"])
                eref = int(r["EntityRef"]) if r["EntityRef"] is not None else 0
                d = _as_date(r["Date"]) or _as_date(r["CreationDate"])
                notes.append({
                    "note_id": nid,
                    "entity_name": ename,
                    "entity_label": NOTE_ENTITY_LABELS.get(ename, ename),
                    "record_id": eref,
                    "doc_label": note_docs.get(ename, {}).get(eref, str(eref)),
                    "title": _t(r["Title"]),
                    "description": _t(r["Description"]),
                    "date_jalali": format_jalali_date(d) or "",
                })

        return attachments, notes, att_by_key

    def get_attachment(self, attachment_id: int) -> dict[str, Any]:
        """دانلود باینری یک فایل پیوست از SYS3.Attachment."""
        with self.engine.connect() as c:
            row = c.execute(text("""
                SELECT AttachmentID, Title, FileName, FileContents
                FROM SYS3.Attachment
                WHERE AttachmentID = :id
            """), {"id": int(attachment_id)}).mappings().first()
        if not row or row["FileContents"] is None:
            raise ValueError("فایل پیوست پیدا نشد")
        file_name = _t(row["FileName"]) or f"attachment-{attachment_id}"
        ctype, _ = mimetypes.guess_type(file_name)
        return {
            "attachment_id": int(row["AttachmentID"]),
            "title": _t(row["Title"]),
            "file_name": file_name,
            "content_type": ctype or "application/octet-stream",
            "content": bytes(row["FileContents"]),
        }

    # -------------------------------------------------------- تامین‌کنندگان داخلی (۵۱۱۰۰۲)
    def domestic(self, from_date: date | None = None, only_prepaid: bool = True, refresh: bool = False) -> dict[str, Any]:
        start = from_date or year_start()
        return self._cached(("domestic", start, bool(only_prepaid)), lambda: self._domestic(start, bool(only_prepaid)), refresh)

    def _domestic(self, start: date, only_prepaid: bool) -> dict[str, Any]:
        today = date.today()
        having = "HAVING SUM(ISNULL(vi.Debit, 0) - ISNULL(vi.Credit, 0)) > 0" if only_prepaid else ""
        with self.engine.connect() as c:
            base_rows = c.execute(text(f"""
                SELECT vi.DLLevel4 AS DLCode,
                       dl.DLID,
                       COALESCE(dl.Title, vi.DLLevel4) AS SupplierName,
                       MAX(s.SupplierID) AS SupplierID,
                       SUM(ISNULL(vi.Debit, 0)) AS DebitRial,
                       SUM(ISNULL(vi.Credit, 0)) AS CreditRial,
                       SUM(ISNULL(vi.Debit, 0) - ISNULL(vi.Credit, 0)) AS BalanceRial,
                       COUNT(DISTINCT v.VoucherID) AS VoucherCount,
                       MAX(v.Date) AS LastVoucherDate
                FROM FIN3.VoucherItem vi
                JOIN FIN3.Voucher v ON v.VoucherID = vi.VoucherRef
                JOIN FIN3.SL sl ON sl.SLID = vi.SLRef
                LEFT JOIN FIN3.DL dl ON dl.Code = vi.DLLevel4
                LEFT JOIN GNR3.Party p ON p.PartyID = dl.ReferenceID
                LEFT JOIN PRC3.Supplier s ON s.PartyRef = p.PartyID
                WHERE sl.Code = :sl_code AND v.Date >= :from_date AND vi.DLLevel4 IS NOT NULL
                GROUP BY vi.DLLevel4, dl.DLID, dl.Title
                {having}
                ORDER BY BalanceRial DESC
            """), {"sl_code": DOMESTIC_SL, "from_date": start}).mappings().all()

            dl_codes = [_t(r["DLCode"]) for r in base_rows if _t(r["DLCode"])]
            dl_ids = [int(r["DLID"]) for r in base_rows if r["DLID"] is not None]
            sup_ids = [int(r["SupplierID"]) for r in base_rows if r["SupplierID"] is not None]

            pay_map: dict[int, dict[str, Any]] = {}
            if dl_ids:
                for r in c.execute(text(f"""
                    SELECT p.CounterPartRef AS DLID, p.Date, p.TotalOperationalCurrencyAmount AS Amt, p.Description
                    FROM RPA3.Payment p
                    WHERE p.CounterPartRef IN ({_ids(dl_ids)}) AND p.ApproveState = 3 AND p.Date >= :from_date
                """), {"from_date": start}).mappings().all():
                    entry = pay_map.setdefault(int(r["DLID"]), {"count": 0, "rial": 0.0, "last_date": None, "refs": []})
                    entry["count"] += 1
                    entry["rial"] += float(r["Amt"] or 0)
                    d = _as_date(r["Date"])
                    if d and (entry["last_date"] is None or d > entry["last_date"]):
                        entry["last_date"] = d
                    for ref in extract_proforma_refs(r["Description"]):
                        if ref not in entry["refs"]:
                            entry["refs"].append(ref)

            chq_map: dict[int, dict[str, Any]] = {}
            if dl_ids:
                for r in c.execute(text(f"""
                    SELECT pn.CounterPartRef AS DLID, pn.Amount, pn.Description,
                           CASE WHEN {_open_cheque_condition("pn")} THEN 1 ELSE 0 END AS IsOpen
                    FROM RPA3.PayableNote pn
                    WHERE pn.CounterPartRef IN ({_ids(dl_ids)})
                      AND pn.NoteType = 1 AND pn.NormalORGuarantee = 1
                      AND pn.AgreementDate >= :from_date
                """), {"from_date": start}).mappings().all():
                    entry = chq_map.setdefault(int(r["DLID"]), {"count": 0, "rial": 0.0, "open_count": 0, "open_rial": 0.0, "refs": []})
                    amt = float(r["Amount"] or 0)
                    entry["count"] += 1
                    entry["rial"] += amt
                    if r["IsOpen"]:
                        entry["open_count"] += 1
                        entry["open_rial"] += amt
                    for ref in extract_proforma_refs(r["Description"]):
                        if ref not in entry["refs"]:
                            entry["refs"].append(ref)

            quot_map: dict[int, dict[str, Any]] = {}
            ord_map: dict[int, dict[str, Any]] = {}
            inv_map: dict[int, dict[str, Any]] = {}
            if sup_ids:
                for r in c.execute(text(f"""
                    SELECT q.SupplierRef, COUNT(DISTINCT q.QuotationID) AS Cnt, ISNULL(SUM(qi.NetPrice), 0) AS NetRial
                    FROM PRC3.Quotation q
                    LEFT JOIN PRC3.QuotationItem qi ON qi.QuotationRef = q.QuotationID
                    WHERE q.SupplierRef IN ({_ids(sup_ids)}) AND q.State NOT IN ({_ids(PRC_DOC_VOIDED)}) AND q.QuotationDate >= :from_date
                    GROUP BY q.SupplierRef
                """), {"from_date": start}).mappings().all():
                    quot_map[int(r["SupplierRef"])] = {"count": int(r["Cnt"] or 0), "rial": float(r["NetRial"] or 0)}

                for r in c.execute(text(f"""
                    SELECT o.SupplierRef, COUNT(DISTINCT o.OrderID) AS Cnt,
                           ISNULL(SUM(oi.Quantity), 0) AS Qty, ISNULL(SUM(oi.NetPrice), 0) AS NetRial
                    FROM PRC3.[Order] o
                    LEFT JOIN PRC3.OrderItem oi ON oi.OrderRef = o.OrderID
                    WHERE o.SupplierRef IN ({_ids(sup_ids)}) AND o.State NOT IN ({_ids(PRC_DOC_VOIDED)}) AND o.OrderDate >= :from_date
                    GROUP BY o.SupplierRef
                """), {"from_date": start}).mappings().all():
                    ord_map[int(r["SupplierRef"])] = {
                        "count": int(r["Cnt"] or 0),
                        "qty": float(r["Qty"] or 0),
                        "rial": float(r["NetRial"] or 0),
                    }

                for r in c.execute(text(f"""
                    SELECT i.SupplierRef, COUNT(DISTINCT i.InvoiceID) AS Cnt,
                           ISNULL(SUM(ii.Quantity), 0) AS Qty, ISNULL(SUM(ii.NetPrice), 0) AS NetRial
                    FROM PRC3.Invoice i
                    LEFT JOIN PRC3.InvoiceItem ii ON ii.InvoiceRef = i.InvoiceID
                    WHERE i.SupplierRef IN ({_ids(sup_ids)}) AND i.State <> {PRC_INVOICE_VOIDED} AND i.InvoiceDate >= :from_date
                    GROUP BY i.SupplierRef
                """), {"from_date": start}).mappings().all():
                    inv_map[int(r["SupplierRef"])] = {
                        "count": int(r["Cnt"] or 0),
                        "qty": float(r["Qty"] or 0),
                        "rial": float(r["NetRial"] or 0),
                    }

            rec_map: dict[str, dict[str, Any]] = {}
            if dl_codes:
                all_specs = _ids(RECEIPT_SPECS + (TEMP_RECEIPT_SPEC,))
                for r in c.execute(text(f"""
                    SELECT v.CounterpartDLCode AS DLCode,
                           COUNT(DISTINCT CASE WHEN v.InventoryVoucherSpecificationRef IN ({_ids(RECEIPT_SPECS)}) THEN v.InventoryVoucherID END) AS PermCnt,
                           COUNT(DISTINCT CASE WHEN v.InventoryVoucherSpecificationRef = {TEMP_RECEIPT_SPEC} THEN v.InventoryVoucherID END) AS TempCnt,
                           COUNT(DISTINCT CASE WHEN v.InventoryVoucherSpecificationRef IN ({_ids(RECEIPT_SPECS)}) AND v.AccountingState = 1 THEN v.InventoryVoucherID END) AS UnpostedCnt,
                           ISNULL(SUM(CASE WHEN v.InventoryVoucherSpecificationRef IN ({_ids(RECEIPT_SPECS)}) THEN ivi.Quantity ELSE 0 END), 0) AS PermQty,
                           ISNULL(SUM(CASE WHEN v.InventoryVoucherSpecificationRef = {TEMP_RECEIPT_SPEC} THEN ivi.Quantity ELSE 0 END), 0) AS TempQty,
                           ISNULL(SUM(CASE WHEN v.InventoryVoucherSpecificationRef IN ({_ids(RECEIPT_SPECS)}) THEN ip.Price ELSE 0 END), 0) AS PermRial
                    FROM LGS3.vwInventoryVoucherWithAllStates v
                    JOIN LGS3.InventoryVoucherItem ivi ON ivi.InventoryVoucherRef = v.InventoryVoucherID
                    LEFT JOIN LGS3.ItemPrice ip ON ip.InventoryVoucherItemRef = ivi.InventoryVoucherItemID
                    WHERE v.CounterpartDLCode IN ({_codes(dl_codes)})
                      AND v.InventoryVoucherSpecificationRef IN ({all_specs})
                      AND v.State <> {INVENTORY_VOIDED} AND v.Date >= :from_date
                    GROUP BY v.CounterpartDLCode
                """), {"from_date": start}).mappings().all():
                    rec_map[_t(r["DLCode"])] = {
                        "perm_count": int(r["PermCnt"] or 0),
                        "temp_count": int(r["TempCnt"] or 0),
                        "unposted_count": int(r["UnpostedCnt"] or 0),
                        "perm_qty": float(r["PermQty"] or 0),
                        "temp_qty": float(r["TempQty"] or 0),
                        "perm_rial": float(r["PermRial"] or 0),
                    }

        suppliers: list[dict[str, Any]] = []
        for r in base_rows:
            dl_code = _t(r["DLCode"])
            dl_id = int(r["DLID"]) if r["DLID"] is not None else None
            sup_id = int(r["SupplierID"]) if r["SupplierID"] is not None else None
            debit = float(r["DebitRial"] or 0)
            credit = float(r["CreditRial"] or 0)
            bal = float(r["BalanceRial"] or 0)

            pay = pay_map.get(dl_id, {"count": 0, "rial": 0.0, "last_date": None, "refs": []}) if dl_id else {"count": 0, "rial": 0.0, "last_date": None, "refs": []}
            chq = chq_map.get(dl_id, {"count": 0, "rial": 0.0, "open_count": 0, "open_rial": 0.0, "refs": []}) if dl_id else {"count": 0, "rial": 0.0, "open_count": 0, "open_rial": 0.0, "refs": []}
            quot = quot_map.get(sup_id, {"count": 0, "rial": 0.0}) if sup_id else {"count": 0, "rial": 0.0}
            ord_d = ord_map.get(sup_id, {"count": 0, "qty": 0.0, "rial": 0.0}) if sup_id else {"count": 0, "qty": 0.0, "rial": 0.0}
            inv = inv_map.get(sup_id, {"count": 0, "qty": 0.0, "rial": 0.0}) if sup_id else {"count": 0, "qty": 0.0, "rial": 0.0}
            rec = rec_map.get(dl_code, {"perm_count": 0, "temp_count": 0, "unposted_count": 0, "perm_qty": 0.0, "temp_qty": 0.0, "perm_rial": 0.0})

            refs = list(dict.fromkeys([*pay["refs"], *chq["refs"]]))
            if bal <= 0:
                status, status_label = "settled", "تسویه / بستانکار"
            elif rec["perm_count"] == 0 and rec["temp_count"] == 0:
                status, status_label = "no_receipt", "بدون ورود کالا"
            elif rec["unposted_count"] > 0 or (rec["perm_count"] > 0 and inv["count"] == 0):
                status, status_label = "unposted_or_no_invoice", "ورود خورده · بدون فاکتور/سند"
            elif ord_d["qty"] > 0 and (rec["perm_qty"] + rec["temp_qty"]) < ord_d["qty"]:
                status, status_label = "partial_receipt", "ورود ناقص"
            else:
                status, status_label = "open_balance", "مانده پیش‌پرداخت باز"

            suppliers.append({
                "dl_code": dl_code,
                "dl_id": dl_id,
                "supplier_id": sup_id,
                "supplier_name": _t(r["SupplierName"]),
                "debit_rial": debit,
                "credit_rial": credit,
                "balance_rial": bal,
                "voucher_count": int(r["VoucherCount"] or 0),
                "last_voucher_date_jalali": format_jalali_date(_as_date(r["LastVoucherDate"])) or "",
                "payment_count": pay["count"],
                "payment_rial": pay["rial"],
                "last_payment_date_jalali": format_jalali_date(pay["last_date"]) or "",
                "cheque_count": chq["count"],
                "cheque_rial": chq["rial"],
                "open_cheque_count": chq["open_count"],
                "open_cheque_rial": chq["open_rial"],
                "proforma_refs": refs,
                "quotation_count": quot["count"],
                "quotation_rial": quot["rial"],
                "order_count": ord_d["count"],
                "ordered_qty": ord_d["qty"],
                "order_rial": ord_d["rial"],
                "permanent_receipt_count": rec["perm_count"],
                "temp_receipt_count": rec["temp_count"],
                "unposted_receipt_count": rec["unposted_count"],
                "permanent_received_qty": rec["perm_qty"],
                "temp_received_qty": rec["temp_qty"],
                "permanent_receipt_rial": rec["perm_rial"],
                "invoice_count": inv["count"],
                "invoiced_qty": inv["qty"],
                "invoice_rial": inv["rial"],
                "status": status,
                "status_label": status_label,
            })

        prepaid = [s for s in suppliers if s["balance_rial"] > 0]
        return {
            "status": "success",
            "from_date_jalali": format_jalali_date(start),
            "generated_at_jalali": format_jalali_date(today),
            "only_prepaid": only_prepaid,
            "totals": {
                "supplier_count": len(suppliers),
                "prepaid_count": len(prepaid),
                "total_balance_rial": sum(s["balance_rial"] for s in prepaid),
                "total_payment_rial": sum(s["payment_rial"] for s in suppliers),
                "open_cheque_count": sum(s["open_cheque_count"] for s in suppliers),
                "open_cheque_rial": sum(s["open_cheque_rial"] for s in suppliers),
                "no_receipt_count": sum(1 for s in prepaid if s["status"] == "no_receipt"),
                "unposted_or_no_invoice_count": sum(1 for s in prepaid if s["status"] == "unposted_or_no_invoice"),
                "partial_receipt_count": sum(1 for s in prepaid if s["status"] == "partial_receipt"),
            },
            "suppliers": suppliers,
            "rule": "مانده بدهکار معین ۵۱۱۰۰۲ (حساب‌های پرداختنی تجاری کوتاه‌مدت) به تفکیک تامین‌کننده، همراه با تطبیق پیش‌فاکتور، سفارش، ورود انبار، فاکتور خرید و چک‌های در جریان.",
        }

    # ------------------------------------------------- جزئیات تامین‌کننده داخلی
    def domestic_detail(self, dl_code: str, from_date: date | None = None) -> dict[str, Any]:
        start = from_date or year_start()
        code = _t(dl_code)
        with self.engine.connect() as c:
            head = c.execute(text("""
                SELECT dl.DLID, dl.Code, dl.Title, MAX(s.SupplierID) AS SupplierID,
                       ISNULL(bal.DebitRial, 0) AS DebitRial,
                       ISNULL(bal.CreditRial, 0) AS CreditRial,
                       ISNULL(bal.BalanceRial, 0) AS BalanceRial
                FROM FIN3.DL dl
                LEFT JOIN GNR3.Party p ON p.PartyID = dl.ReferenceID
                LEFT JOIN PRC3.Supplier s ON s.PartyRef = p.PartyID
                OUTER APPLY (
                    SELECT SUM(ISNULL(vi.Debit, 0)) AS DebitRial,
                           SUM(ISNULL(vi.Credit, 0)) AS CreditRial,
                           SUM(ISNULL(vi.Debit, 0) - ISNULL(vi.Credit, 0)) AS BalanceRial
                    FROM FIN3.VoucherItem vi
                    JOIN FIN3.Voucher v ON v.VoucherID = vi.VoucherRef
                    JOIN FIN3.SL sl ON sl.SLID = vi.SLRef
                    WHERE vi.DLLevel4 = dl.Code AND sl.Code = :sl_code AND v.Date >= :from_date
                ) bal
                WHERE dl.Code = :dl_code
                GROUP BY dl.DLID, dl.Code, dl.Title, bal.DebitRial, bal.CreditRial, bal.BalanceRial
            """), {"dl_code": code, "sl_code": DOMESTIC_SL, "from_date": start}).mappings().first()
            if not head:
                raise ValueError("تامین‌کننده پیدا نشد")

            dl_id = int(head["DLID"])
            sup_id = int(head["SupplierID"]) if head["SupplierID"] is not None else None

            # پرداخت‌ها (با دستور پرداخت مبدأ)
            pay_rows = c.execute(text("""
                SELECT p.PaymentID, p.Number, p.Date, p.TotalOperationalCurrencyAmount AS Amt, p.Description,
                       p.SourceRef AS PaymentOrderID, po.Number AS PONumber, po.Date AS PODate
                FROM RPA3.Payment p
                LEFT JOIN RPA3.PaymentOrder po ON po.PaymentOrderID = p.SourceRef
                WHERE p.CounterPartRef = :dl_id AND p.ApproveState = 3 AND p.Date >= :from_date
                ORDER BY p.Date DESC, p.PaymentID DESC
            """), {"dl_id": dl_id, "from_date": start}).mappings().all()

            payments = [{
                "payment_id": int(r["PaymentID"]),
                "number": _t(r["Number"]),
                "date_jalali": format_jalali_date(_as_date(r["Date"])) or "",
                "amount_rial": float(r["Amt"] or 0),
                "proforma_refs": extract_proforma_refs(r["Description"]),
                "description": _t(r["Description"]),
                "payment_order_id": int(r["PaymentOrderID"]) if r["PaymentOrderID"] is not None else None,
                "payment_order_number": _t(r["PONumber"]),
                "payment_order_date_jalali": format_jalali_date(_as_date(r["PODate"])) or "",
                "attachments": [],
            } for r in pay_rows]

            att_docs: dict[int, dict[int, str]] = defaultdict(dict)
            note_docs: dict[str, dict[int, str]] = defaultdict(dict)
            for p in payments:
                att_docs[468][p["payment_id"]] = f"پرداخت {p['number']} ({p['date_jalali']})"
                if p["payment_order_id"]:
                    lbl = f"دستور پرداخت {p['payment_order_number']} ({p['payment_order_date_jalali']})"
                    att_docs[419][p["payment_order_id"]] = lbl
                    note_docs["PaymentOrder"][p["payment_order_id"]] = lbl

            for r in c.execute(text("""
                SELECT PaymentOrderID, Number, Date
                FROM RPA3.PaymentOrder
                WHERE CounterPartRef = :dl_id AND Date >= :from_date
            """), {"dl_id": dl_id, "from_date": start}).mappings().all():
                poid = int(r["PaymentOrderID"])
                lbl = f"دستور پرداخت {_t(r['Number'])} ({format_jalali_date(_as_date(r['Date'])) or ''})"
                att_docs[419].setdefault(poid, lbl)
                note_docs["PaymentOrder"].setdefault(poid, lbl)

            # چک‌ها
            chq_rows = c.execute(text(f"""
                SELECT pn.PayableNoteID, pn.SerialNumber, pn.DueDate, pn.AgreementDate, pn.Amount, pn.State,
                       b.Name AS BankName, pn.Description,
                       CASE WHEN {_open_cheque_condition("pn")} THEN 1 ELSE 0 END AS IsOpen
                FROM RPA3.PayableNote pn
                LEFT JOIN RPA3.Bank b ON b.BankID = pn.BankRef
                WHERE pn.CounterPartRef = :dl_id AND pn.NoteType = 1 AND pn.NormalORGuarantee = 1
                  AND pn.AgreementDate >= :from_date
                ORDER BY pn.DueDate DESC, pn.PayableNoteID DESC
            """), {"dl_id": dl_id, "from_date": start}).mappings().all()

            cheques = [{
                "cheque_id": int(r["PayableNoteID"]),
                "serial_number": _t(r["SerialNumber"]),
                "due_date_jalali": format_jalali_date(_as_date(r["DueDate"])) or "",
                "agreement_date_jalali": format_jalali_date(_as_date(r["AgreementDate"])) or "",
                "bank_name": _t(r["BankName"]),
                "amount_rial": float(r["Amount"] or 0),
                "is_open": bool(r["IsOpen"]),
                "status_label": "در جریان" if r["IsOpen"] else "پاس / تسویه",
                "proforma_refs": extract_proforma_refs(r["Description"]),
                "description": _t(r["Description"]),
            } for r in chq_rows]

            # استعلام‌ها، سفارش‌ها و فاکتورهای خرید برای تطبیق شماره پیش‌فاکتور
            quot_nums: dict[str, dict[str, Any]] = {}
            ord_nums: dict[str, dict[str, Any]] = {}
            inv_nums: dict[str, dict[str, Any]] = {}
            items: list[dict[str, Any]] = []
            workflow: list[dict[str, Any]] = []
            linked_iv_item_ids: set[int] = set()

            if sup_id is not None:
                for r in c.execute(text(f"""
                    SELECT InquiryID, Number, InquiryDate
                    FROM PRC3.Inquiry
                    WHERE InquiryID IN (
                        SELECT DISTINCT ii.InquiryRef
                        FROM PRC3.InquiryItem ii
                        JOIN PRC3.QuotationItem qi ON qi.ReferenceType = 1 AND qi.ReferenceRef = ii.InquiryItemID
                        JOIN PRC3.Quotation q ON q.QuotationID = qi.QuotationRef
                        WHERE q.SupplierRef = :sup_id AND q.State NOT IN ({_ids(PRC_DOC_VOIDED)})
                    )
                """), {"sup_id": sup_id}).mappings().all():
                    iid = int(r["InquiryID"])
                    lbl = f"استعلام {_t(r['Number'])} ({format_jalali_date(_as_date(r['InquiryDate'])) or ''})"
                    att_docs[713][iid] = lbl
                    note_docs["Inquiry"][iid] = lbl

                for r in c.execute(text(f"""
                    SELECT q.QuotationID, q.Number, q.QuotationDate, ISNULL(SUM(qi.NetPrice), 0) AS NetRial
                    FROM PRC3.Quotation q
                    LEFT JOIN PRC3.QuotationItem qi ON qi.QuotationRef = q.QuotationID
                    WHERE q.SupplierRef = :sup_id AND q.State NOT IN ({_ids(PRC_DOC_VOIDED)}) AND q.QuotationDate >= :from_date
                    GROUP BY q.QuotationID, q.Number, q.QuotationDate
                """), {"sup_id": sup_id, "from_date": start}).mappings().all():
                    qid = int(r["QuotationID"])
                    dt = format_jalali_date(_as_date(r["QuotationDate"])) or ""
                    att_docs[735][qid] = f"پیش‌فاکتور {_t(r['Number'])} ({dt})"
                    note_docs["Quotation"][qid] = f"پیش‌فاکتور {_t(r['Number'])} ({dt})"
                    quot_nums[_norm_digits(r["Number"])] = {
                        "number": _t(r["Number"]),
                        "date_jalali": dt,
                        "amount_rial": float(r["NetRial"] or 0),
                    }

                for r in c.execute(text(f"""
                    SELECT o.Number, o.OrderDate, ISNULL(SUM(oi.NetPrice), 0) AS NetRial
                    FROM PRC3.[Order] o
                    LEFT JOIN PRC3.OrderItem oi ON oi.OrderRef = o.OrderID
                    WHERE o.SupplierRef = :sup_id AND o.State NOT IN ({_ids(PRC_DOC_VOIDED)}) AND o.OrderDate >= :from_date
                    GROUP BY o.Number, o.OrderDate
                """), {"sup_id": sup_id, "from_date": start}).mappings().all():
                    ord_nums[_norm_digits(r["Number"])] = {
                        "number": _t(r["Number"]),
                        "date_jalali": format_jalali_date(_as_date(r["OrderDate"])) or "",
                        "amount_rial": float(r["NetRial"] or 0),
                    }

                for r in c.execute(text(f"""
                    SELECT i.InvoiceID, i.Number, i.InvoiceDate, ISNULL(SUM(ii.NetPrice), 0) AS NetRial
                    FROM PRC3.Invoice i
                    LEFT JOIN PRC3.InvoiceItem ii ON ii.InvoiceRef = i.InvoiceID
                    WHERE i.SupplierRef = :sup_id AND i.State <> {PRC_INVOICE_VOIDED} AND i.InvoiceDate >= :from_date
                    GROUP BY i.InvoiceID, i.Number, i.InvoiceDate
                """), {"sup_id": sup_id, "from_date": start}).mappings().all():
                    iid = int(r["InvoiceID"])
                    dt = format_jalali_date(_as_date(r["InvoiceDate"])) or ""
                    att_docs[747][iid] = f"فاکتور خرید {_t(r['Number'])} ({dt})"
                    inv_nums[_norm_digits(r["Number"])] = {
                        "number": _t(r["Number"]),
                        "date_jalali": dt,
                        "amount_rial": float(r["NetRial"] or 0),
                    }

                # اقلام سفارش خرید + زنجیره کامل تدارکات (درخواست ← استعلام ← پیش‌فاکتور ← سفارش ← رسید ← فاکتور)
                ord_rows = c.execute(text(f"""
                    SELECT oi.OrderItemID, o.OrderID, o.Number AS OrderNum, o.OrderDate,
                           pr.PurchaseRequestID, pr.Number AS PRNum, pr.RequestDate,
                           inq.InquiryID, inq.Number AS InqNum, inq.InquiryDate,
                           q.QuotationID, q.Number AS QNum, q.QuotationDate,
                           pt.Code AS PartCode, pt.Name AS PartName, un.Name AS UnitName,
                           oi.Quantity AS OrderedQty, oi.Fee AS OrderFee, oi.NetPrice AS OrderNet,
                           ISNULL(rec.ReceivedQty, 0) AS ReceivedQty,
                           ISNULL(rec.ReceiptRial, 0) AS ReceiptRial,
                           ISNULL(rec.UnpostedCnt, 0) AS UnpostedCnt,
                           rec.FirstIVId, rec.FirstIVNum, rec.FirstIVDate,
                           ISNULL(inv.InvoicedQty, 0) AS InvoicedQty,
                           ISNULL(inv.InvoiceFee, 0) AS InvoiceFee,
                           ISNULL(inv.InvoiceRial, 0) AS InvoiceRial,
                           inv.FirstInvId, inv.FirstInvNum, inv.FirstInvDate
                    FROM PRC3.OrderItem oi
                    JOIN PRC3.[Order] o ON o.OrderID = oi.OrderRef
                    LEFT JOIN PRC3.PurchaseOrderItem poi ON poi.PurchaseOrderItemID = oi.ReferenceRef AND oi.ReferenceType = 2
                    LEFT JOIN PRC3.QuotationItem qi ON qi.QuotationItemID = poi.ReferenceRef AND poi.ReferenceType = 1
                    LEFT JOIN PRC3.Quotation q ON q.QuotationID = qi.QuotationRef
                    LEFT JOIN PRC3.InquiryItem iiq ON iiq.InquiryItemID = qi.ReferenceRef AND qi.ReferenceType = 1
                    LEFT JOIN PRC3.Inquiry inq ON inq.InquiryID = iiq.InquiryRef
                    LEFT JOIN PRC3.PurchaseRequestItem pri ON pri.PurchaseRequestItemID = COALESCE(
                        oi.PurchaseRequestItemRef,
                        CASE WHEN oi.ReferenceType = 1 THEN oi.ReferenceRef END,
                        CASE WHEN iiq.ReferenceType = 1 THEN iiq.ReferenceRef END
                    )
                    LEFT JOIN PRC3.PurchaseRequest pr ON pr.PurchaseRequestID = pri.PurchaseRequestRef
                    LEFT JOIN PRC3.PurchaseItem pi ON pi.PurchaseItemID = oi.PurchaseItemRef
                    LEFT JOIN LGS3.Part pt ON pt.PartID = pi.PartRef
                    LEFT JOIN GNR3.Unit un ON un.UnitID = oi.UnitRef
                    OUTER APPLY (
                        SELECT SUM(p.Quantity) AS ReceivedQty,
                               SUM(ISNULL(ip.Price, 0)) AS ReceiptRial,
                               SUM(CASE WHEN p.AccountingState = 1 THEN 1 ELSE 0 END) AS UnpostedCnt,
                               MIN(p.InventoryVoucherID) AS FirstIVId,
                               MIN(p.Number) AS FirstIVNum,
                               MIN(p.Date) AS FirstIVDate
                        FROM (
                            SELECT ivi.InventoryVoucherItemID, ivi.Quantity, iv.AccountingState,
                                   iv.InventoryVoucherID, iv.Number, iv.Date
                            FROM PRC3.DeliveryItem di
                            JOIN PRC3.Delivery d ON d.DeliveryID = di.DeliveryRef AND d.State NOT IN ({_ids(PRC_DOC_VOIDED)})
                            JOIN LGS3.ReceiptPermitItem rpi ON rpi.ReferenceType = 4 AND rpi.ReferenceRef = di.DeliveryItemID
                            JOIN LGS3.InventoryVoucherItem ivi ON ivi.ReferenceType = 2 AND ivi.ReferenceRef = rpi.ReceiptPermitItemID
                            JOIN LGS3.vwInventoryVoucherWithAllStates iv ON iv.InventoryVoucherID = ivi.InventoryVoucherRef
                                 AND iv.State <> {INVENTORY_VOIDED} AND iv.InventoryVoucherSpecificationRef IN ({_ids(RECEIPT_SPECS)})
                            WHERE di.ReferenceType = 1 AND di.ReferenceRef = oi.OrderItemID
                            UNION ALL
                            SELECT ivi1.InventoryVoucherItemID, ivi1.Quantity, iv1.AccountingState,
                                   iv1.InventoryVoucherID, iv1.Number, iv1.Date
                            FROM PRC3.DeliveryItem di
                            JOIN PRC3.Delivery d ON d.DeliveryID = di.DeliveryRef AND d.State NOT IN ({_ids(PRC_DOC_VOIDED)})
                            JOIN LGS3.ReceiptPermitItem rpi ON rpi.ReferenceType = 4 AND rpi.ReferenceRef = di.DeliveryItemID
                            JOIN LGS3.InventoryVoucherItem ivi0 ON ivi0.ReferenceType = 2 AND ivi0.ReferenceRef = rpi.ReceiptPermitItemID
                            JOIN LGS3.InventoryVoucher iv0 ON iv0.InventoryVoucherID = ivi0.InventoryVoucherRef
                                 AND iv0.State <> {INVENTORY_VOIDED} AND iv0.InventoryVoucherSpecificationRef = {TEMP_RECEIPT_SPEC}
                            JOIN LGS3.InventoryVoucherItem ivi1 ON ivi1.ReferenceType = 1 AND ivi1.ReferenceRef = ivi0.InventoryVoucherItemID
                            JOIN LGS3.vwInventoryVoucherWithAllStates iv1 ON iv1.InventoryVoucherID = ivi1.InventoryVoucherRef
                                 AND iv1.State <> {INVENTORY_VOIDED} AND iv1.InventoryVoucherSpecificationRef IN ({_ids(RECEIPT_SPECS)})
                            WHERE di.ReferenceType = 1 AND di.ReferenceRef = oi.OrderItemID
                        ) p
                        LEFT JOIN LGS3.ItemPrice ip ON ip.InventoryVoucherItemRef = p.InventoryVoucherItemID
                    ) rec
                    OUTER APPLY (
                        SELECT SUM(ii.Quantity) AS InvoicedQty,
                               MAX(ii.Fee) AS InvoiceFee,
                               SUM(ISNULL(ii.NetPrice, 0)) AS InvoiceRial,
                               MIN(i.InvoiceID) AS FirstInvId,
                               MIN(i.Number) AS FirstInvNum,
                               MIN(i.InvoiceDate) AS FirstInvDate
                        FROM (
                            SELECT ivi.InventoryVoucherItemID
                            FROM PRC3.DeliveryItem di
                            JOIN PRC3.Delivery d ON d.DeliveryID = di.DeliveryRef AND d.State NOT IN ({_ids(PRC_DOC_VOIDED)})
                            JOIN LGS3.ReceiptPermitItem rpi ON rpi.ReferenceType = 4 AND rpi.ReferenceRef = di.DeliveryItemID
                            JOIN LGS3.InventoryVoucherItem ivi ON ivi.ReferenceType = 2 AND ivi.ReferenceRef = rpi.ReceiptPermitItemID
                            JOIN LGS3.InventoryVoucher iv ON iv.InventoryVoucherID = ivi.InventoryVoucherRef
                                 AND iv.State <> {INVENTORY_VOIDED} AND iv.InventoryVoucherSpecificationRef IN ({_ids(RECEIPT_SPECS)})
                            WHERE di.ReferenceType = 1 AND di.ReferenceRef = oi.OrderItemID
                            UNION ALL
                            SELECT ivi1.InventoryVoucherItemID
                            FROM PRC3.DeliveryItem di
                            JOIN PRC3.Delivery d ON d.DeliveryID = di.DeliveryRef AND d.State NOT IN ({_ids(PRC_DOC_VOIDED)})
                            JOIN LGS3.ReceiptPermitItem rpi ON rpi.ReferenceType = 4 AND rpi.ReferenceRef = di.DeliveryItemID
                            JOIN LGS3.InventoryVoucherItem ivi0 ON ivi0.ReferenceType = 2 AND ivi0.ReferenceRef = rpi.ReceiptPermitItemID
                            JOIN LGS3.InventoryVoucher iv0 ON iv0.InventoryVoucherID = ivi0.InventoryVoucherRef
                                 AND iv0.State <> {INVENTORY_VOIDED} AND iv0.InventoryVoucherSpecificationRef = {TEMP_RECEIPT_SPEC}
                            JOIN LGS3.InventoryVoucherItem ivi1 ON ivi1.ReferenceType = 1 AND ivi1.ReferenceRef = ivi0.InventoryVoucherItemID
                            JOIN LGS3.InventoryVoucher iv1 ON iv1.InventoryVoucherID = ivi1.InventoryVoucherRef
                                 AND iv1.State <> {INVENTORY_VOIDED} AND iv1.InventoryVoucherSpecificationRef IN ({_ids(RECEIPT_SPECS)})
                            WHERE di.ReferenceType = 1 AND di.ReferenceRef = oi.OrderItemID
                        ) p
                        JOIN PRC3.InvoiceItem ii ON ii.ReferenceType = 3 AND ii.ReferenceRef = p.InventoryVoucherItemID
                        JOIN PRC3.Invoice i ON i.InvoiceID = ii.InvoiceRef AND i.State <> {PRC_INVOICE_VOIDED}
                    ) inv
                    WHERE o.SupplierRef = :sup_id AND o.State NOT IN ({_ids(PRC_DOC_VOIDED)}) AND o.OrderDate >= :from_date
                    ORDER BY o.OrderDate DESC, o.OrderID DESC, oi.RowNumber
                """), {"sup_id": sup_id, "from_date": start}).mappings().all()

                for r in ord_rows:
                    o_qty = float(r["OrderedQty"] or 0)
                    r_qty = float(r["ReceivedQty"] or 0)
                    i_qty = float(r["InvoicedQty"] or 0)
                    r_rial = float(r["ReceiptRial"] or 0)
                    r_fee = (r_rial / r_qty) if r_qty > 0 and r_rial > 0 else 0.0
                    if i_qty > 0:
                        inv_status = "فاکتور ثبت شده"
                    elif r_qty > 0 and int(r["UnpostedCnt"] or 0) > 0:
                        inv_status = "رسید بدون سند/فاکتور"
                    elif r_qty > 0:
                        inv_status = "رسید حسابداری‌شده"
                    else:
                        inv_status = "ورود نخورده"
                    ord_num = _t(r["OrderNum"])
                    ord_date = format_jalali_date(_as_date(r["OrderDate"])) or ""
                    items.append({
                        "doc_type": "سفارش خرید",
                        "doc_number": ord_num,
                        "date_jalali": ord_date,
                        "part_code": _t(r["PartCode"]),
                        "part_name": _t(r["PartName"]),
                        "unit": _t(r["UnitName"]),
                        "ordered_qty": o_qty,
                        "received_qty": r_qty,
                        "remaining_qty": max(0.0, o_qty - r_qty),
                        "invoiced_qty": i_qty,
                        "order_fee": float(r["OrderFee"] or 0),
                        "receipt_fee": r_fee,
                        "invoice_fee": float(r["InvoiceFee"] or 0),
                        "amount_rial": float(r["OrderNet"] or 0) or r_rial,
                        "invoice_status": inv_status,
                    })

                    inq_id = int(r["InquiryID"]) if r["InquiryID"] is not None else None
                    q_id = int(r["QuotationID"]) if r["QuotationID"] is not None else None
                    inv_id = int(r["FirstInvId"]) if r["FirstInvId"] is not None else None
                    if inq_id:
                        lbl = f"استعلام {_t(r['InqNum'])} ({format_jalali_date(_as_date(r['InquiryDate'])) or ''})"
                        att_docs[713].setdefault(inq_id, lbl)
                        note_docs["Inquiry"].setdefault(inq_id, lbl)
                    if q_id:
                        lbl = f"پیش‌فاکتور {_t(r['QNum'])} ({format_jalali_date(_as_date(r['QuotationDate'])) or ''})"
                        att_docs[735].setdefault(q_id, lbl)
                        note_docs["Quotation"].setdefault(q_id, lbl)
                    if inv_id:
                        lbl = f"فاکتور خرید {_t(r['FirstInvNum'])} ({format_jalali_date(_as_date(r['FirstInvDate'])) or ''})"
                        att_docs[747].setdefault(inv_id, lbl)

                    workflow.append({
                        "order_item_id": int(r["OrderItemID"]),
                        "part_code": _t(r["PartCode"]),
                        "part_name": _t(r["PartName"]),
                        "unit": _t(r["UnitName"]),
                        "ordered_qty": o_qty,
                        "received_qty": r_qty,
                        "invoiced_qty": i_qty,
                        "order_fee": float(r["OrderFee"] or 0),
                        "invoice_fee": float(r["InvoiceFee"] or 0),
                        "invoice_status": inv_status,
                        "stages": {
                            "purchase_request": {"id": int(r["PurchaseRequestID"]) if r["PurchaseRequestID"] is not None else None, "number": _t(r["PRNum"]), "date_jalali": format_jalali_date(_as_date(r["RequestDate"])) or ""} if r["PRNum"] else None,
                            "inquiry": {"id": inq_id, "number": _t(r["InqNum"]), "date_jalali": format_jalali_date(_as_date(r["InquiryDate"])) or ""} if r["InqNum"] else None,
                            "quotation": {"id": q_id, "number": _t(r["QNum"]), "date_jalali": format_jalali_date(_as_date(r["QuotationDate"])) or ""} if r["QNum"] else None,
                            "order": {"id": int(r["OrderID"]), "number": ord_num, "date_jalali": ord_date},
                            "receipt": {"id": int(r["FirstIVId"]), "number": _t(r["FirstIVNum"]), "date_jalali": format_jalali_date(_as_date(r["FirstIVDate"])) or "", "qty": r_qty} if r["FirstIVNum"] else None,
                            "invoice": {"id": inv_id, "number": _t(r["FirstInvNum"]), "date_jalali": format_jalali_date(_as_date(r["FirstInvDate"])) or "", "qty": i_qty} if r["FirstInvNum"] else None,
                        },
                        "matched_payments": [],
                        "attachments": [],
                    })

                linked_iv_item_ids = set(
                    int(x)
                    for x in c.execute(text(f"""
                        SELECT ivi0.InventoryVoucherItemID
                        FROM PRC3.OrderItem oi
                        JOIN PRC3.[Order] o ON o.OrderID = oi.OrderRef
                        JOIN PRC3.DeliveryItem di ON di.ReferenceType = 1 AND di.ReferenceRef = oi.OrderItemID
                        JOIN PRC3.Delivery d ON d.DeliveryID = di.DeliveryRef AND d.State NOT IN ({_ids(PRC_DOC_VOIDED)})
                        JOIN LGS3.ReceiptPermitItem rpi ON rpi.ReferenceType = 4 AND rpi.ReferenceRef = di.DeliveryItemID
                        JOIN LGS3.InventoryVoucherItem ivi0 ON ivi0.ReferenceType = 2 AND ivi0.ReferenceRef = rpi.ReceiptPermitItemID
                        WHERE o.SupplierRef = :sup_id AND o.State NOT IN ({_ids(PRC_DOC_VOIDED)}) AND o.OrderDate >= :from_date
                        UNION
                        SELECT ivi1.InventoryVoucherItemID
                        FROM PRC3.OrderItem oi
                        JOIN PRC3.[Order] o ON o.OrderID = oi.OrderRef
                        JOIN PRC3.DeliveryItem di ON di.ReferenceType = 1 AND di.ReferenceRef = oi.OrderItemID
                        JOIN PRC3.Delivery d ON d.DeliveryID = di.DeliveryRef AND d.State NOT IN ({_ids(PRC_DOC_VOIDED)})
                        JOIN LGS3.ReceiptPermitItem rpi ON rpi.ReferenceType = 4 AND rpi.ReferenceRef = di.DeliveryItemID
                        JOIN LGS3.InventoryVoucherItem ivi0 ON ivi0.ReferenceType = 2 AND ivi0.ReferenceRef = rpi.ReceiptPermitItemID
                        JOIN LGS3.InventoryVoucher iv0 ON iv0.InventoryVoucherID = ivi0.InventoryVoucherRef
                             AND iv0.State <> {INVENTORY_VOIDED} AND iv0.InventoryVoucherSpecificationRef = {TEMP_RECEIPT_SPEC}
                        JOIN LGS3.InventoryVoucherItem ivi1 ON ivi1.ReferenceType = 1 AND ivi1.ReferenceRef = ivi0.InventoryVoucherItemID
                        WHERE o.SupplierRef = :sup_id AND o.State NOT IN ({_ids(PRC_DOC_VOIDED)}) AND o.OrderDate >= :from_date
                    """), {"sup_id": sup_id, "from_date": start}).scalars().all()
                )

            # ردیف‌های رسید انبار که مستقیماً به سفارش متصل نبوده‌اند (ثبت بدون سفارش یا رسید موقت)
            iv_rows = c.execute(text(f"""
                SELECT ivi.InventoryVoucherItemID, iv.Number, iv.Date, iv.InventoryVoucherSpecificationRef AS Spec,
                       iv.AccountingState, pt.Code AS PartCode, pt.Name AS PartName, un.Name AS UnitName,
                       ivi.Quantity, ISNULL(ip.Price, 0) AS PriceRial,
                       ISNULL(inv.InvoicedQty, 0) AS InvoicedQty, ISNULL(inv.InvoiceFee, 0) AS InvoiceFee
                FROM LGS3.InventoryVoucherItem ivi
                JOIN LGS3.vwInventoryVoucherWithAllStates iv ON iv.InventoryVoucherID = ivi.InventoryVoucherRef
                LEFT JOIN LGS3.Part pt ON pt.PartID = ivi.PartRef
                LEFT JOIN GNR3.Unit un ON un.UnitID = ivi.UnitRef
                LEFT JOIN LGS3.ItemPrice ip ON ip.InventoryVoucherItemRef = ivi.InventoryVoucherItemID
                OUTER APPLY (
                    SELECT SUM(ii.Quantity) AS InvoicedQty, MAX(ii.Fee) AS InvoiceFee
                    FROM PRC3.InvoiceItem ii
                    JOIN PRC3.Invoice i ON i.InvoiceID = ii.InvoiceRef AND i.State <> {PRC_INVOICE_VOIDED}
                    WHERE ii.ReferenceType = 3 AND ii.ReferenceRef = ivi.InventoryVoucherItemID
                ) inv
                WHERE iv.CounterpartDLCode = :dl_code
                  AND iv.InventoryVoucherSpecificationRef IN ({_ids(RECEIPT_SPECS + (TEMP_RECEIPT_SPEC,))})
                  AND iv.State <> {INVENTORY_VOIDED} AND iv.Date >= :from_date
                ORDER BY iv.Date DESC, iv.Number DESC, ivi.RowNumber
            """), {"dl_code": code, "from_date": start}).mappings().all()

            for r in iv_rows:
                if int(r["InventoryVoucherItemID"]) in linked_iv_item_ids:
                    continue
                qty = float(r["Quantity"] or 0)
                price = float(r["PriceRial"] or 0)
                i_qty = float(r["InvoicedQty"] or 0)
                is_temp = r["Spec"] == TEMP_RECEIPT_SPEC
                if is_temp:
                    inv_status = "رسید موقت"
                elif i_qty > 0:
                    inv_status = "فاکتور ثبت شده"
                elif r["AccountingState"] == 1:
                    inv_status = "رسید بدون سند/فاکتور"
                else:
                    inv_status = "رسید حسابداری‌شده"
                items.append({
                    "doc_type": "رسید موقت" if is_temp else "رسید خرید دائم",
                    "doc_number": _t(r["Number"]),
                    "date_jalali": format_jalali_date(_as_date(r["Date"])) or "",
                    "part_code": _t(r["PartCode"]),
                    "part_name": _t(r["PartName"]),
                    "unit": _t(r["UnitName"]),
                    "ordered_qty": 0.0,
                    "received_qty": qty,
                    "remaining_qty": 0.0,
                    "invoiced_qty": i_qty,
                    "order_fee": 0.0,
                    "receipt_fee": (price / qty) if qty > 0 and price > 0 else 0.0,
                    "invoice_fee": float(r["InvoiceFee"] or 0),
                    "amount_rial": price,
                    "invoice_status": inv_status,
                })

            attachments, notes, att_by_key = self._load_notes_and_attachments(c, att_docs, note_docs)

        for p in payments:
            p_atts: list[dict[str, Any]] = []
            if p["payment_order_id"]:
                p_atts.extend(att_by_key.get((419, p["payment_order_id"]), []))
            p_atts.extend(att_by_key.get((468, p["payment_id"]), []))
            p["attachments"] = p_atts

        matched_payment_ids: set[int] = set()
        matched_cheque_ids: set[int] = set()
        for w in workflow:
            st = w["stages"]
            refs = {
                _norm_digits(x["number"])
                for x in (st.get("quotation"), st.get("order"), st.get("invoice"))
                if x and x.get("number")
            }
            matched_pays = []
            for p in payments:
                if refs & {_norm_digits(r) for r in p["proforma_refs"]}:
                    matched_payment_ids.add(p["payment_id"])
                    matched_pays.append({
                        "kind": "پرداخت",
                        "number": p["number"],
                        "date_jalali": p["date_jalali"],
                        "amount_rial": p["amount_rial"],
                        "payment_order_id": p["payment_order_id"],
                    })
            matched_chqs = []
            for ch in cheques:
                if refs & {_norm_digits(r) for r in ch["proforma_refs"]}:
                    matched_cheque_ids.add(ch["cheque_id"])
                    matched_chqs.append({
                        "kind": "چک",
                        "number": ch["serial_number"],
                        "date_jalali": ch["due_date_jalali"],
                        "amount_rial": ch["amount_rial"],
                        "is_open": ch["is_open"],
                    })
            w["matched_payments"] = matched_pays + matched_chqs
            row_atts: list[dict[str, Any]] = []
            seen_a: set[int] = set()
            for ecode, rid in (
                (713, st["inquiry"]["id"] if st.get("inquiry") else None),
                (735, st["quotation"]["id"] if st.get("quotation") else None),
                (747, st["invoice"]["id"] if st.get("invoice") else None),
                *[(419, mp["payment_order_id"]) for mp in matched_pays if mp.get("payment_order_id")],
            ):
                if rid:
                    for a in att_by_key.get((ecode, rid), []):
                        if a["attachment_id"] not in seen_a:
                            seen_a.add(a["attachment_id"])
                            row_atts.append(a)
            w["attachments"] = row_atts

        # گروه‌بندی پرداخت‌ها و چک‌ها بر اساس شماره پیش‌فاکتور استخراج‌شده
        pf_map: dict[str, dict[str, Any]] = {}

        def _pf_bucket(key: str) -> dict[str, Any]:
            return pf_map.setdefault(key, {
                "proforma_no": key,
                "payment_count": 0,
                "payment_rial": 0.0,
                "cheque_count": 0,
                "open_cheque_count": 0,
                "cheque_rial": 0.0,
                "matched_quotation": quot_nums.get(key),
                "matched_order": ord_nums.get(key),
                "matched_invoice": inv_nums.get(key),
                "sample_descriptions": [],
            })

        for p in payments:
            refs = p["proforma_refs"] or ["بدون شماره پیش‌فاکتور"]
            for ref in refs:
                b = _pf_bucket(ref)
                b["payment_count"] += 1
                b["payment_rial"] += p["amount_rial"]
                if p["description"] and len(b["sample_descriptions"]) < 3 and p["description"] not in b["sample_descriptions"]:
                    b["sample_descriptions"].append(p["description"])

        for ch in cheques:
            refs = ch["proforma_refs"] or ["بدون شماره پیش‌فاکتور"]
            for ref in refs:
                b = _pf_bucket(ref)
                b["cheque_count"] += 1
                b["open_cheque_count"] += 1 if ch["is_open"] else 0
                b["cheque_rial"] += ch["amount_rial"]
                if ch["description"] and len(b["sample_descriptions"]) < 3 and ch["description"] not in b["sample_descriptions"]:
                    b["sample_descriptions"].append(ch["description"])

        proformas = sorted(
            pf_map.values(),
            key=lambda x: (x["proforma_no"] == "بدون شماره پیش‌فاکتور", -(x["payment_rial"] + x["cheque_rial"])),
        )

        unlinked_prepayments: list[dict[str, Any]] = []
        for p in payments:
            if p["payment_id"] in matched_payment_ids:
                continue
            unlinked_prepayments.append({
                "kind": "پرداخت",
                "id": p["payment_id"],
                "number": p["number"],
                "date_jalali": p["date_jalali"],
                "amount_rial": p["amount_rial"],
                "status_label": "پرداخت ثبت‌شده",
                "is_open": False,
                "proforma_refs": p["proforma_refs"],
                "description": p["description"],
                "attachments": p["attachments"],
            })
        for ch in cheques:
            if ch["cheque_id"] in matched_cheque_ids:
                continue
            unlinked_prepayments.append({
                "kind": "چک",
                "id": ch["cheque_id"],
                "number": ch["serial_number"],
                "date_jalali": ch["due_date_jalali"],
                "amount_rial": ch["amount_rial"],
                "status_label": ch["status_label"],
                "is_open": ch["is_open"],
                "proforma_refs": ch["proforma_refs"],
                "description": ch["description"],
                "attachments": [],
            })
        unlinked_prepayments.sort(key=lambda x: str(x.get("date_jalali") or ""), reverse=True)

        return {
            "status": "success",
            "from_date_jalali": format_jalali_date(start),
            "supplier": {
                "dl_code": _t(head["Code"]),
                "dl_id": dl_id,
                "supplier_id": sup_id,
                "supplier_name": _t(head["Title"]),
                "debit_rial": float(head["DebitRial"] or 0),
                "credit_rial": float(head["CreditRial"] or 0),
                "balance_rial": float(head["BalanceRial"] or 0),
            },
            "workflow": workflow,
            "unlinked_prepayments": unlinked_prepayments,
            "proformas": proformas,
            "items": items,
            "payments": payments,
            "cheques": cheques,
            "attachments": attachments,
            "notes": notes,
        }

    # --------------------------------------------------------- سفارشات خارجی (۱۲۱۰۰۶)
    def foreign(self, from_date: date | None = None, only_open: bool = True, refresh: bool = False) -> dict[str, Any]:
        start = from_date or year_start()
        return self._cached(("foreign", start, bool(only_open)), lambda: self._foreign(start, bool(only_open)), refresh)

    def _foreign(self, start: date, only_open: bool) -> dict[str, Any]:
        today = date.today()
        having = "HAVING SUM(ISNULL(vi.Debit, 0) - ISNULL(vi.Credit, 0)) > 0" if only_open else ""
        with self.engine.connect() as c:
            rows = c.execute(text(f"""
                SELECT vi.DLLevel4 AS DL4Code,
                       COALESCE(dl4.Title, vi.DLLevel4) AS DL4Title,
                       vi.DLLevel5 AS DL5Code,
                       COALESCE(dl5.Title, vi.DLLevel5, N'') AS DL5Title,
                       SUM(ISNULL(vi.Debit, 0)) AS DebitRial,
                       SUM(ISNULL(vi.Credit, 0)) AS CreditRial,
                       SUM(ISNULL(vi.Debit, 0) - ISNULL(vi.Credit, 0)) AS BalanceRial,
                       COUNT(*) AS ItemRows,
                       MIN(v.Date) AS FirstDate,
                       MAX(v.Date) AS LastDate
                FROM FIN3.VoucherItem vi
                JOIN FIN3.Voucher v ON v.VoucherID = vi.VoucherRef
                JOIN FIN3.SL sl ON sl.SLID = vi.SLRef
                LEFT JOIN FIN3.DL dl4 ON dl4.Code = vi.DLLevel4
                LEFT JOIN FIN3.DL dl5 ON dl5.Code = vi.DLLevel5
                WHERE sl.Code = :sl_code AND v.Date >= :from_date AND vi.DLLevel4 IS NOT NULL
                GROUP BY vi.DLLevel4, dl4.Title, vi.DLLevel5, dl5.Title
                {having}
                ORDER BY BalanceRial DESC
            """), {"sl_code": FOREIGN_SL, "from_date": start}).mappings().all()

        orders: list[dict[str, Any]] = []
        for r in rows:
            dl4_title = _t(r["DL4Title"])
            parsed = parse_foreign_dl4(dl4_title)
            debit = float(r["DebitRial"] or 0)
            credit = float(r["CreditRial"] or 0)
            bal = float(r["BalanceRial"] or 0)
            first_d = _as_date(r["FirstDate"])
            last_d = _as_date(r["LastDate"])

            if bal <= 0:
                status, status_label = "settled", "تسویه‌شده"
            elif credit == 0:
                status, status_label = "open_unsettled", "باز · بدون تسویه"
            else:
                status, status_label = "partial_settled", "تسویه ناقص"

            orders.append({
                "dl4_code": _t(r["DL4Code"]),
                "dl4_title": dl4_title,
                "dl5_code": _t(r["DL5Code"]),
                "dl5_title": _t(r["DL5Title"]),
                "pi_number": parsed["pi_number"],
                "registration_no": parsed["registration_no"],
                "weight_kg": parsed["weight_kg"],
                "foreign_amount": parsed["foreign_amount"],
                "currency": parsed["currency"],
                "company": parsed["company"],
                "debit_rial": debit,
                "credit_rial": credit,
                "balance_rial": bal,
                "row_count": int(r["ItemRows"] or 0),
                "first_date_jalali": format_jalali_date(first_d) or "",
                "last_date_jalali": format_jalali_date(last_d) or "",
                "days_open": (today - first_d).days if first_d else None,
                "status": status,
                "status_label": status_label,
            })

        open_orders = [o for o in orders if o["balance_rial"] > 0]
        return {
            "status": "success",
            "from_date_jalali": format_jalali_date(start),
            "generated_at_jalali": format_jalali_date(today),
            "only_open": only_open,
            "totals": {
                "order_count": len(orders),
                "open_count": len(open_orders),
                "unsettled_count": sum(1 for o in open_orders if o["status"] == "open_unsettled"),
                "partial_count": sum(1 for o in open_orders if o["status"] == "partial_settled"),
                "total_debit_rial": sum(o["debit_rial"] for o in orders),
                "total_credit_rial": sum(o["credit_rial"] for o in orders),
                "total_balance_rial": sum(o["balance_rial"] for o in open_orders),
            },
            "orders": orders,
            "rule": "معین ۱۲۱۰۰۶ (پیش‌پرداخت سفارشات خارجی) به تفکیک تفصیلی ۴ (پرونده/PI) و تفصیلی ۵ (ماده اولیه/کالا).",
        }

    # --------------------------------------------------- جزئیات سفارش خارجی
    def foreign_detail(self, dl4_code: str, dl5_code: str | None = None, from_date: date | None = None) -> dict[str, Any]:
        start = from_date or year_start()
        code4 = _t(dl4_code)
        code5 = _t(dl5_code) if dl5_code else ""
        with self.engine.connect() as c:
            dl4 = c.execute(text("SELECT DLID, Code, Title FROM FIN3.DL WHERE Code = :c"), {"c": code4}).mappings().first()
            if not dl4:
                raise ValueError("پرونده سفارش خارجی پیدا نشد")

            dl5_filter = "AND vi.DLLevel5 = :dl5" if code5 else ""
            params: dict[str, Any] = {"sl_code": FOREIGN_SL, "from_date": start, "dl4": code4}
            if code5:
                params["dl5"] = code5

            v_rows = c.execute(text(f"""
                SELECT v.VoucherID, v.Number AS VoucherNumber, v.Date, vi.Debit, vi.Credit, vi.Description,
                       vi.DLLevel5, dl5.Title AS DL5Title
                FROM FIN3.VoucherItem vi
                JOIN FIN3.Voucher v ON v.VoucherID = vi.VoucherRef
                JOIN FIN3.SL sl ON sl.SLID = vi.SLRef
                LEFT JOIN FIN3.DL dl5 ON dl5.Code = vi.DLLevel5
                WHERE sl.Code = :sl_code AND v.Date >= :from_date AND vi.DLLevel4 = :dl4 {dl5_filter}
                ORDER BY v.Date DESC, v.Number DESC, vi.VoucherItemID DESC
            """), params).mappings().all()

            parsed = parse_foreign_dl4(dl4["Title"])
            reg_no = parsed["registration_no"]
            reg_cond = "OR p.Description LIKE :reg_like" if reg_no else ""
            p_params: dict[str, Any] = {"dl_id": int(dl4["DLID"]), "from_date": start}
            if reg_no:
                p_params["reg_like"] = f"%{reg_no}%"

            pay_rows = c.execute(text(f"""
                SELECT p.PaymentID, p.Number, p.Date, p.TotalOperationalCurrencyAmount AS Amt, p.Description,
                       p.SourceRef AS PaymentOrderID, po.Number AS PONumber, po.Date AS PODate
                FROM RPA3.Payment p
                LEFT JOIN RPA3.PaymentOrder po ON po.PaymentOrderID = p.SourceRef
                WHERE p.ApproveState = 3 AND p.Date >= :from_date
                  AND (p.CounterPartRef = :dl_id {reg_cond})
                ORDER BY p.Date DESC, p.PaymentID DESC
            """), p_params).mappings().all()

            f_att_docs: dict[int, dict[int, str]] = defaultdict(dict)
            f_note_docs: dict[str, dict[int, str]] = defaultdict(dict)
            for r in v_rows:
                vid = int(r["VoucherID"])
                f_att_docs[319].setdefault(vid, f"سند {_t(r['VoucherNumber'])} ({format_jalali_date(_as_date(r['Date'])) or ''})")

            f_payments: list[dict[str, Any]] = []
            for r in pay_rows:
                pid = int(r["PaymentID"])
                poid = int(r["PaymentOrderID"]) if r["PaymentOrderID"] is not None else None
                f_att_docs[468][pid] = f"پرداخت {_t(r['Number'])} ({format_jalali_date(_as_date(r['Date'])) or ''})"
                if poid:
                    lbl = f"دستور پرداخت {_t(r['PONumber'])} ({format_jalali_date(_as_date(r['PODate'])) or ''})"
                    f_att_docs[419][poid] = lbl
                    f_note_docs["PaymentOrder"][poid] = lbl
                f_payments.append({
                    "payment_id": pid,
                    "number": _t(r["Number"]),
                    "date_jalali": format_jalali_date(_as_date(r["Date"])) or "",
                    "amount_rial": float(r["Amt"] or 0),
                    "description": _t(r["Description"]),
                    "payment_order_id": poid,
                    "payment_order_number": _t(r["PONumber"]),
                    "attachments": [],
                })

            f_attachments, f_notes, f_att_by_key = self._load_notes_and_attachments(c, f_att_docs, f_note_docs)
            for p in f_payments:
                p_atts: list[dict[str, Any]] = []
                if p["payment_order_id"]:
                    p_atts.extend(f_att_by_key.get((419, p["payment_order_id"]), []))
                p_atts.extend(f_att_by_key.get((468, p["payment_id"]), []))
                p["attachments"] = p_atts

        return {
            "status": "success",
            "from_date_jalali": format_jalali_date(start),
            "order": {
                "dl4_code": _t(dl4["Code"]),
                "dl4_title": _t(dl4["Title"]),
                "dl5_code": code5,
                **parsed,
            },
            "vouchers": [{
                "voucher_number": _t(r["VoucherNumber"]),
                "date_jalali": format_jalali_date(_as_date(r["Date"])) or "",
                "debit_rial": float(r["Debit"] or 0),
                "credit_rial": float(r["Credit"] or 0),
                "dl5_code": _t(r["DLLevel5"]),
                "dl5_title": _t(r["DL5Title"]),
                "description": _t(r["Description"]),
            } for r in v_rows],
            "payments": f_payments,
            "attachments": f_attachments,
            "notes": f_notes,
        }

    # ------------------------------------------------------------------ Excel
    def workbook(self, scope: str = "all", from_date: date | None = None) -> BytesIO:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter

        head_fill = PatternFill("solid", fgColor="1F4E78")
        wb = Workbook()
        wb.remove(wb.active)

        def add_sheet(title: str, headers: list[str], rows: list[list[Any]], widths: list[int], money_cols: tuple[int, ...] = ()):
            ws = wb.create_sheet(title)
            ws.sheet_view.rightToLeft = True
            ws.append(headers)
            for cell in ws[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = head_fill
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            for row in rows:
                ws.append(row)
            for col_idx in money_cols:
                for row in ws.iter_rows(min_row=2, min_col=col_idx, max_col=col_idx):
                    for cell in row:
                        cell.number_format = "#,##0"
            for i, w in enumerate(widths, 1):
                ws.column_dimensions[get_column_letter(i)].width = w
            ws.freeze_panes = "A2"
            if rows:
                ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(rows) + 1}"
            return ws

        if scope in ("domestic", "all"):
            dom = self.domestic(from_date=from_date, only_prepaid=False)
            add_sheet(
                "پیش‌پرداخت داخلی (۵۱۱۰۰۲)",
                [
                    "کد تفصیلی", "نام تامین‌کننده", "مانده پیش‌پرداخت (ریال)", "جمع بدهکار (ریال)",
                    "جمع بستانکار (ریال)", "تعداد پرداخت", "مبلغ پرداختی (ریال)", "تعداد چک در جریان",
                    "مبلغ چک در جریان (ریال)", "شماره پیش‌فاکتورها", "تعداد سفارش", "مقدار سفارش",
                    "رسید دائم", "رسید موقت", "رسید ثبت‌حسابداری‌نشده", "فاکتور خرید", "مبلغ فاکتور (ریال)", "وضعیت",
                ],
                [
                    [
                        s["dl_code"], s["supplier_name"], s["balance_rial"], s["debit_rial"],
                        s["credit_rial"], s["payment_count"], s["payment_rial"], s["open_cheque_count"],
                        s["open_cheque_rial"], "، ".join(s["proforma_refs"]), s["order_count"], s["ordered_qty"],
                        s["permanent_receipt_count"], s["temp_receipt_count"], s["unposted_receipt_count"],
                        s["invoice_count"], s["invoice_rial"], s["status_label"],
                    ]
                    for s in dom["suppliers"]
                ],
                [14, 34, 20, 20, 20, 12, 20, 14, 20, 26, 12, 14, 12, 12, 18, 12, 20, 24],
                money_cols=(3, 4, 5, 7, 9, 17),
            )

            # شیت چک‌های در جریان تامین‌کنندگان پیش‌پرداخت‌دار
            prepaid_dl_ids = [s["dl_id"] for s in dom["suppliers"] if s["balance_rial"] > 0 and s["dl_id"] is not None]
            cheque_rows: list[list[Any]] = []
            if prepaid_dl_ids:
                start = from_date or year_start()
                with self.engine.connect() as c:
                    for r in c.execute(text(f"""
                        SELECT dl.Code AS DLCode, dl.Title AS DLTitle, pn.SerialNumber, pn.DueDate,
                               b.Name AS BankName, pn.Amount, pn.Description
                        FROM RPA3.PayableNote pn
                        JOIN FIN3.DL dl ON dl.DLID = pn.CounterPartRef
                        LEFT JOIN RPA3.Bank b ON b.BankID = pn.BankRef
                        WHERE pn.CounterPartRef IN ({_ids(prepaid_dl_ids)})
                          AND pn.AgreementDate >= :from_date
                          AND {_open_cheque_condition("pn")}
                        ORDER BY pn.DueDate ASC
                    """), {"from_date": start}).mappings().all():
                        cheque_rows.append([
                            _t(r["DLCode"]), _t(r["DLTitle"]), _t(r["SerialNumber"]),
                            format_jalali_date(_as_date(r["DueDate"])) or "", _t(r["BankName"]),
                            float(r["Amount"] or 0), "، ".join(extract_proforma_refs(r["Description"])), _t(r["Description"]),
                        ])
            add_sheet(
                "چک‌های در جریان تامین‌کنندگان",
                ["کد تفصیلی", "تامین‌کننده", "سریال چک", "سررسید", "بانک", "مبلغ (ریال)", "پیش‌فاکتور", "شرح"],
                cheque_rows,
                [14, 32, 16, 13, 18, 20, 22, 60],
                money_cols=(6,),
            )

        if scope in ("foreign", "all"):
            for_data = self.foreign(from_date=from_date, only_open=False)
            add_sheet(
                "سفارشات خارجی (۱۲۱۰۰۶)",
                [
                    "کد تفصیلی ۴", "شرح پرونده", "کد تفصیلی ۵", "ماده اولیه / کالا", "PI",
                    "ثبت سفارش", "وزن", "مبلغ ارزی", "ارز", "شرکت",
                    "پرداخت‌شده (بدهکار)", "تسویه‌شده (بستانکار)", "مانده پیش‌پرداخت (ریال)",
                    "اولین سند", "آخرین سند", "سن (روز)", "وضعیت",
                ],
                [
                    [
                        o["dl4_code"], o["dl4_title"], o["dl5_code"], o["dl5_title"], o["pi_number"],
                        o["registration_no"], o["weight_kg"], o["foreign_amount"], o["currency"], o["company"],
                        o["debit_rial"], o["credit_rial"], o["balance_rial"],
                        o["first_date_jalali"], o["last_date_jalali"], o["days_open"], o["status_label"],
                    ]
                    for o in for_data["orders"]
                ],
                [14, 48, 12, 32, 18, 14, 12, 14, 8, 10, 22, 22, 22, 13, 13, 10, 18],
                money_cols=(11, 12, 13),
            )

        out = BytesIO()
        wb.save(out)
        out.seek(0)
        return out

    # ---------------------------------------------- جزئیات یک سند تدارکات
    def procurement_document_detail(self, doc_type: str, doc_id: int) -> dict[str, Any]:
        """جزئیات کامل یک سند در زنجیره تدارکات (درخواست خرید، استعلام، پیش‌فاکتور، سفارش، رسید، فاکتور)."""
        doc_type = _t(doc_type)
        doc_labels = {
            "purchase_request": "درخواست خرید",
            "inquiry": "استعلام قیمت",
            "quotation": "پیش‌فاکتور / پیشنهاد",
            "order": "سفارش خرید",
            "receipt": "رسید انبار",
            "invoice": "فاکتور خرید",
        }
        if doc_type not in doc_labels:
            raise ValueError("نوع سند نامعتبر است")

        doc_id = int(doc_id)
        doc_type_label = doc_labels[doc_type]
        att_docs: dict[int, dict[int, str]] = defaultdict(dict)
        note_docs: dict[str, dict[int, str]] = defaultdict(dict)
        header: dict[str, Any] = {}
        items: list[dict[str, Any]] = []

        def _fmt_item(r: Any, *, date_col: str | None = None, price_override: float | None = None) -> dict[str, Any]:
            fee = float(r["Fee"] or 0) if "Fee" in r else 0.0
            price = float(r["Price"] or 0) if "Price" in r else (price_override or 0.0)
            net_price = float(r["NetPrice"] or 0) if "NetPrice" in r else price
            return {
                "row_number": int(r["RowNumber"] or 0),
                "part_code": _t(r["PartCode"]),
                "part_name": _t(r["PartName"]),
                "unit": _t(r["UnitName"]) or "عدد",
                "quantity": float(r["MajorUnitQuantity"] or r["Quantity"] or 0),
                "fee_rial": fee,
                "price_rial": price,
                "net_price_rial": net_price,
                "date_jalali": format_jalali_date(_as_date(r[date_col])) or "" if date_col and date_col in r else "",
                "description": _t(r["Description"]) if "Description" in r else "",
            }

        with self.engine.connect() as c:
            if doc_type == "purchase_request":
                h = c.execute(text("""
                    SELECT pr.PurchaseRequestID, pr.Number, pr.RequestDate, pr.State, pr.Description,
                           u.Name AS CreatorName
                    FROM PRC3.PurchaseRequest pr
                    LEFT JOIN SYS3.[User] u ON u.UserID = pr.Creator
                    WHERE pr.PurchaseRequestID = :id
                """), {"id": doc_id}).mappings().first()
                if not h:
                    raise ValueError("سند پیدا نشد")
                dt = format_jalali_date(_as_date(h["RequestDate"])) or ""
                num = _t(h["Number"])
                note_docs["PurchaseRequest"][doc_id] = f"درخواست خرید {num} ({dt})"
                header = {
                    "number": num,
                    "date_jalali": dt,
                    "secondary_date_label": "",
                    "secondary_date_jalali": "",
                    "state": int(h["State"]) if h["State"] is not None else None,
                    "state_label": {1: "ثبت‌شده", 2: "تأییدشده", 3: "در حال اقدام", 4: "نیمه‌تحویل", 5: "تکمیل‌شده", 7: "بسته‌شده"}.get(h["State"], f"وضعیت {h['State']}"),
                    "supplier_name": "",
                    "store_name": "",
                    "currency": "ریال",
                    "creator": _t(h["CreatorName"]),
                    "description": _t(h["Description"]),
                    "price_rial": 0.0,
                    "advance_rial": 0.0,
                    "additions_rial": 0.0,
                    "deductions_rial": 0.0,
                    "net_price_rial": 0.0,
                }
                i_rows = c.execute(text("""
                    SELECT pri.RowNumber, pt.Code AS PartCode, pt.Name AS PartName, un.Name AS UnitName,
                           pri.Quantity, pri.MajorUnitQuantity, pri.Fee, pri.Price, pri.DemandDate, pri.Description
                    FROM PRC3.PurchaseRequestItem pri
                    LEFT JOIN PRC3.PurchaseItem pi ON pi.PurchaseItemID = pri.PurchaseItemRef
                    LEFT JOIN LGS3.Part pt ON pt.PartID = pi.PartRef
                    LEFT JOIN GNR3.Unit un ON un.UnitID = COALESCE(pri.UnitRef, pt.MajorUnitRef)
                    WHERE pri.PurchaseRequestRef = :id
                    ORDER BY pri.RowNumber
                """), {"id": doc_id}).mappings().all()
                items = [_fmt_item(r, date_col="DemandDate") for r in i_rows]

            elif doc_type == "inquiry":
                h = c.execute(text("""
                    SELECT i.InquiryID, i.Number, i.InquiryDate, i.InquiryDeadLineDate, i.State, i.Description,
                           u.Name AS CreatorName
                    FROM PRC3.Inquiry i
                    LEFT JOIN SYS3.[User] u ON u.UserID = i.Creator
                    WHERE i.InquiryID = :id
                """), {"id": doc_id}).mappings().first()
                if not h:
                    raise ValueError("سند پیدا نشد")
                dt = format_jalali_date(_as_date(h["InquiryDate"])) or ""
                num = _t(h["Number"])
                lbl = f"استعلام {num} ({dt})"
                att_docs[713][doc_id] = lbl
                note_docs["Inquiry"][doc_id] = lbl
                header = {
                    "number": num,
                    "date_jalali": dt,
                    "secondary_date_label": "مهلت استعلام",
                    "secondary_date_jalali": format_jalali_date(_as_date(h["InquiryDeadLineDate"])) or "",
                    "state": int(h["State"]) if h["State"] is not None else None,
                    "state_label": {1: "ثبت‌شده", 3: "تأییدشده", 7: "بسته‌شده", 8: "تبدیل‌شده"}.get(h["State"], f"وضعیت {h['State']}"),
                    "supplier_name": "",
                    "store_name": "",
                    "currency": "ریال",
                    "creator": _t(h["CreatorName"]),
                    "description": _t(h["Description"]),
                    "price_rial": 0.0,
                    "advance_rial": 0.0,
                    "additions_rial": 0.0,
                    "deductions_rial": 0.0,
                    "net_price_rial": 0.0,
                }
                i_rows = c.execute(text("""
                    SELECT ii.RowNumber, pt.Code AS PartCode, pt.Name AS PartName, un.Name AS UnitName,
                           ii.Quantity, ii.MajorUnitQuantity, ii.Description
                    FROM PRC3.InquiryItem ii
                    LEFT JOIN PRC3.PurchaseItem pi ON pi.PurchaseItemID = ii.PurchaseItemRef
                    LEFT JOIN LGS3.Part pt ON pt.PartID = pi.PartRef
                    LEFT JOIN GNR3.Unit un ON un.UnitID = COALESCE(ii.UnitRef, pt.MajorUnitRef)
                    WHERE ii.InquiryRef = :id
                    ORDER BY ii.RowNumber
                """), {"id": doc_id}).mappings().all()
                items = [_fmt_item(r) for r in i_rows]

            elif doc_type == "quotation":
                h = c.execute(text("""
                    SELECT q.QuotationID, q.Number, q.QuotationDate, q.ExpirationDate, q.State,
                           q.Price, q.AdvancePaymentAmount, q.Additions, q.Deductions, q.NetPrice, q.Description,
                           COALESCE(NULLIF(p.CompanyName, N''), NULLIF(p.FullName, N''), N'') AS SupplierName,
                           ISNULL(cur.Title, N'ریال') AS CurrencyTitle,
                           u.Name AS CreatorName
                    FROM PRC3.Quotation q
                    LEFT JOIN PRC3.Supplier s ON s.SupplierID = q.SupplierRef
                    LEFT JOIN GNR3.Party p ON p.PartyID = s.PartyRef
                    LEFT JOIN GNR3.Currency cur ON cur.CurrencyID = q.CurrencyRef
                    LEFT JOIN SYS3.[User] u ON u.UserID = q.Creator
                    WHERE q.QuotationID = :id
                """), {"id": doc_id}).mappings().first()
                if not h:
                    raise ValueError("سند پیدا نشد")
                dt = format_jalali_date(_as_date(h["QuotationDate"])) or ""
                num = _t(h["Number"])
                lbl = f"پیش‌فاکتور {num} ({dt})"
                att_docs[735][doc_id] = lbl
                note_docs["Quotation"][doc_id] = lbl
                header = {
                    "number": num,
                    "date_jalali": dt,
                    "secondary_date_label": "تاریخ اعتبار",
                    "secondary_date_jalali": format_jalali_date(_as_date(h["ExpirationDate"])) or "",
                    "state": int(h["State"]) if h["State"] is not None else None,
                    "state_label": {1: "پیش‌نویس", 3: "ثبت / تأییدشده", 7: "بسته‌شده", 8: "تبدیل به سفارش"}.get(h["State"], f"وضعیت {h['State']}"),
                    "supplier_name": _t(h["SupplierName"]),
                    "store_name": "",
                    "currency": _t(h["CurrencyTitle"]) or "ریال",
                    "creator": _t(h["CreatorName"]),
                    "description": _t(h["Description"]),
                    "price_rial": float(h["Price"] or 0),
                    "advance_rial": float(h["AdvancePaymentAmount"] or 0),
                    "additions_rial": float(h["Additions"] or 0),
                    "deductions_rial": float(h["Deductions"] or 0),
                    "net_price_rial": float(h["NetPrice"] or 0),
                }
                i_rows = c.execute(text("""
                    SELECT qi.RowNumber, pt.Code AS PartCode, pt.Name AS PartName, un.Name AS UnitName,
                           qi.Quantity, qi.MajorUnitQuantity, qi.Fee, qi.Price, qi.NetPrice, qi.DeliveryDeadline, qi.Description
                    FROM PRC3.QuotationItem qi
                    LEFT JOIN PRC3.PurchaseItem pi ON pi.PurchaseItemID = qi.PurchaseItemRef
                    LEFT JOIN LGS3.Part pt ON pt.PartID = pi.PartRef
                    LEFT JOIN GNR3.Unit un ON un.UnitID = COALESCE(qi.UnitRef, pt.MajorUnitRef)
                    WHERE qi.QuotationRef = :id
                    ORDER BY qi.RowNumber
                """), {"id": doc_id}).mappings().all()
                items = [_fmt_item(r, date_col="DeliveryDeadline") for r in i_rows]

            elif doc_type == "order":
                h = c.execute(text("""
                    SELECT o.OrderID, o.Number, o.OrderDate, o.State,
                           o.Price, o.AdvancePaymentAmount, o.Additions, o.Deductions, o.NetPrice, o.Description,
                           COALESCE(NULLIF(p.CompanyName, N''), NULLIF(p.FullName, N''), N'') AS SupplierName,
                           ISNULL(cur.Title, N'ریال') AS CurrencyTitle,
                           u.Name AS CreatorName
                    FROM PRC3.[Order] o
                    LEFT JOIN PRC3.Supplier s ON s.SupplierID = o.SupplierRef
                    LEFT JOIN GNR3.Party p ON p.PartyID = s.PartyRef
                    LEFT JOIN GNR3.Currency cur ON cur.CurrencyID = o.CurrencyRef
                    LEFT JOIN SYS3.[User] u ON u.UserID = o.Creator
                    WHERE o.OrderID = :id
                """), {"id": doc_id}).mappings().first()
                if not h:
                    raise ValueError("سند پیدا نشد")
                dt = format_jalali_date(_as_date(h["OrderDate"])) or ""
                num = _t(h["Number"])
                note_docs["PurchaseOrder"][doc_id] = f"سفارش خرید {num} ({dt})"
                header = {
                    "number": num,
                    "date_jalali": dt,
                    "secondary_date_label": "",
                    "secondary_date_jalali": "",
                    "state": int(h["State"]) if h["State"] is not None else None,
                    "state_label": {1: "پیش‌نویس", 3: "ثبت‌شده", 4: "باز / نیمه‌تحویل", 7: "تکمیل / بسته‌شده"}.get(h["State"], f"وضعیت {h['State']}"),
                    "supplier_name": _t(h["SupplierName"]),
                    "store_name": "",
                    "currency": _t(h["CurrencyTitle"]) or "ریال",
                    "creator": _t(h["CreatorName"]),
                    "description": _t(h["Description"]),
                    "price_rial": float(h["Price"] or 0),
                    "advance_rial": float(h["AdvancePaymentAmount"] or 0),
                    "additions_rial": float(h["Additions"] or 0),
                    "deductions_rial": float(h["Deductions"] or 0),
                    "net_price_rial": float(h["NetPrice"] or 0),
                }
                i_rows = c.execute(text("""
                    SELECT oi.RowNumber, pt.Code AS PartCode, pt.Name AS PartName, un.Name AS UnitName,
                           oi.Quantity, oi.MajorUnitQuantity, oi.Fee, oi.Price, oi.NetPrice, oi.Description
                    FROM PRC3.OrderItem oi
                    LEFT JOIN PRC3.PurchaseItem pi ON pi.PurchaseItemID = oi.PurchaseItemRef
                    LEFT JOIN LGS3.Part pt ON pt.PartID = pi.PartRef
                    LEFT JOIN GNR3.Unit un ON un.UnitID = COALESCE(oi.UnitRef, pt.MajorUnitRef)
                    WHERE oi.OrderRef = :id
                    ORDER BY oi.RowNumber
                """), {"id": doc_id}).mappings().all()
                items = [_fmt_item(r) for r in i_rows]

            elif doc_type == "receipt":
                h = c.execute(text("""
                    SELECT v.InventoryVoucherID, v.Number, v.Date, v.State, v.AccountingState, v.PricingState,
                           sp.Name AS VoucherTitle, s.Name AS StoreName,
                           v.CounterpartEntityText, v.Description, u.Name AS CreatorName
                    FROM LGS3.vwInventoryVoucherWithAllStates v
                    JOIN LGS3.InventoryVoucherSpecification sp ON sp.InventoryVoucherSpecificationID = v.InventoryVoucherSpecificationRef
                    JOIN LGS3.Store s ON s.StoreID = v.StoreRef
                    LEFT JOIN SYS3.[User] u ON u.UserID = v.Creator
                    WHERE v.InventoryVoucherID = :id
                """), {"id": doc_id}).mappings().first()
                if not h:
                    raise ValueError("سند پیدا نشد")
                dt = format_jalali_date(_as_date(h["Date"])) or ""
                num = _t(h["Number"])
                note_docs["InventoryVoucher"][doc_id] = f"رسید انبار {num} ({dt})"
                i_rows = c.execute(text("""
                    SELECT ivi.RowNumber, pt.Code AS PartCode, pt.Name AS PartName, un.Name AS UnitName,
                           ivi.Quantity, ivi.MajorUnitQuantity,
                           CASE WHEN ivi.Quantity > 0 AND ip.Price IS NOT NULL THEN ip.Price / ivi.Quantity ELSE 0 END AS Fee,
                           ISNULL(ip.Price, 0) AS Price, ISNULL(ip.Price, 0) AS NetPrice,
                           ivi.Description
                    FROM LGS3.InventoryVoucherItem ivi
                    LEFT JOIN LGS3.Part pt ON pt.PartID = ivi.PartRef
                    LEFT JOIN GNR3.Unit un ON un.UnitID = COALESCE(ivi.UnitRef, pt.MajorUnitRef)
                    LEFT JOIN LGS3.ItemPrice ip ON ip.InventoryVoucherItemRef = ivi.InventoryVoucherItemID
                    WHERE ivi.InventoryVoucherRef = :id
                    ORDER BY ivi.RowNumber
                """), {"id": doc_id}).mappings().all()
                items = [_fmt_item(r) for r in i_rows]
                tot_price = sum(it["net_price_rial"] for it in items)
                acc_lbl = {1: "ثبت حسابداری نشده", 2: "ثبت حسابداری شده", 3: "ناقص"}.get(h["AccountingState"], "")
                header = {
                    "number": num,
                    "date_jalali": dt,
                    "secondary_date_label": "نوع سند انبار",
                    "secondary_date_jalali": _t(h["VoucherTitle"]),
                    "state": int(h["State"]) if h["State"] is not None else None,
                    "state_label": f"{'تأییدشده' if h['State'] == 2 else 'ثبت‌شده'}{(' · ' + acc_lbl) if acc_lbl else ''}",
                    "supplier_name": _t(h["CounterpartEntityText"]),
                    "store_name": _t(h["StoreName"]),
                    "currency": "ریال",
                    "creator": _t(h["CreatorName"]),
                    "description": _t(h["Description"]),
                    "price_rial": tot_price,
                    "advance_rial": 0.0,
                    "additions_rial": 0.0,
                    "deductions_rial": 0.0,
                    "net_price_rial": tot_price,
                }

            elif doc_type == "invoice":
                h = c.execute(text("""
                    SELECT i.InvoiceID, i.Number, i.InvoiceDate, i.IssuanceDate, i.State,
                           i.Price, i.Additions, i.Deductions, i.NetPrice, i.Description,
                           COALESCE(NULLIF(p.CompanyName, N''), NULLIF(p.FullName, N''), N'') AS SupplierName,
                           ISNULL(cur.Title, N'ریال') AS CurrencyTitle,
                           u.Name AS CreatorName
                    FROM PRC3.Invoice i
                    LEFT JOIN PRC3.Supplier s ON s.SupplierID = i.SupplierRef
                    LEFT JOIN GNR3.Party p ON p.PartyID = s.PartyRef
                    LEFT JOIN GNR3.Currency cur ON cur.CurrencyID = i.CurrencyRef
                    LEFT JOIN SYS3.[User] u ON u.UserID = i.Creator
                    WHERE i.InvoiceID = :id
                """), {"id": doc_id}).mappings().first()
                if not h:
                    raise ValueError("سند پیدا نشد")
                dt = format_jalali_date(_as_date(h["InvoiceDate"])) or ""
                num = _t(h["Number"])
                att_docs[747][doc_id] = f"فاکتور خرید {num} ({dt})"
                header = {
                    "number": num,
                    "date_jalali": dt,
                    "secondary_date_label": "تاریخ صدور",
                    "secondary_date_jalali": format_jalali_date(_as_date(h["IssuanceDate"])) or "",
                    "state": int(h["State"]) if h["State"] is not None else None,
                    "state_label": {1: "ثبت‌شده", 3: "قطعی / تأییدشده", 4: "باطل‌شده"}.get(h["State"], f"وضعیت {h['State']}"),
                    "supplier_name": _t(h["SupplierName"]),
                    "store_name": "",
                    "currency": _t(h["CurrencyTitle"]) or "ریال",
                    "creator": _t(h["CreatorName"]),
                    "description": _t(h["Description"]),
                    "price_rial": float(h["Price"] or 0),
                    "advance_rial": 0.0,
                    "additions_rial": float(h["Additions"] or 0),
                    "deductions_rial": float(h["Deductions"] or 0),
                    "net_price_rial": float(h["NetPrice"] or 0),
                }
                i_rows = c.execute(text("""
                    SELECT ii.RowNumber, pt.Code AS PartCode, pt.Name AS PartName, un.Name AS UnitName,
                           ii.Quantity, ii.MajorUnitQuantity, ii.Fee, ii.Price, ii.NetPrice, ii.Description
                    FROM PRC3.InvoiceItem ii
                    LEFT JOIN PRC3.PurchaseItem pi ON pi.PurchaseItemID = ii.PurchaseItemRef
                    LEFT JOIN LGS3.Part pt ON pt.PartID = pi.PartRef
                    LEFT JOIN GNR3.Unit un ON un.UnitID = COALESCE(ii.UnitRef, pt.MajorUnitRef)
                    WHERE ii.InvoiceRef = :id
                    ORDER BY ii.RowNumber
                """), {"id": doc_id}).mappings().all()
                items = [_fmt_item(r) for r in i_rows]

            attachments, notes, _ = self._load_notes_and_attachments(c, att_docs, note_docs)

        return {
            "status": "success",
            "doc_type": doc_type,
            "doc_type_label": doc_type_label,
            "doc_id": doc_id,
            "header": header,
            "items": items,
            "attachments": attachments,
            "notes": notes,
        }
