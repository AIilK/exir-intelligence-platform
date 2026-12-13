"""ایمپورت شماره‌های تکمیل‌شده سرپرست‌ها و ویزیتورهای هیبرید از اکسل به جدول recipients (whatsapp.db).

- فایل اکسل استاندارد (reports/missing_hybrid_phones.xlsx) دارای دو شیت است:
  ۱) «سرپرست‌های بدون شماره» -> kind="supervisor"
  ۲) «ویزیتورهای بدون شماره» -> kind="visitor"
- خروجی فقط آمار پاکسازی‌شده (تعدادها) را برمی‌گرداند و هرگز نام یا شماره موبایل را چاپ نمی‌کند.
"""

from __future__ import annotations

import re
from io import BytesIO
from pathlib import Path
from typing import Any, Callable

from app.services.whatsapp import store
from app.services.whatsapp.waha_client import normalize_mobile

_OPT_OUT_KEYWORDS = ("نداریم", "رفت", "ترک کار", "حذف", "خروج", "غیرفعال", "نیازی نیست")
_DEFER_KEYWORDS = ("بعدا", "بعداً")


def _norm(s: Any) -> str:
    return " ".join(str(s or "").replace("ي", "ی").replace("ك", "ک").replace("‌", " ").replace("\xa0", " ").split())


def _bkey(s: Any) -> str:
    return re.sub(r"^هیبریدی(?= )", "هیبرید", _norm(s))


def _pname(s: Any) -> str:
    t = _norm(s).translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))
    t = re.sub(r"[-/]?\s*0?9\d{9}", " ", t)
    return " ".join(re.sub(r"[-/]", " ", t).split())


def _sheet_kind(title: str) -> str | None:
    t = _norm(title)
    if "سرپرست" in t:
        return "supervisor"
    if "ویزیتور" in t:
        return "visitor"
    return None


def _col_map(headers: list[Any]) -> dict[str, int]:
    idx: dict[str, int] = {}
    for i, raw in enumerate(headers):
        h = _norm(raw)
        if "شناسه" in h or "ID" in h.upper():
            idx.setdefault("ref", i)
        elif "موبایل" in h or "شماره" in h:
            idx.setdefault("phone", i)
        elif "توضیح" in h:
            idx.setdefault("note", i)
        elif "شعبه" in h:
            idx.setdefault("branch", i)
        elif h.startswith("نام"):
            idx.setdefault("name", i)
    return idx


def _cell(row: tuple[Any, ...], pos: int | None) -> str:
    if pos is None or pos >= len(row) or row[pos] is None:
        return ""
    val = row[pos]
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return str(val).strip()


def import_phones_excel(
    source: str | Path | bytes,
    *,
    dry_run: bool = False,
    visitor_lookup: Callable[[str, str], str | None] | None = None,
) -> dict[str, Any]:
    """خواندن اکسل تکمیل‌شده و ذخیره در recipients.

    visitor_lookup(branch, clean_name) -> visitor_id | None:
      برای ردیف سرپرستی که در توضیحات نوشته «شده ویزیتور»، شناسه ویزیتور هم‌نام در همان شعبه را می‌گیرد.
    """
    from openpyxl import load_workbook

    stream = BytesIO(source) if isinstance(source, (bytes, bytearray)) else str(source)
    wb = load_workbook(stream, read_only=True, data_only=True)
    summary: dict[str, Any] = {
        "dry_run": dry_run,
        "sheets_processed": 0,
        "imported": 0,
        "imported_supervisors": 0,
        "imported_visitors": 0,
        "role_changed_to_visitor": 0,
        "opted_out": 0,
        "skipped_pending": 0,
        "invalid_count": 0,
        "invalid_rows": [],
    }
    try:
        for sheet_name in wb.sheetnames:
            kind = _sheet_kind(sheet_name)
            if not kind:
                continue
            ws = wb[sheet_name]
            rows_iter = ws.iter_rows(values_only=True)
            headers = list(next(rows_iter, ()))
            cols = _col_map(headers)
            if "ref" not in cols or "phone" not in cols:
                continue
            summary["sheets_processed"] += 1
            for row_num, row in enumerate(rows_iter, start=2):
                ref = _cell(row, cols["ref"])
                if not ref:
                    continue
                name = _cell(row, cols.get("name")) or None
                branch = _cell(row, cols.get("branch"))
                raw_phone = _cell(row, cols["phone"])
                note = _cell(row, cols.get("note")) or None
                norm_note = _norm(note)

                if raw_phone:
                    phone = normalize_mobile(raw_phone)
                    if not phone:
                        summary["invalid_count"] += 1
                        summary["invalid_rows"].append({"sheet_kind": kind, "row": row_num, "ref": ref})
                        continue
                    if kind == "supervisor" and "شده ویزیتور" in norm_note:
                        summary["role_changed_to_visitor"] += 1
                        if not dry_run:
                            store.upsert_recipient("supervisor", ref, name, None, True, note)
                        vref = visitor_lookup(branch, name or "") if (visitor_lookup and name) else None
                        target_ref = str(vref) if vref else f"by_name:{_bkey(branch)}:{_pname(name)}"
                        if not dry_run:
                            store.upsert_recipient("visitor", target_ref, name, phone, False, note)
                        summary["opted_out"] += 1
                        summary["imported"] += 1
                        summary["imported_visitors"] += 1
                        continue
                    if not dry_run:
                        store.upsert_recipient(kind, ref, name, phone, False, note)
                    summary["imported"] += 1
                    summary[f"imported_{kind}s"] += 1
                else:
                    if norm_note and any(k in norm_note for k in _OPT_OUT_KEYWORDS) and not any(k in norm_note for k in _DEFER_KEYWORDS):
                        if not dry_run:
                            store.upsert_recipient(kind, ref, name, None, True, note)
                        summary["opted_out"] += 1
                    else:
                        summary["skipped_pending"] += 1
    finally:
        wb.close()
    return summary
