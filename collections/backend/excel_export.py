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


_JALALI_MONTHS = (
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


def _format_jalali_month_label(month_key: str) -> str:
    if not month_key or month_key == "نامشخص":
        return "مانده اول دوره / غیرفاکتوری"
    parts = str(month_key).split("/")
    if len(parts) == 2 and parts[1].isdigit():
        m_idx = int(parts[1])
        if 1 <= m_idx <= 12:
            return f"{_JALALI_MONTHS[m_idx - 1]} {parts[0]} ({month_key})"
    return str(month_key)


def _format_short_jalali_month(month_key: str) -> str:
    if not month_key or month_key == "نامشخص":
        return "نامشخص"
    parts = month_key.split("/")
    if len(parts) == 2:
        try:
            m_idx = int(parts[1])
            if 1 <= m_idx <= 12:
                return f"{_JALALI_MONTHS[m_idx - 1]} {parts[0]}"
        except ValueError:
            pass
    return month_key


def build_receivables_excel(
    items: list[dict[str, Any]],
    *,
    monthly_summary: list[dict[str, Any]] | None = None,
    source: str = "karamad",
    unit: str = "toman",
) -> bytes:
    """Build an RTL Excel workbook for filtered receivables rows."""
    wb = Workbook()
    ws = wb.active
    ws.title = "مطالبات"
    unit_label = "تومان" if unit == "toman" else "ریال"

    if monthly_summary is None:
        from service import aggregate_monthly_breakdown

        monthly_summary = aggregate_monthly_breakdown(items)

    month_keys = (
        [str(m.get("month_key") or "") for m in (monthly_summary or []) if m.get("month_key")]
        if source == "karamad"
        else []
    )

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
        *[f"{_format_short_jalali_month(mk)} ({unit_label})" for mk in month_keys],
    ]
    widths = [
        7, 11, 13, 30, 28, 13, 14, 15, 15, 16, 18, 20, 20, 15, 12, 15, 15, 17, 28, 18, 16,
        *([17] * len(month_keys)),
    ]
    _style_sheet(ws, headers, widths)

    money_cols = {12, 13, *range(22, 22 + len(month_keys))}
    int_cols = {1, 3, 15}

    for idx, row in enumerate(items, start=1):
        outcomes_txt = " | ".join(
            f"{o.get('outcome_label', '')}{': ' + o['custom_title'] if o.get('custom_title') else ''}"
            for o in (row.get("latest_outcomes") or [])
        )
        reasons_txt = "، ".join(row.get("priority_reasons") or [])
        age_days = row.get("debt_age_days")
        month_map = {
            str(m.get("month_key") or ""): float(m.get("total_rial") or 0)
            for m in (row.get("monthly_breakdown") or [])
        }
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
            *[_money_val(month_map.get(mk, 0), unit) for mk in month_keys],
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

    # Sheet 2: بدهی ماه به ماه
    if monthly_summary is None:
        from service import aggregate_monthly_breakdown

        monthly_summary = aggregate_monthly_breakdown(items)

    ws_m = wb.create_sheet(title="بدهی ماه به ماه")
    is_ledger = any(m.get("source") == "ledger" for m in monthly_summary)
    if is_ledger:
        m_headers = [
            "ردیف",
            "ماه",
            "تعداد مشتریان",
            f"مبلغ مطالبات ماه ({unit_label})",
            "سهم از کل (%)",
        ]
        m_widths = [8, 28, 16, 26, 15]
    else:
        m_headers = [
            "ردیف",
            "ماه",
            "تعداد مشتریان",
            f"فاکتورهای باز ({unit_label})",
            f"چک برگشتی ({unit_label})",
            f"جمع کل ماه ({unit_label})",
            "سهم از کل (%)",
        ]
        m_widths = [8, 28, 16, 22, 22, 22, 15]
    _style_sheet(ws_m, m_headers, m_widths)

    tot_inv = 0.0
    tot_ret = 0.0
    tot_all = 0.0
    for idx, m_row in enumerate(monthly_summary, start=1):
        inv = float(m_row.get("invoice_rial") or 0)
        ret = float(m_row.get("returned_cheque_rial") or 0)
        tot = float(m_row.get("total_rial") or 0)
        tot_inv += inv
        tot_ret += ret
        tot_all += tot
        if is_ledger:
            ws_m.append(
                [
                    idx,
                    _format_jalali_month_label(str(m_row.get("month_key") or "")),
                    int(m_row.get("customer_count") or 0),
                    _money_val(tot, unit),
                    float(m_row.get("share_pct") or 0),
                ]
            )
        else:
            ws_m.append(
                [
                    idx,
                    _format_jalali_month_label(str(m_row.get("month_key") or "")),
                    int(m_row.get("customer_count") or 0),
                    _money_val(inv, unit),
                    _money_val(ret, unit),
                    _money_val(tot, unit),
                    float(m_row.get("share_pct") or 0),
                ]
            )
        r_num = idx + 1
        ws_m.row_dimensions[r_num].height = 22
        money_col_set = {4} if is_ledger else {4, 5, 6}
        pct_col = 5 if is_ledger else 7
        for c_num in range(1, len(m_headers) + 1):
            cell = ws_m.cell(row=r_num, column=c_num)
            cell.border = _THIN_BORDER
            cell.font = _BODY_FONT
            if idx % 2 == 0:
                cell.fill = _ALT_ROW_FILL
            if c_num in {1, 3}:
                cell.number_format = "#,##0"
                cell.alignment = Alignment(horizontal="center", vertical="center")
            elif c_num in money_col_set:
                cell.number_format = "#,##0"
                cell.alignment = Alignment(horizontal="left", vertical="center")
                cell.font = _BOLD_FONT
            elif c_num == pct_col:
                cell.number_format = '0.0"%"'
                cell.alignment = Alignment(horizontal="center", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="right", vertical="center")

    if monthly_summary:
        ws_m.auto_filter.ref = f"A1:{get_column_letter(len(m_headers))}{len(monthly_summary) + 1}"
        if is_ledger:
            ws_m.append(
                [
                    "",
                    "جمع کل",
                    "",
                    _money_val(tot_all, unit),
                    100.0 if tot_all > 0 else 0.0,
                ]
            )
        else:
            ws_m.append(
                [
                    "",
                    "جمع کل",
                    "",
                    _money_val(tot_inv, unit),
                    _money_val(tot_ret, unit),
                    _money_val(tot_all, unit),
                    100.0 if tot_all > 0 else 0.0,
                ]
            )
        sum_row_idx = len(monthly_summary) + 2
        ws_m.row_dimensions[sum_row_idx].height = 24
        total_fill = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
        money_col_set = {4} if is_ledger else {4, 5, 6}
        pct_col = 5 if is_ledger else 7
        for c_num in range(1, len(m_headers) + 1):
            cell = ws_m.cell(row=sum_row_idx, column=c_num)
            cell.fill = total_fill
            cell.border = _THIN_BORDER
            cell.font = _BOLD_FONT
            if c_num in money_col_set:
                cell.number_format = "#,##0"
                cell.alignment = Alignment(horizontal="left", vertical="center")
            elif c_num == pct_col:
                cell.number_format = '0.0"%"'
                cell.alignment = Alignment(horizontal="center", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="right", vertical="center")

    return _to_bytes(wb)


def build_monthly_breakdown_excel(
    monthly_summary: list[dict[str, Any]],
    *,
    scope_label: str = "",
    unit: str = "toman",
) -> bytes:
    """Build an RTL Excel sheet with collapsible (+ / -) per-month customer groups."""
    wb = Workbook()
    ws = wb.active
    ws.title = "بدهی ماه به ماه ۱۴۰۵"
    ws.sheet_properties.outlinePr.summaryBelow = False

    unit_label = "تومان" if unit == "toman" else "ریال"
    headers = [
        "ماه / نام مشتری",
        "کد مشتری / تعداد",
        "شعبه",
        "ویزیتور",
        f"مطالبات ماه ({unit_label})",
        f"کل مطالبات مشتری ({unit_label})",
        "سهم از کل (%)",
    ]
    widths = [34, 18, 20, 24, 22, 22, 15]
    _style_sheet(ws, headers, widths)

    month_fill = PatternFill(start_color="E0F2FE", end_color="E0F2FE", fill_type="solid")
    total_fill = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
    grand_total = sum(float(m.get("total_rial") or 0) for m in monthly_summary)

    for m_row in monthly_summary:
        tot = float(m_row.get("total_rial") or 0)
        ws.append(
            [
                _format_jalali_month_label(str(m_row.get("month_key") or "")),
                f"{int(m_row.get('customer_count') or 0)} مشتری",
                scope_label,
                "",
                _money_val(tot, unit),
                "",
                float(m_row.get("share_pct") or 0),
            ]
        )
        m_rnum = ws.max_row
        ws.row_dimensions[m_rnum].height = 24
        ws.row_dimensions[m_rnum].outlineLevel = 0
        ws.row_dimensions[m_rnum].hidden = False
        for c_num in range(1, len(headers) + 1):
            cell = ws.cell(row=m_rnum, column=c_num)
            cell.fill = month_fill
            cell.border = _THIN_BORDER
            cell.font = _BOLD_FONT
            if c_num == 5:
                cell.number_format = "#,##0"
                cell.alignment = Alignment(horizontal="left", vertical="center")
            elif c_num == 7:
                cell.number_format = '0.0"%"'
                cell.alignment = Alignment(horizontal="center", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="right", vertical="center")

        for cust in m_row.get("customers") or []:
            month_amt = float(cust.get("month_amount_rial") or 0)
            cust_share = round((month_amt / grand_total) * 100, 1) if grand_total > 0 else 0.0
            ws.append(
                [
                    f"   ↳ {cust.get('customer_name') or '—'}",
                    str(cust.get("customer_code") or ""),
                    str(cust.get("branch_name") or ""),
                    str(cust.get("visitor_name") or ""),
                    _money_val(month_amt, unit),
                    _money_val(cust.get("debt_rial"), unit),
                    cust_share,
                ]
            )
            c_rnum = ws.max_row
            ws.row_dimensions[c_rnum].height = 20
            ws.row_dimensions[c_rnum].outlineLevel = 1
            ws.row_dimensions[c_rnum].hidden = True
            for c_num in range(1, len(headers) + 1):
                cell = ws.cell(row=c_rnum, column=c_num)
                cell.border = _THIN_BORDER
                cell.font = _BODY_FONT
                if c_num in {5, 6}:
                    cell.number_format = "#,##0"
                    cell.alignment = Alignment(horizontal="left", vertical="center")
                elif c_num == 7:
                    cell.number_format = '0.0"%"'
                    cell.alignment = Alignment(horizontal="center", vertical="center")
                else:
                    cell.alignment = Alignment(horizontal="right", vertical="center")

    if monthly_summary:
        ws.append(
            [
                "جمع کل ۱۴۰۵",
                "",
                scope_label,
                "",
                _money_val(grand_total, unit),
                "",
                100.0 if grand_total > 0 else 0.0,
            ]
        )
        sum_rnum = ws.max_row
        ws.row_dimensions[sum_rnum].height = 24
        ws.row_dimensions[sum_rnum].outlineLevel = 0
        ws.row_dimensions[sum_rnum].hidden = False
        for c_num in range(1, len(headers) + 1):
            cell = ws.cell(row=sum_rnum, column=c_num)
            cell.fill = total_fill
            cell.border = _THIN_BORDER
            cell.font = _BOLD_FONT
            if c_num == 5:
                cell.number_format = "#,##0"
                cell.alignment = Alignment(horizontal="left", vertical="center")
            elif c_num == 7:
                cell.number_format = '0.0"%"'
                cell.alignment = Alignment(horizontal="center", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="right", vertical="center")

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
