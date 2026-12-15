"""Build expandable top-down (کل به جز) Excel workbook for Receivables & Monthly Balances."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from io import BytesIO
import re
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.services.receivables_months import UNATTRIBUTED
from app.utils.jalali import format_jalali_date

CHANNEL_ORDER: tuple[str, ...] = ("karamad", "chain", "karamadOnline", "rahkaran", "rahkaranOnline")

CHANNEL_LABELS: dict[str, str] = {
    "karamad": "سایر شعب کارآمد",
    "chain": "زنجیره‌ای",
    "karamadOnline": "اینترنتی کارآمد",
    "rahkaran": "راهکاران بدون اینترنتی",
    "rahkaranOnline": "اینترنتی راهکاران",
}

BALANCE_MONTHS: tuple[str, ...] = (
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

_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
_NUM_FORMAT = "#,##0"

_BORDER_SIDE = Side(style="thin", color="D0D7DE")
_CELL_BORDER = Border(left=_BORDER_SIDE, right=_BORDER_SIDE, top=_BORDER_SIDE, bottom=_BORDER_SIDE)

_HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
_HEADER_FONT = Font(bold=True, color="FFFFFF")

_GRAND_FILL = PatternFill("solid", fgColor="102A43")
_GRAND_FONT = Font(bold=True, color="FFFFFF")

_CHANNEL_FILL = PatternFill("solid", fgColor="D9EFEA")
_CHANNEL_FONT = Font(bold=True, color="0F3D3E")

_BRANCH_FILL = PatternFill("solid", fgColor="EBF3FA")
_BRANCH_FONT = Font(bold=True, color="1F4E78")

_CUSTOMER_FILL = PatternFill("solid", fgColor="FFFFFF")
_CUSTOMER_FONT = Font(bold=False, color="1F2933")

_CREDIT_FILL = PatternFill("solid", fgColor="FFF8EB")
_CREDIT_FONT = Font(italic=True, color="7C2D12")


def _fa_digits(value: str) -> str:
    return str(value or "").translate(_FA_DIGITS)


def is_rahkaran_online(name: str) -> bool:
    return "اینترنت" in (name or "").replace("ي", "ی")


def classify_karamad_branch(branch_name: str) -> str:
    normalized = re.sub(r"[\s\u200c]+", " ", (branch_name or "").replace("ي", "ی")).strip()
    if normalized == "زنجیره ای":
        return "chain"
    if normalized == "اینترنتی":
        return "karamadOnline"
    return "karamad"


def sort_periods(periods: Any) -> list[str]:
    def _key(period: str) -> tuple[int, str]:
        if period == "before_1405":
            return (0, period)
        if period == UNATTRIBUTED:
            return (2, period)
        return (1, period)

    return sorted(set(periods), key=_key)


def period_label(period: str) -> str:
    if period == "before_1405":
        return "بدهی از ۱۴۰۴"
    if period == UNATTRIBUTED:
        return "مانده بدون ماه قابل انتساب"
    if len(period) >= 7 and period[4] == "/":
        try:
            month_idx = int(period[5:7]) - 1
            if 0 <= month_idx < len(BALANCE_MONTHS):
                return f"{BALANCE_MONTHS[month_idx]} {_fa_digits(period[:4])}"
        except ValueError:
            pass
    return _fa_digits(period)


def _to_toman(rial: float | int | None) -> int:
    return round(float(rial or 0) / 10.0)


def _sum_formula(col_letter: str, row_indices: list[int]) -> str | int:
    """Build an Excel =SUM(...) formula over contiguous ranges, chunked under Excel's 255-arg limit."""
    if not row_indices:
        return 0
    sorted_rows = sorted(set(row_indices))
    ranges: list[str] = []
    start = end = sorted_rows[0]
    for r in sorted_rows[1:]:
        if r == end + 1:
            end = r
        else:
            ranges.append(f"{col_letter}{start}" if start == end else f"{col_letter}{start}:{col_letter}{end}")
            start = end = r
    ranges.append(f"{col_letter}{start}" if start == end else f"{col_letter}{start}:{col_letter}{end}")
    if len(ranges) <= 250:
        return f"=SUM({','.join(ranges)})"
    parts = [f"SUM({','.join(ranges[i:i + 250])})" for i in range(0, len(ranges), 250)]
    return f"={'+'.join(parts)}"


def _style_header_row(ws, row_idx: int, col_count: int) -> None:
    ws.row_dimensions[row_idx].height = 30
    for cell in ws[row_idx][:col_count]:
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.border = _CELL_BORDER
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _style_data_row(
    ws,
    row_idx: int,
    col_count: int,
    *,
    fill: PatternFill,
    font: Font,
    numeric_start_col: int,
    outline_level: int = 0,
    hidden: bool = False,
) -> None:
    if outline_level > 0:
        ws.row_dimensions[row_idx].outlineLevel = outline_level
    if hidden:
        ws.row_dimensions[row_idx].hidden = True
    for col_idx, cell in enumerate(ws[row_idx][:col_count], start=1):
        cell.fill = fill
        cell.font = font
        cell.border = _CELL_BORDER
        if col_idx >= numeric_start_col:
            cell.number_format = _NUM_FORMAT
            cell.alignment = Alignment(horizontal="left", vertical="center")
        else:
            cell.alignment = Alignment(horizontal="right", vertical="center")


def _fetch_sources(channel: str) -> tuple[list[dict] | None, list[dict] | None, list[dict] | None]:
    needs_karamad = channel in ("all", "karamad", "chain", "karamadOnline")
    needs_rahkaran = channel in ("all", "rahkaran", "rahkaranOnline")

    karamad_branches: list[dict] | None = None
    rahkaran_customers: list[dict] | None = None
    rahkaran_monthly: list[dict] | None = None
    errors: list[str] = []

    if needs_karamad:
        try:
            from app.services.karamad_sales_network_service import KaramadSalesNetworkService

            karamad_branches = KaramadSalesNetworkService().monthly_account_balances_detailed()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"karamad: {exc}")

    if needs_rahkaran:
        try:
            from app.services.manager_combined_service import receivables_report
            from app.services.receivables_months import rahkaran_monthly_account_balances

            rahkaran_customers = receivables_report(include_details=True).get("customers") or []
            rahkaran_monthly = rahkaran_monthly_account_balances()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"rahkaran: {exc}")

    if (needs_karamad and karamad_branches is None) and (not needs_rahkaran or rahkaran_customers is None):
        raise RuntimeError("; ".join(errors) or "Receivables data is unavailable.")
    if needs_rahkaran and not needs_karamad and rahkaran_customers is None:
        raise RuntimeError("; ".join(errors) or "Rahkaran receivables data is unavailable.")

    return karamad_branches, rahkaran_customers, rahkaran_monthly


def _build_channel_tree(
    channel: str,
    *,
    karamad_branches: list[dict] | None,
    rahkaran_customers: list[dict] | None,
    rahkaran_monthly: list[dict] | None,
) -> tuple[list[dict[str, Any]], list[str]]:
    target_channels = CHANNEL_ORDER if channel == "all" else (channel,)
    grouped_branches: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for branch in karamad_branches or []:
        ch_key = classify_karamad_branch(branch.get("branch_name", ""))
        customers = sorted(
            [
                {
                    "code": str(c.get("code") or ""),
                    "name": str(c.get("name") or "مشتری نامشخص"),
                    "months": {p: float(a) for p, a in (c.get("months") or {}).items() if a},
                    "balance_rial": float(c.get("balance_rial") or 0),
                    "returned_rial": float(c.get("returned_rial") or 0),
                }
                for c in (branch.get("customers") or [])
                if (c.get("balance_rial") or 0) > 0 or (c.get("returned_rial") or 0) > 0
            ],
            key=lambda item: (item["balance_rial"] + item["returned_rial"], item["balance_rial"]),
            reverse=True,
        )
        branch_months = {p: float(a) for p, a in (branch.get("months") or {}).items() if a}
        credit_months = {p: float(a) for p, a in (branch.get("credit_months") or {}).items() if a}
        credit_rial = float(branch.get("credit_rial") or 0)
        total_bal = sum(c["balance_rial"] for c in customers) - credit_rial
        total_ret = sum(c["returned_rial"] for c in customers)
        if not customers and not branch_months and total_ret <= 0:
            continue
        grouped_branches[ch_key].append({
            "branch_id": branch.get("branch_id"),
            "branch_name": str(branch.get("branch_name") or "شعبه نامشخص"),
            "months": branch_months,
            "credit_rial": credit_rial,
            "credit_months": credit_months,
            "returned_rial": total_ret,
            "sort_total": total_bal + total_ret,
            "customers": customers,
        })

    for ch_key in grouped_branches:
        grouped_branches[ch_key].sort(key=lambda b: b["sort_total"], reverse=True)

    rahkaran_months_by_code = {
        str(row.get("code") or ""): {p: float(a) for p, a in (row.get("months") or {}).items() if a}
        for row in (rahkaran_monthly or [])
    }
    grouped_rk_customers: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for cust in rahkaran_customers or []:
        bal = float(cust.get("balance_rial") or 0)
        ret = float(cust.get("returned_rial") or 0)
        if bal <= 0 and ret <= 0:
            continue
        code = str(cust.get("code") or "")
        ch_key = "rahkaranOnline" if is_rahkaran_online(str(cust.get("name") or "")) else "rahkaran"
        grouped_rk_customers[ch_key].append({
            "code": code,
            "name": str(cust.get("name") or "مشتری نامشخص"),
            "months": rahkaran_months_by_code.get(code, {}),
            "balance_rial": bal,
            "returned_rial": ret,
        })

    for ch_key in grouped_rk_customers:
        grouped_rk_customers[ch_key].sort(
            key=lambda c: (c["balance_rial"] + c["returned_rial"], c["balance_rial"]),
            reverse=True,
        )

    all_periods: set[str] = set()
    channels_data: list[dict[str, Any]] = []
    for ch_key in target_channels:
        is_karamad = ch_key in ("karamad", "chain", "karamadOnline")
        if is_karamad:
            if karamad_branches is None:
                continue
            branches = grouped_branches.get(ch_key, [])
            ch_months: dict[str, float] = defaultdict(float)
            for b in branches:
                for p, a in b["months"].items():
                    ch_months[p] += a
                    all_periods.add(p)
                for p in b["credit_months"]:
                    all_periods.add(p)
                for c in b["customers"]:
                    all_periods.update(c["months"].keys())
            channels_data.append({
                "key": ch_key,
                "label": CHANNEL_LABELS[ch_key],
                "is_karamad": True,
                "branches": branches,
                "customers": [],
                "months": dict(ch_months),
            })
        else:
            if rahkaran_customers is None:
                continue
            customers = grouped_rk_customers.get(ch_key, [])
            ch_months = defaultdict(float)
            for c in customers:
                for p, a in c["months"].items():
                    ch_months[p] += a
                    all_periods.add(p)
            channels_data.append({
                "key": ch_key,
                "label": CHANNEL_LABELS[ch_key],
                "is_karamad": False,
                "branches": [],
                "customers": customers,
                "months": dict(ch_months),
            })

    return channels_data, sort_periods(all_periods)


def _write_hierarchy_sheet(
    wb: Workbook,
    channel: str,
    channels_data: list[dict[str, Any]],
    periods: list[str],
) -> None:
    ws = wb.active
    ws.title = "کل به جز (بازشونده)"
    ws.sheet_view.rightToLeft = True
    ws.sheet_view.showOutlineSymbols = True
    ws.sheet_properties.outlinePr.summaryBelow = False
    ws.freeze_panes = "C2"

    headers = [
        "کانال / هیبرید / مشتری",
        "کد مشتری",
        *[period_label(p) for p in periods],
        "جمع مانده حساب (تومان)",
        "چک برگشتی (تومان)",
        "کل مطالبات (تومان)",
    ]
    col_count = len(headers)
    first_month_col = 3
    last_month_col = 2 + len(periods)
    bal_col_idx = last_month_col + 1
    ret_col_idx = last_month_col + 2
    tot_col_idx = last_month_col + 3

    bal_col = get_column_letter(bal_col_idx)
    ret_col = get_column_letter(ret_col_idx)
    first_month_letter = get_column_letter(first_month_col)
    last_month_letter = get_column_letter(last_month_col)

    ws.append(headers)
    _style_header_row(ws, 1, col_count)

    grand_row = 2
    grand_title = "جمع کل مطالبات" if channel == "all" else f"جمع کل {CHANNEL_LABELS[channel]}"
    ws.append([grand_title, "", *[0] * (len(periods) + 3)])

    top_level_rows: list[int] = []
    show_channel_level = channel == "all"

    def append_customer_row(
        cust: dict[str, Any],
        *,
        indent: str,
        outline_level: int,
        hidden: bool,
    ) -> int:
        r = ws.max_row + 1
        month_vals = [_to_toman(cust["months"].get(p, 0.0)) for p in periods]
        bal_formula = f"=SUM({first_month_letter}{r}:{last_month_letter}{r})" if periods else _to_toman(cust["balance_rial"])
        ret_val = _to_toman(cust["returned_rial"])
        tot_formula = f"={bal_col}{r}+{ret_col}{r}"
        ws.append([f"{indent}{cust['name']}", cust["code"], *month_vals, bal_formula, ret_val, tot_formula])
        _style_data_row(
            ws,
            r,
            col_count,
            fill=_CUSTOMER_FILL,
            font=_CUSTOMER_FONT,
            numeric_start_col=first_month_col,
            outline_level=outline_level,
            hidden=hidden,
        )
        return r

    def append_subtotal_row(
        title: str,
        child_rows: list[int],
        row_idx: int,
        *,
        fill: PatternFill,
        font: Font,
        outline_level: int = 0,
        hidden: bool = False,
    ) -> None:
        ws.cell(row=row_idx, column=1, value=title)
        ws.cell(row=row_idx, column=2, value="")
        for c_idx in range(first_month_col, last_month_col + 1):
            col_ltr = get_column_letter(c_idx)
            ws.cell(row=row_idx, column=c_idx, value=_sum_formula(col_ltr, child_rows))
        ws.cell(
            row=row_idx,
            column=bal_col_idx,
            value=f"=SUM({first_month_letter}{row_idx}:{last_month_letter}{row_idx})" if periods else _sum_formula(bal_col, child_rows),
        )
        ws.cell(row=row_idx, column=ret_col_idx, value=_sum_formula(ret_col, child_rows))
        ws.cell(row=row_idx, column=tot_col_idx, value=f"={bal_col}{row_idx}+{ret_col}{row_idx}")
        _style_data_row(
            ws,
            row_idx,
            col_count,
            fill=fill,
            font=font,
            numeric_start_col=first_month_col,
            outline_level=outline_level,
            hidden=hidden,
        )

    for ch in channels_data:
        ch_row_idx: int | None = None
        if show_channel_level:
            ch_row_idx = ws.max_row + 1
            ws.append([ch["label"], "", *[0] * (len(periods) + 3)])
            top_level_rows.append(ch_row_idx)

        channel_child_rows: list[int] = []
        if ch["is_karamad"]:
            branch_level = 1 if show_channel_level else 0
            branch_hidden = show_channel_level
            branch_indent = "  " if show_channel_level else ""
            cust_level = 2 if show_channel_level else 1
            cust_indent = "    " if show_channel_level else "  "

            for branch in ch["branches"]:
                b_row_idx = ws.max_row + 1
                ws.append([f"{branch_indent}{branch['branch_name']}", "", *[0] * (len(periods) + 3)])
                if show_channel_level:
                    channel_child_rows.append(b_row_idx)
                else:
                    top_level_rows.append(b_row_idx)

                branch_child_rows: list[int] = []
                for cust in branch["customers"]:
                    branch_child_rows.append(
                        append_customer_row(cust, indent=cust_indent, outline_level=cust_level, hidden=True)
                    )

                if branch["credit_rial"] > 0 and branch["credit_months"]:
                    cr_row = ws.max_row + 1
                    cr_vals = [-_to_toman(branch["credit_months"].get(p, 0.0)) for p in periods]
                    cr_bal = f"=SUM({first_month_letter}{cr_row}:{last_month_letter}{cr_row})" if periods else -_to_toman(branch["credit_rial"])
                    ws.append([f"{cust_indent}کسر بستانکاری مشتریان شعبه", "", *cr_vals, cr_bal, 0, f"={bal_col}{cr_row}+{ret_col}{cr_row}"])
                    _style_data_row(
                        ws,
                        cr_row,
                        col_count,
                        fill=_CREDIT_FILL,
                        font=_CREDIT_FONT,
                        numeric_start_col=first_month_col,
                        outline_level=cust_level,
                        hidden=True,
                    )
                    branch_child_rows.append(cr_row)

                append_subtotal_row(
                    f"{branch_indent}{branch['branch_name']}",
                    branch_child_rows,
                    b_row_idx,
                    fill=_BRANCH_FILL,
                    font=_BRANCH_FONT,
                    outline_level=branch_level,
                    hidden=branch_hidden,
                )
        else:
            cust_level = 1 if show_channel_level else 0
            cust_hidden = show_channel_level
            cust_indent = "  " if show_channel_level else ""
            for cust in ch["customers"]:
                c_row = append_customer_row(cust, indent=cust_indent, outline_level=cust_level, hidden=cust_hidden)
                if show_channel_level:
                    channel_child_rows.append(c_row)
                else:
                    top_level_rows.append(c_row)

        if show_channel_level and ch_row_idx is not None:
            append_subtotal_row(
                ch["label"],
                channel_child_rows,
                ch_row_idx,
                fill=_CHANNEL_FILL,
                font=_CHANNEL_FONT,
            )

    append_subtotal_row(
        grand_title,
        top_level_rows,
        grand_row,
        fill=_GRAND_FILL,
        font=_GRAND_FONT,
    )

    ws.column_dimensions["A"].width = 38
    ws.column_dimensions["B"].width = 14
    for idx in range(first_month_col, col_count + 1):
        ws.column_dimensions[get_column_letter(idx)].width = 18


def _write_monthly_summary_sheet(
    wb: Workbook,
    channels_data: list[dict[str, Any]],
    periods: list[str],
) -> None:
    ws = wb.create_sheet("خلاصه ماهانه")
    ws.sheet_view.rightToLeft = True
    ws.freeze_panes = "B2"

    headers = ["ماه", *[f"{ch['label']} (تومان)" for ch in channels_data], "جمع کل (تومان)"]
    col_count = len(headers)
    ws.append(headers)
    _style_header_row(ws, 1, col_count)

    first_ch_col = get_column_letter(2)
    last_ch_col = get_column_letter(1 + len(channels_data))
    for period in periods:
        r = ws.max_row + 1
        vals = [_to_toman(ch["months"].get(period, 0.0)) for ch in channels_data]
        row_total = f"=SUM({first_ch_col}{r}:{last_ch_col}{r})" if channels_data else 0
        ws.append([period_label(period), *vals, row_total])
        _style_data_row(
            ws,
            r,
            col_count,
            fill=_CUSTOMER_FILL,
            font=_CUSTOMER_FONT,
            numeric_start_col=2,
        )

    tot_row = ws.max_row + 1
    last_data_row = tot_row - 1
    row_cells: list[Any] = ["جمع مانده"]
    for idx in range(2, col_count + 1):
        ltr = get_column_letter(idx)
        row_cells.append(f"=SUM({ltr}2:{ltr}{last_data_row})" if last_data_row >= 2 else 0)
    ws.append(row_cells)
    _style_data_row(
        ws,
        tot_row,
        col_count,
        fill=_GRAND_FILL,
        font=_GRAND_FONT,
        numeric_start_col=2,
    )

    ws.column_dimensions["A"].width = 24
    for idx in range(2, col_count + 1):
        ws.column_dimensions[get_column_letter(idx)].width = 22


def _write_flat_detail_sheet(
    wb: Workbook,
    channels_data: list[dict[str, Any]],
    periods: list[str],
) -> None:
    ws = wb.create_sheet("ریز افراد")
    ws.sheet_view.rightToLeft = True
    ws.freeze_panes = "E2"

    headers = [
        "کانال",
        "هیبرید / شعبه",
        "کد مشتری",
        "نام مشتری",
        *[period_label(p) for p in periods],
        "جمع مانده حساب (تومان)",
        "چک برگشتی (تومان)",
        "کل مطالبات (تومان)",
    ]
    col_count = len(headers)
    first_month_col = 5
    last_month_col = 4 + len(periods)
    bal_col = get_column_letter(last_month_col + 1)
    ret_col = get_column_letter(last_month_col + 2)
    first_month_letter = get_column_letter(first_month_col)
    last_month_letter = get_column_letter(last_month_col)

    ws.append(headers)
    _style_header_row(ws, 1, col_count)

    for ch in channels_data:
        if ch["is_karamad"]:
            for branch in ch["branches"]:
                for cust in branch["customers"]:
                    r = ws.max_row + 1
                    month_vals = [_to_toman(cust["months"].get(p, 0.0)) for p in periods]
                    bal_val = f"=SUM({first_month_letter}{r}:{last_month_letter}{r})" if periods else _to_toman(cust["balance_rial"])
                    ws.append([
                        ch["label"],
                        branch["branch_name"],
                        cust["code"],
                        cust["name"],
                        *month_vals,
                        bal_val,
                        _to_toman(cust["returned_rial"]),
                        f"={bal_col}{r}+{ret_col}{r}",
                    ])
                    _style_data_row(ws, r, col_count, fill=_CUSTOMER_FILL, font=_CUSTOMER_FONT, numeric_start_col=first_month_col)
        else:
            for cust in ch["customers"]:
                r = ws.max_row + 1
                month_vals = [_to_toman(cust["months"].get(p, 0.0)) for p in periods]
                bal_val = f"=SUM({first_month_letter}{r}:{last_month_letter}{r})" if periods else _to_toman(cust["balance_rial"])
                ws.append([
                    ch["label"],
                    "—",
                    cust["code"],
                    cust["name"],
                    *month_vals,
                    bal_val,
                    _to_toman(cust["returned_rial"]),
                    f"={bal_col}{r}+{ret_col}{r}",
                ])
                _style_data_row(ws, r, col_count, fill=_CUSTOMER_FILL, font=_CUSTOMER_FONT, numeric_start_col=first_month_col)

    last_data_row = ws.max_row
    ws.auto_filter.ref = f"A1:{get_column_letter(col_count)}{max(last_data_row, 1)}"

    tot_row = last_data_row + 1
    tot_cells: list[Any] = ["جمع کل (ناخالص مشتریان)", "", "", ""]
    for idx in range(first_month_col, col_count + 1):
        ltr = get_column_letter(idx)
        tot_cells.append(f"=SUM({ltr}2:{ltr}{last_data_row})" if last_data_row >= 2 else 0)
    ws.append(tot_cells)
    _style_data_row(ws, tot_row, col_count, fill=_GRAND_FILL, font=_GRAND_FONT, numeric_start_col=first_month_col)

    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 22
    ws.column_dimensions["C"].width = 14
    ws.column_dimensions["D"].width = 34
    for idx in range(first_month_col, col_count + 1):
        ws.column_dimensions[get_column_letter(idx)].width = 18


def _write_notes_sheet(wb: Workbook, channel: str) -> None:
    ws = wb.create_sheet("توضیحات")
    ws.sheet_view.rightToLeft = True
    scope_label = "کل مطالبات و مانده حساب‌ها (۵ کانال)" if channel == "all" else CHANNEL_LABELS.get(channel, channel)
    today_jalali = _fa_digits(format_jalali_date(date.today()) or "")
    lines = [
        f"گزارش اکسل مطالبات و مانده حساب‌ها · محدوده: {scope_label}",
        f"تاریخ خروجی: {today_jalali}",
        "واحد مبالغ: تومان (گردشده به نزدیک‌ترین تومان از مبالغ ریالی دفتر کل).",
        "روش تفکیک ماهانه (FIFO): مانده فعلی هر مشتری بر اساس ماه ثبت بدهی در دفتر حساب و با فرض تسویه بدهی‌های قدیمی‌تر توزیع شده است.",
        "نحوه استفاده از نمای کل به جز در شیت «کل به جز (بازشونده)»:",
        "۱) برای باز یا بسته کردن هر کانال یا هیبرید/شعبه، روی علامت «+» یا «-» کنار ردیف آن در حاشیه شیت کلیک کنید.",
        "۲) از دکمه‌های سطح «1 | 2 | 3» در گوشه بالای حاشیه ردیف‌ها می‌توانید کل کانال‌ها، هیبریدها یا ریز تمام افراد را یک‌جا باز یا بسته کنید.",
        "۳) در شعب کارآمد دارای بستانکاری مشتریان، ردیف «کسر بستانکاری مشتریان شعبه» با علامت منفی لحاظ شده تا جمع ماهانه و جمع کل شعبه دقیقاً با داشبورد برابر باشد.",
        "۴) شیت «ریز افراد» جدول مسطح با فیلتر خودکار برای جست‌وجو و فیلتر سریع مشتریان است.",
    ]
    for idx, line in enumerate(lines, start=1):
        ws.append([line])
        cell = ws.cell(row=idx, column=1)
        cell.font = Font(bold=(idx == 1), color="102A43")
        cell.alignment = Alignment(horizontal="right", vertical="center")
    ws.column_dimensions["A"].width = 115


def build_receivables_monthly_workbook(
    channel: str = "all",
    *,
    karamad_branches: list[dict] | None = None,
    rahkaran_customers: list[dict] | None = None,
    rahkaran_monthly: list[dict] | None = None,
) -> BytesIO:
    """Build a 4-sheet top-down (کل به جز) Excel workbook for receivables and monthly balances."""
    if channel != "all" and channel not in CHANNEL_LABELS:
        raise ValueError(f"Invalid channel: {channel}")

    if karamad_branches is None and rahkaran_customers is None and rahkaran_monthly is None:
        karamad_branches, rahkaran_customers, rahkaran_monthly = _fetch_sources(channel)

    channels_data, periods = _build_channel_tree(
        channel,
        karamad_branches=karamad_branches,
        rahkaran_customers=rahkaran_customers,
        rahkaran_monthly=rahkaran_monthly,
    )

    wb = Workbook()
    _write_hierarchy_sheet(wb, channel, channels_data, periods)
    _write_monthly_summary_sheet(wb, channels_data, periods)
    _write_flat_detail_sheet(wb, channels_data, periods)
    _write_notes_sheet(wb, channel)

    out = BytesIO()
    wb.save(out)
    out.seek(0)
    return out
