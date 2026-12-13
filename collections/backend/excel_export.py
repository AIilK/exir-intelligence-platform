"""Excel (.xlsx) export helpers for Receivables and Management Reports."""

from __future__ import annotations

from io import BytesIO
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

_HEADER_FILL = PatternFill(start_color="0F3D4C", end_color="0F3D4C", fill_type="solid")
_HEADER_FONT = Font(name="Tahoma", size=10, bold=True, color="FFFFFF")
_BODY_FONT = Font(name="Tahoma", size=10, color="111827")
_BOLD_FONT = Font(name="Tahoma", size=10, bold=True, color="111827")
_ALT_ROW_FILL = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
_THIN_BORDER = Border(
    left=Side(style="thin", color="CBD5E1"),
    right=Side(style="thin", color="CBD5E1"),
    top=Side(style="thin", color="CBD5E1"),
    bottom=Side(style="thin", color="CBD5E1"),
)

_PRIORITY_FILLS = {
    "critical": PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid"),
    "high": PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid"),
    "medium": PatternFill(start_color="DBEAFE", end_color="DBEAFE", fill_type="solid"),
    "low": PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid"),
}
_PRIORITY_FONTS = {
    "critical": Font(name="Tahoma", size=10, bold=True, color="991B1B"),
    "high": Font(name="Tahoma", size=10, bold=True, color="92400E"),
    "medium": Font(name="Tahoma", size=10, bold=True, color="1E40AF"),
    "low": Font(name="Tahoma", size=10, bold=False, color="475569"),
}


def _style_sheet(ws, headers: list[str], widths: list[int]) -> None:
    ws.views.sheetView[0].rightToLeft = True
    ws.freeze_panes = "A2"
    ws.append(headers)
    ws.row_dimensions[1].height = 28
    for col_idx, width in enumerate(widths, start=1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = _THIN_BORDER
        ws.column_dimensions[get_column_letter(col_idx)].width = width
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}1"


def _to_bytes(wb: Workbook) -> bytes:
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _money_val(amount_rial: float | int | None, unit: str) -> int:
    val = float(amount_rial or 0)
    return int(round(val / 10)) if unit == "toman" else int(round(val))


def build_receivables_excel(
    items: list[dict[str, Any]],
    *,
    source: str = "karamad",
    unit: str = "toman",
) -> bytes:
    """Build an RTL Excel workbook for filtered receivables rows."""
    del source
    wb = Workbook()
    ws = wb.active
    ws.title = "مطالبات"
    unit_label = "تومان" if unit == "toman" else "ریال"

    headers = [
        "ردیف",
        "اولویت",
        "امتیاز اولویت",
        "دلایل اولویت",
        "نام مشتری",
        "کد مشتری",
        "شناسه تفصیلی",
        "موبایل",
        "تلفن",
        "شعبه",
        "ویزیتور",
        f"کل مطالبات ({unit_label})",
        f"چک برگشتی ({unit_label})",
        "قدیمی‌ترین بدهی",
        "قدمت (روز)",
        "آخرین فاکتور",
        "آخرین پرداخت",
        "وضعیت پرونده",
        "آخرین نتیجه پیگیری",
        "مسئول پیگیری",
        "اقدام بعدی",
    ]
    widths = [7, 11, 13, 30, 28, 13, 14, 15, 15, 16, 18, 20, 20, 15, 12, 15, 15, 17, 28, 18, 16]
    _style_sheet(ws, headers, widths)

    money_cols = {12, 13}
    int_cols = {1, 3, 15}

    for idx, row in enumerate(items, start=1):
        outcomes_txt = " | ".join(
            f"{o.get('outcome_label', '')}{': ' + o['custom_title'] if o.get('custom_title') else ''}"
            for o in (row.get("latest_outcomes") or [])
        )
        reasons_txt = "، ".join(row.get("priority_reasons") or [])
        age_days = row.get("debt_age_days")
        values = [
            idx,
            row.get("auto_priority_label") or "پایین",
            int(row.get("priority_score") or 0),
            reasons_txt or "—",
            row.get("customer_name") or "—",
            row.get("customer_code") or "—",
            row.get("external_ref") or "—",
            row.get("mobile") or "—",
            row.get("tel") or "—",
            row.get("branch_name") or "—",
            row.get("visitor_name") or "—",
            _money_val(row.get("debt_rial"), unit),
            _money_val(row.get("returned_cheque_rial"), unit),
            row.get("oldest_unpaid_invoice_date_jalali") or "—",
            int(age_days) if age_days is not None else "",
            row.get("last_invoice_date_jalali") or "—",
            row.get("last_payment_date_jalali") or "—",
            row.get("workflow_status_label") or "ثبت‌نشده",
            outcomes_txt or "—",
            row.get("assignee_name") or "تخصیص‌نیافته",
            (row.get("next_action_at") or "")[:10] or "—",
        ]
        ws.append(values)
        r_num = idx + 1
        ws.row_dimensions[r_num].height = 22
        prio_key = row.get("auto_priority") or "low"
        for c_num in range(1, len(headers) + 1):
            cell = ws.cell(row=r_num, column=c_num)
            cell.border = _THIN_BORDER
            cell.font = _BODY_FONT
            if idx % 2 == 0:
                cell.fill = _ALT_ROW_FILL
            if c_num == 2:
                cell.fill = _PRIORITY_FILLS.get(prio_key, _PRIORITY_FILLS["low"])
                cell.font = _PRIORITY_FONTS.get(prio_key, _BODY_FONT)
                cell.alignment = Alignment(horizontal="center", vertical="center")
            elif c_num in money_cols:
                cell.number_format = "#,##0"
                cell.alignment = Alignment(horizontal="left", vertical="center")
                cell.font = _BOLD_FONT
            elif c_num in int_cols:
                cell.number_format = "#,##0"
                cell.alignment = Alignment(horizontal="center", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="right", vertical="center")

    if items:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(items) + 1}"
    return _to_bytes(wb)


def build_report_excel(
    mode: str,
    data: dict[str, Any],
    *,
    unit: str = "toman",
) -> bytes:
    """Build an RTL Excel workbook for one of the 3 management report modes."""
    wb = Workbook()
    ws = wb.active
    unit_label = "تومان" if unit == "toman" else "ریال"

    if mode == "by_date":
        ws.title = "گزارش روزانه"
        headers = [
            "ردیف",
            "تاریخ و ساعت",
            "نوع رویداد",
            "مشتری",
            "کد مشتری",
            "شعبه",
            f"مبلغ بدهی ({unit_label})",
            "ثبت‌کننده",
            "خلاصه / نتیجه",
            "توضیحات",
        ]
        widths = [7, 20, 14, 26, 13, 16, 18, 18, 30, 36]
        _style_sheet(ws, headers, widths)
        for idx, ev in enumerate(data.get("events") or [], start=1):
            details = ev.get("details") or {}
            note = details.get("note") or details.get("reason") or "—"
            ws.append(
                [
                    idx,
                    str(ev.get("timestamp") or "")[:19].replace("T", " "),
                    "ثبت پیگیری" if ev.get("kind") == "followup" else "تغییر پرونده",
                    ev.get("customer_name") or "—",
                    ev.get("customer_code") or "—",
                    ev.get("branch_name") or "—",
                    _money_val(ev.get("last_debt_rial"), unit),
                    ev.get("actor_name") or "—",
                    ev.get("summary") or "—",
                    note,
                ]
            )
            r_num = idx + 1
            for c_num in range(1, len(headers) + 1):
                cell = ws.cell(row=r_num, column=c_num)
                cell.border = _THIN_BORDER
                cell.font = _BODY_FONT
                if c_num == 7:
                    cell.number_format = "#,##0"
        return _to_bytes(wb)

    if mode == "by_officer":
        ws.title = "عملکرد کارشناسان"
        headers = [
            "ردیف",
            "نام کارشناس",
            "نام کاربری",
            "پیگیری امروز",
            "کل پیگیری در بازه",
            "مشتریان پیگیری‌شده",
            "تعداد تعهدات",
            "تعهدات محقق‌شده",
            "تعهدات معوق",
            f"مبلغ تعهدات ({unit_label})",
        ]
        widths = [7, 22, 16, 14, 16, 18, 14, 16, 14, 20]
        _style_sheet(ws, headers, widths)
        for idx, o in enumerate(data.get("officers") or [], start=1):
            ws.append(
                [
                    idx,
                    o.get("full_name") or "—",
                    o.get("username") or "—",
                    int(o.get("today_actions") or 0),
                    int(o.get("total_actions") or 0),
                    int(o.get("followed_cases") or 0),
                    int(o.get("total_promises") or 0),
                    int(o.get("fulfilled_promises") or 0),
                    int(o.get("overdue_promises") or 0),
                    _money_val(o.get("promised_amount_rial"), unit),
                ]
            )
            r_num = idx + 1
            for c_num in range(1, len(headers) + 1):
                cell = ws.cell(row=r_num, column=c_num)
                cell.border = _THIN_BORDER
                cell.font = _BODY_FONT
                if c_num >= 4:
                    cell.number_format = "#,##0"
        actions = data.get("actions") or []
        if actions:
            ws2 = wb.create_sheet("جزئیات پیگیری کارشناس")
            h2 = ["ردیف", "تاریخ و ساعت", "مشتری", "شعبه", f"بدهی ({unit_label})", "نتیجه", "یادداشت"]
            _style_sheet(ws2, h2, [7, 20, 26, 16, 18, 28, 36])
            for idx, a in enumerate(actions, start=1):
                outs = " | ".join(
                    f"{o.get('outcome_label', '')}{': ' + o['custom_title'] if o.get('custom_title') else ''}"
                    for o in (a.get("outcomes") or [])
                )
                ws2.append(
                    [
                        idx,
                        str(a.get("occurred_at") or "")[:19].replace("T", " "),
                        a.get("customer_name") or "—",
                        a.get("branch_name") or "—",
                        _money_val(a.get("last_debt_rial"), unit),
                        outs or "—",
                        a.get("note") or "—",
                    ]
                )
                r_num = idx + 1
                for c_num in range(1, len(h2) + 1):
                    cell = ws2.cell(row=r_num, column=c_num)
                    cell.border = _THIN_BORDER
                    cell.font = _BODY_FONT
                    if c_num == 5:
                        cell.number_format = "#,##0"
        return _to_bytes(wb)

    # by_customer
    ws.title = "تاریخچه مشتری"
    headers = ["ردیف", "تاریخ و ساعت", "نوع رویداد", "ثبت‌کننده", "خلاصه", "توضیحات / جزئیات"]
    widths = [7, 20, 14, 18, 32, 42]
    _style_sheet(ws, headers, widths)
    for idx, ev in enumerate(data.get("timeline") or [], start=1):
        kind_label = (
            "پیگیری" if ev.get("kind") == "followup" else ("تعهد پرداخت" if ev.get("kind") == "promise" else "تغییر پرونده")
        )
        ws.append(
            [
                idx,
                str(ev.get("timestamp") or "")[:19].replace("T", " "),
                kind_label,
                ev.get("actor_name") or "—",
                ev.get("summary") or "—",
                ev.get("note") or "—",
            ]
        )
        r_num = idx + 1
        for c_num in range(1, len(headers) + 1):
            cell = ws.cell(row=r_num, column=c_num)
            cell.border = _THIN_BORDER
            cell.font = _BODY_FONT
    return _to_bytes(wb)
