"""خروجی اکسل کامل همه شعبه‌های هیبرید، سرپرست‌ها و ویزیتورها برای ممیزی کارشناس فروش.

شامل: نام در کارآمد/داشبورد، نام نمایشی در پیام واتساپ (نام + نام خانوادگی)، شعبه هیبرید، شهر،
سرپرست (برای ویزیتورها)، کد، شناسه (ID)، وضعیت فعالیت، آخرین فعالیت، شماره موبایل فعلی، منبع شماره،
وضعیت ارسال فعلی و ستون‌های زرد اصلاح/حذف.

اجرا از پوشه backend:
  ..\.venv\Scripts\python.exe scripts\export_hybrid_recipients_audit.py
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services import excel_reports_service
from app.services.whatsapp import store
from app.services.whatsapp.composer import (
    KaramadSource,
    PhoneResolver,
    _bkey,
    _match_karamad_person,
    _norm,
    _pname,
    clean_name,
    format_person_name,
)

SOURCE_LABELS = {
    "recipients_db": "دفترچه واتساپ / اکسل تکمیلی",
    "karamad_mobile": "موبایل کارآمد (جدول سرپرست/ویزیتور)",
    "name_mobile": "شماره داخل نام در کارآمد",
    "tblUser_ref": "کاربران کارآمد (UserRef)",
    "tblUser_name": "کاربران کارآمد (نام)",
    "tblPR_Employee_dl": "پرسنلی کارآمد (کد تفصیلی)",
    "tblPR_Employee_user_att": "پرسنلی کارآمد (اتصال کاربر)",
    "tblPR_Employee_user_name": "پرسنلی کارآمد (نام کاربر)",
    "tblPR_Employee_name": "پرسنلی کارآمد (نام)",
    "opted_out": "لغو ارسال (opt-out)",
    "missing": "ندارد",
}


def _display_09(phone_98: str | None) -> str:
    if not phone_98:
        return ""
    s = str(phone_98).strip()
    if s.startswith("98") and len(s) == 12:
        return "0" + s[2:]
    return s


def _style_sheet(ws, headers: list[str], rows: list[list[Any]], widths: list[int], *, phone_col: int | None = None,
                 status_col: int | None = None, yellow_cols: tuple[int, ...] = (), note: str | None = None) -> None:
    ws.sheet_view.rightToLeft = True
    start = 1
    if note:
        ws.append([note])
        ws["A1"].font = Font(italic=True, color="444444", size=10)
        start = 2
    ws.append(headers)
    head_fill = PatternFill("solid", fgColor="1F4E78")
    head_font = Font(bold=True, color="FFFFFF")
    for c in ws[start]:
        c.fill = head_fill
        c.font = head_font
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[start].height = 32

    fill_ok = PatternFill("solid", fgColor="E2EFDA")
    fill_miss = PatternFill("solid", fgColor="FFF2CC")
    fill_stop = PatternFill("solid", fgColor="FCE4D6")
    fill_yellow = PatternFill("solid", fgColor="FFF9DB")

    for r in rows:
        ws.append(r)
        row_idx = ws.max_row
        st_val = str(r[status_col - 1]) if status_col else ""
        row_fill = None
        if st_val == "ارسال می‌شود":
            row_fill = fill_ok
        elif st_val == "بدون شماره":
            row_fill = fill_miss
        elif "لغو" in st_val or "غیرفعال" in st_val:
            row_fill = fill_stop
        if row_fill:
            for col_i in range(1, len(headers) + 1):
                ws.cell(row=row_idx, column=col_i).fill = row_fill
        for col_i in yellow_cols:
            ws.cell(row=row_idx, column=col_i).fill = fill_yellow
        if phone_col:
            c = ws.cell(row=row_idx, column=phone_col)
            c.number_format = "@"
            c.alignment = Alignment(horizontal="center")

    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = ws.cell(row=start + 1, column=2)
    ws.auto_filter.ref = f"A{start}:{get_column_letter(len(headers))}{max(ws.max_row, start + 1)}"


def build_audit_workbook(out_path: Path) -> dict[str, Any]:
    df, dt = excel_reports_service.default_range()
    data = excel_reports_service.load(df, dt, upcoming_days=14)
    people = data["people"]

    src = KaramadSource()
    resolver = PhoneResolver(src)
    k_branches = src.branches()
    k_sups = src.supervisors()
    k_visitors = src.visitors()
    sup_ov = store.recipient_overrides("supervisor")
    vis_ov = store.recipient_overrides("visitor")

    branch_city: dict[str, str] = {}
    for row in list(people.get("branches") or []) + list(people.get("sellers") or []):
        b = _bkey(row.get("branch") or row.get("label") or row.get("key"))
        if b and row.get("city") and row.get("city") != "—":
            branch_city.setdefault(b, str(row["city"]))

    # ---- ۱) سرپرستان هیبرید (اتحاد داشبورد + کارآمد) ----
    sup_rows: list[dict[str, Any]] = []
    seen_sups: set[tuple[str, str]] = set()
    seen_ksup_ids: set[int] = set()

    for s in people.get("supervisors") or []:
        branch = s.get("branch") or ""
        if "هیبرید" not in _norm(branch):
            continue
        label = str(s.get("label") or s.get("key") or "")
        sig = (_bkey(branch), _pname(label))
        if sig in seen_sups:
            continue
        seen_sups.add(sig)
        ks = _match_karamad_person(k_sups, branch=branch, label=label)
        if ks and ks.get("id") is not None:
            seen_ksup_ids.add(int(ks["id"]))
        ref = str(ks["id"]) if ks and ks.get("id") is not None else label
        phone, opted, origin = resolver.resolve(
            "supervisor",
            ref,
            branch=branch,
            raw_name=ks.get("name") if ks else label,
            raw_mobile=ks.get("mobile") if ks else None,
            dl_ref=ks.get("dl_ref") if ks else None,
            overrides=sup_ov,
        )
        ov = sup_ov.get(("supervisor", ref)) or sup_ov.get(("supervisor", f"by_name:{_bkey(branch)}:{_pname(label)}")) or {}
        inactive = bool(s.get("inactive"))
        send_status = "لغو ارسال (opt-out)" if opted else ("غیرفعال (ارسال نمی‌شود)" if inactive else ("ارسال می‌شود" if phone else "بدون شماره"))
        act_status = "غیرفعال (۹۰ روز بدون فعالیت)" if inactive else "فعال"
        sup_rows.append({
            "branch": branch,
            "city": s.get("city") or branch_city.get(_bkey(branch), "—"),
            "raw_name": clean_name(label),
            "display_name": format_person_name(label, dl_ref=ks.get("dl_ref") if ks else None, resolver=resolver),
            "code": ks.get("code") if ks else "",
            "ref": ref,
            "activity": act_status,
            "last_date": (people.get("supervisor_last_activity") or {}).get(str(s.get("key"))) or "",
            "phone": _display_09(phone),
            "source": SOURCE_LABELS.get(origin, origin),
            "send_status": send_status,
            "note": ov.get("note") or "",
        })

    for ks in k_sups:
        if ks.get("id") is not None and int(ks["id"]) in seen_ksup_ids:
            continue
        branch = ks.get("branch") or ""
        if "هیبرید" not in _norm(branch):
            continue
        label = str(ks.get("name") or "")
        sig = (_bkey(branch), _pname(label))
        if sig in seen_sups:
            continue
        seen_sups.add(sig)
        ref = str(ks["id"])
        phone, opted, origin = resolver.resolve(
            "supervisor",
            ref,
            branch=branch,
            raw_name=label,
            raw_mobile=ks.get("mobile"),
            dl_ref=ks.get("dl_ref"),
            overrides=sup_ov,
        )
        ov = sup_ov.get(("supervisor", ref)) or {}
        send_status = "لغو ارسال (opt-out)" if opted else ("فقط در کارآمد (بدون فروش در بازه)" if phone else "بدون شماره")
        sup_rows.append({
            "branch": branch,
            "city": branch_city.get(_bkey(branch), "—"),
            "raw_name": clean_name(label),
            "display_name": format_person_name(label, dl_ref=ks.get("dl_ref"), resolver=resolver),
            "code": ks.get("code") or "",
            "ref": ref,
            "activity": "فقط در کارآمد (بدون تیم فروش در بازه)",
            "last_date": "",
            "phone": _display_09(phone),
            "source": SOURCE_LABELS.get(origin, origin),
            "send_status": send_status,
            "note": ov.get("note") or "",
        })

    sup_rows.sort(key=lambda r: (r["branch"], r["send_status"], r["display_name"]))

    # ---- ۲) ویزیتورهای هیبرید (اتحاد داشبورد + کارآمد) ----
    vis_rows: list[dict[str, Any]] = []
    seen_vkeys: set[str] = set()
    seen_kvis_ids: set[int] = set()
    seen_vis_sig: set[tuple[str, str]] = set()
    sup_by_id = {int(s["id"]): clean_name(s.get("name")) for s in k_sups if s.get("id") is not None}

    active_vis_keys = {str(v.get("key") or "") for v in list(people.get("sellers") or []) + list(people.get("listed_idle") or [])}
    vis_pool = list(people.get("sellers") or []) + list(people.get("listed_idle") or []) + list(people.get("idle") or [])
    for v in vis_pool:
        branch = v.get("branch") or ""
        if "هیبرید" not in _norm(branch):
            continue
        vkey = str(v.get("key") or "")
        if vkey in seen_vkeys:
            continue
        seen_vkeys.add(vkey)
        label = str(v.get("label") or vkey)
        kv = _match_karamad_person(k_visitors, seller_key=vkey if not v.get("listed_only") else None, branch=branch, label=label)
        if kv and kv.get("id") is not None:
            seen_kvis_ids.add(int(kv["id"]))
        seen_vis_sig.add((_bkey(branch), _pname(label)))
        ref = str(kv["id"]) if kv and kv.get("id") is not None else vkey
        phone, opted, origin = resolver.resolve(
            "visitor",
            ref,
            branch=branch,
            raw_name=kv.get("name") if kv else label,
            raw_mobile=kv.get("mobile") if kv else None,
            dl_ref=kv.get("dl_ref") if kv else None,
            user_ref=kv.get("user_ref") if kv else None,
            overrides=vis_ov,
        )
        ov = vis_ov.get(("visitor", ref)) or vis_ov.get(("visitor", f"by_name:{_bkey(branch)}:{_pname(label)}")) or {}
        inactive = bool(v.get("inactive"))
        in_send_pool = vkey in active_vis_keys
        if opted:
            send_status = "لغو ارسال (opt-out)"
        elif inactive:
            send_status = "غیرفعال (ارسال نمی‌شود)"
        elif not in_send_pool:
            send_status = "بدون فروش در ماه (ارسال مستقیم ندارد)" if phone else "بدون شماره"
        else:
            send_status = "ارسال می‌شود" if phone else "بدون شماره"
        vis_rows.append({
            "branch": branch,
            "city": v.get("city") or branch_city.get(_bkey(branch), "—"),
            "supervisor": format_person_name(v.get("supervisor") or "—", resolver=resolver) if v.get("supervisor") else "—",
            "raw_name": clean_name(label),
            "display_name": format_person_name(label, dl_ref=kv.get("dl_ref") if kv else None, resolver=resolver),
            "code": v.get("seller_code") or (kv.get("code") if kv else ""),
            "ref": ref,
            "activity": v.get("status") or ("غیرفعال" if inactive else "فعال"),
            "last_date": v.get("last_date") or (people.get("last_activity") or {}).get(vkey) or "",
            "phone": _display_09(phone),
            "source": SOURCE_LABELS.get(origin, origin),
            "send_status": send_status,
            "note": ov.get("note") or "",
        })

    for kv in k_visitors:
        if kv.get("id") is not None and int(kv["id"]) in seen_kvis_ids:
            continue
        branch = kv.get("branch") or ""
        if "هیبرید" not in _norm(branch):
            continue
        label = str(kv.get("name") or "")
        sig = (_bkey(branch), _pname(label))
        if sig in seen_vis_sig:
            continue
        seen_vis_sig.add(sig)
        ref = str(kv["id"])
        phone, opted, origin = resolver.resolve(
            "visitor",
            ref,
            branch=branch,
            raw_name=label,
            raw_mobile=kv.get("mobile"),
            dl_ref=kv.get("dl_ref"),
            user_ref=kv.get("user_ref"),
            overrides=vis_ov,
        )
        ov = vis_ov.get(("visitor", ref)) or vis_ov.get(("visitor", f"by_name:{_bkey(branch)}:{_pname(label)}")) or {}
        send_status = "لغو ارسال (opt-out)" if opted else ("فقط در کارآمد (بدون فروش در بازه)" if phone else "بدون شماره")
        vis_rows.append({
            "branch": branch,
            "city": branch_city.get(_bkey(branch), "—"),
            "supervisor": "—",
            "raw_name": clean_name(label),
            "display_name": format_person_name(label, dl_ref=kv.get("dl_ref"), resolver=resolver),
            "code": kv.get("code") or "",
            "ref": ref,
            "activity": "فقط در کارآمد (بدون فروش/لیست اخیر)",
            "last_date": "",
            "phone": _display_09(phone),
            "source": SOURCE_LABELS.get(origin, origin),
            "send_status": send_status,
            "note": ov.get("note") or "",
        })

    vis_rows.sort(key=lambda r: (r["branch"], r["send_status"], r["display_name"]))

    # ---- ۳) خلاصه شعب هیبرید ----
    branch_map: dict[str, dict[str, Any]] = {}
    for b in k_branches:
        bname = str(b.get("name") or "")
        if "هیبرید" in _norm(bname):
            branch_map[_bkey(bname)] = {
                "branch": bname,
                "city": branch_city.get(_bkey(bname), "—"),
                "sup_total": 0, "sup_send": 0, "sup_miss": 0, "sup_stop": 0,
                "vis_total": 0, "vis_send": 0, "vis_miss": 0, "vis_stop": 0,
            }
    for r in sup_rows:
        slot = branch_map.setdefault(_bkey(r["branch"]), {
            "branch": r["branch"], "city": r["city"],
            "sup_total": 0, "sup_send": 0, "sup_miss": 0, "sup_stop": 0,
            "vis_total": 0, "vis_send": 0, "vis_miss": 0, "vis_stop": 0,
        })
        slot["sup_total"] += 1
        if r["send_status"] == "ارسال می‌شود":
            slot["sup_send"] += 1
        elif r["send_status"] == "بدون شماره":
            slot["sup_miss"] += 1
        else:
            slot["sup_stop"] += 1
    for r in vis_rows:
        slot = branch_map.setdefault(_bkey(r["branch"]), {
            "branch": r["branch"], "city": r["city"],
            "sup_total": 0, "sup_send": 0, "sup_miss": 0, "sup_stop": 0,
            "vis_total": 0, "vis_send": 0, "vis_miss": 0, "vis_stop": 0,
        })
        slot["vis_total"] += 1
        if r["send_status"] == "ارسال می‌شود":
            slot["vis_send"] += 1
        elif r["send_status"] == "بدون شماره":
            slot["vis_miss"] += 1
        else:
            slot["vis_stop"] += 1
    summary_rows = sorted(branch_map.values(), key=lambda x: x["branch"])

    # ---- ساخت فایل اکسل ----
    wb = Workbook()

    ws_sup = wb.active
    ws_sup.title = "سرپرستان هیبرید"
    sup_headers = [
        "ردیف", "شعبه هیبرید", "شهر", "نام در کارآمد / داشبورد", "نام نمایشی در پیام واتساپ",
        "کد", "شناسه (ID)", "وضعیت فعالیت", "آخرین فعالیت", "شماره موبایل فعلی",
        "منبع شماره", "وضعیت ارسال فعلی", "توضیحات ثبت‌شده",
        "اصلاح شماره موبایل (تکمیل شود)", "تایید یا لغو ارسال (حذف / اصلاح نام)",
    ]
    _style_sheet(
        ws_sup,
        sup_headers,
        [[i, r["branch"], r["city"], r["raw_name"], r["display_name"], r["code"], r["ref"],
          r["activity"], r["last_date"], r["phone"], r["source"], r["send_status"], r["note"], "", ""]
         for i, r in enumerate(sup_rows, 1)],
        [6, 22, 14, 24, 24, 9, 10, 26, 13, 16, 28, 22, 22, 24, 28],
        phone_col=10,
        status_col=12,
        yellow_cols=(14, 15),
        note=f"ممیزی کامل سرپرستان هیبرید (بازه فروش {df} تا {dt}) — سبز: ارسال می‌شود | زرد: بدون شماره | نارنجی: لغو/غیرفعال",
    )

    ws_vis = wb.create_sheet("ویزیتورهای هیبرید")
    vis_headers = [
        "ردیف", "شعبه هیبرید", "شهر", "سرپرست", "نام در کارآمد / داشبورد", "نام نمایشی در پیام واتساپ",
        "کد", "شناسه (ID)", "وضعیت فعالیت", "آخرین فعالیت", "شماره موبایل فعلی",
        "منبع شماره", "وضعیت ارسال فعلی", "توضیحات ثبت‌شده",
        "اصلاح شماره موبایل (تکمیل شود)", "تایید یا لغو ارسال (حذف / اصلاح نام)",
    ]
    _style_sheet(
        ws_vis,
        vis_headers,
        [[i, r["branch"], r["city"], r["supervisor"], r["raw_name"], r["display_name"], r["code"], r["ref"],
          r["activity"], r["last_date"], r["phone"], r["source"], r["send_status"], r["note"], "", ""]
         for i, r in enumerate(vis_rows, 1)],
        [6, 22, 14, 22, 24, 24, 9, 10, 28, 13, 16, 28, 22, 22, 24, 28],
        phone_col=11,
        status_col=13,
        yellow_cols=(15, 16),
        note=f"ممیزی کامل ویزیتورهای هیبرید (بازه فروش {df} تا {dt}) — ستون «نام نمایشی» همان نامی است که در پیام واتساپ نوشته می‌شود",
    )

    ws_br = wb.create_sheet("خلاصه شعب هیبرید")
    br_headers = [
        "ردیف", "شعبه هیبرید", "شهر",
        "کل سرپرست", "سرپرست ارسال می‌شود", "سرپرست بدون شماره", "سرپرست لغو/غیرفعال",
        "کل ویزیتور", "ویزیتور ارسال می‌شود", "ویزیتور بدون شماره", "ویزیتور لغو/غیرفعال",
    ]
    _style_sheet(
        ws_br,
        br_headers,
        [[i, x["branch"], x["city"], x["sup_total"], x["sup_send"], x["sup_miss"], x["sup_stop"],
          x["vis_total"], x["vis_send"], x["vis_miss"], x["vis_stop"]]
         for i, x in enumerate(summary_rows, 1)],
        [6, 24, 15, 13, 18, 18, 18, 13, 18, 18, 18],
        note="خلاصه وضعیت آمادگی ارسال واتساپ به تفکیک هر شعبه هیبرید",
    )

    ws_help = wb.create_sheet("راهنما")
    _style_sheet(
        ws_help,
        ["بخش", "توضیح برای کارشناس فروش"],
        [
            ["۱. هدف فایل", "بررسی نهایی کل شعبه‌های هیبرید، سرپرست‌ها و ویزیتورها قبل از فعال‌سازی ارسال گروهی واتساپ."],
            ["۲. رنگ سبز (ارسال می‌شود)", "برای این افراد در وضعیت فعلی گزارش ارسال می‌شود. اگر فردی ترک کار کرده یا نباید بگیرد، در ستون آخر بنویسید «حذف / ارسال نشود»."],
            ["۳. رنگ زرد (بدون شماره)", "فعال هستند ولی شماره معتبر ندارند؛ در صورت داشتن شماره در ستون «اصلاح شماره موبایل» به فرمت 09123456789 بنویسید."],
            ["۴. رنگ نارنجی (لغو/غیرفعال)", "قبلاً لغو ارسال شده‌اند یا بیش از ۹۰ روز فعالیتی نداشته‌اند و فعلاً برایشان ارسال نمی‌شود."],
            ["۵. نام نمایشی در پیام", "ترتیب نام‌ها به «نام + نام خانوادگی» اصلاح شده؛ اگر موردی اشتباه بود در ستون آخر نام صحیح را بنویسید."],
            ["۶. نفر جامانده", "اگر همکار فعالی در این لیست نبود، در انتهای شیت مربوطه با نام، شعبه و موبایل اضافه کنید."],
        ],
        [28, 95],
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)

    def _counts(rows: list[dict[str, Any]]) -> dict[str, int]:
        c: dict[str, int] = defaultdict(int)
        for r in rows:
            c["total"] += 1
            c[r["send_status"]] += 1
        return dict(c)

    return {
        "output_file": str(out_path),
        "date_range": f"{df}..{dt}",
        "hybrid_branches": len(summary_rows),
        "supervisors": _counts(sup_rows),
        "visitors": _counts(vis_rows),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Export full hybrid WhatsApp recipients audit Excel")
    parser.add_argument(
        "--out",
        default=str(BACKEND_DIR.parent / "reports" / "hybrid_whatsapp_recipients_audit.xlsx"),
        help="Output .xlsx file path",
    )
    args = parser.parse_args()
    summary = build_audit_workbook(Path(args.out))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
