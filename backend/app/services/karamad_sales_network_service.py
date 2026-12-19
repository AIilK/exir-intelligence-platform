"""پرونده شبکه فروش کارآمد: هیبرید من ← ویزیتور (بدون نام مشتریان).

ساختار کارآمد (بررسی‌شده روی KDB):
- «هیبرید من» = tblDL با کلاس «هیبرید من ها» (tblDLClass.ID = 28)؛ هر شعبه یک یا چند نفر.
- ویزیتور = tblVisitor (BranchRef، SupervisorRef)؛ هر فاکتور tblFactorF ویزیتور و سرپرست دارد.
- چک دریافتی tblChequeD.FactorRef → tblFactorF.ID (۹۳٪ چک‌های باز)؛ پس چک به ویزیتور فاکتورش نسبت داده می‌شود.
- شناسه و کد شعبه در همه جداول یکی است.

مطالبات: «مانده» فاکتورهای قدیمی در کارآمد به فاکتور تخصیص داده نشده (جمع UnPaid همه سال‌ها
چند برابر مانده دفتر کل است)، بنابراین بدهی شعبه/ویزیتور از مانده دفتر کل مشتریانش خوانده می‌شود:
- شعبه: مشتریانی که شعبه اصلی‌شان همین شعبه است (tblCustomer.BranchRef).
- ویزیتور: FIFO — پرداخت‌ها اول قدیمی‌ترین فاکتورهای مشتری را تسویه می‌کنند، پس مانده بدهی
  مال جدیدترین فاکتورهاست و هر بخش به ویزیتورِ همان فاکتور می‌رسد (هر ریال فقط یک‌بار شمرده می‌شود).
  چک برگشتیِ تسویه‌نشده بدهی قطعی است و به ویزیتورِ فاکتورِ همان چک می‌رسد.
نام مشتری فقط در «جزئیات مانده بدهی» (debt_detail) برمی‌گردد؛ پرونده‌ها و فهرست شبکه نام مشتری ندارند.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from typing import Any

from sqlalchemy import bindparam, text

from app.services.customer_cheque_return_risk import attach_return_risk
from app.services.karamad_live_received_cheque_service import not_guarantee_cheque
from app.services.customer_file_service import (
    KARAMAD_HYBRID_DL_CLASS_ID,
    LAST_INVOICE_COUNT,
    MIN_LAST_INVOICE_AMOUNT_RIAL,
    karamad_invoice_settlements,
)
from app.utils.jalali import format_jalali_date
from app.utils.swr_cache import swr_get

OPEN_CHEQUE_STATUSES = (1, 2, 3, 6, 7, 10)
OPEN_UPCOMING_CHEQUE_STATUSES = (1, 2, 3)  # غیرقطعی، نزد صندوق، واگذار شده (به بانک)
DEFAULT_UPCOMING_CHEQUE_DAYS = 14
COLLECTED_CHEQUE_STATUS = 4
RETURNED_CHEQUE_STATUSES = (6, 7, 8, 10)
JALALI_MONTHS = ("فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور", "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند")
OPEN_RETURNED_CHEQUE_STATUSES = (7,)  # برگشتی نزد مشتری
RETURN_BALANCE_FISCAL_YEAR = 1405
RETURN_BALANCE_CARRYOVER_IDS = (88802, 95547, 88622)
# تسهیم فاکتور (24)، اعلامیه بدهکار و بستانکار (25)، تسهیم چک برگشتی (26)، تسهیم فاکتور برگشتی (30)
SHARING_VOUCHER_KINDS = (24, 25, 26, 30)
# Returned cheques count (shown and in debt attribution) only from the previous Jalali year on
# (e.g. 1404 and 1405), by due date; older ones are left to the ledger/FIFO like any other debt.
RETURNED_YEARS_BACK = 1


def return_balance_window() -> tuple[date, date, tuple[int, ...]]:
    """Return (start_date, end_date, carryover_ids) for the FY return-balance report."""
    import jdatetime

    start = jdatetime.date(RETURN_BALANCE_FISCAL_YEAR, 1, 1).togregorian()
    end = jdatetime.date(RETURN_BALANCE_FISCAL_YEAR + 1, 1, 1).togregorian()
    return start, end, RETURN_BALANCE_CARRYOVER_IDS


def returned_from_date() -> date:
    import jdatetime

    return jdatetime.date(jdatetime.date.today().year - RETURNED_YEARS_BACK, 1, 1).togregorian()


def _returned_window(alias: str) -> str:
    """SQL condition (fixed internal fragment): drop open returned cheques due before :returned_from."""
    statuses = ",".join(str(s) for s in OPEN_RETURNED_CHEQUE_STATUSES)
    prefix = f"{alias}." if alias else ""
    return f"({prefix}[StatusRef] NOT IN ({statuses}) OR {prefix}[DueDate] >= :returned_from)"
# Customer scopes (fixed internal SQL returning tblCustomer.ID; :sid is the branch/visitor id).
VISITOR_CUSTOMERS = "SELECT [CustomerRef] FROM dbo.[tblFactorF] WHERE [VisitorRef] = :sid"
BRANCH_VISITOR_CUSTOMERS = """SELECT x.[CustomerRef] FROM dbo.[tblFactorF] x
    INNER JOIN dbo.[tblVisitor] xv ON xv.[ID] = x.[VisitorRef] WHERE xv.[BranchRef] = :sid"""
BRANCH_MAIN_CUSTOMERS = "SELECT [ID] FROM dbo.[tblCustomer] WHERE [BranchRef] = :sid"
LEDGER_CACHE_SECONDS = 600
FILE_CACHE_SECONDS = 300
# Leavers are recorded in Karamad personnel (tblPR_Employee.LeaveDate); Karamad itself
# keeps them Status=1. Some people still sell after their recorded leave date (e.g. moved
# from employee to contractor), so a leaver must ALSO have no invoice in this many days.
LEFT_GRACE_DAYS = 60


def _left_sql(alias: str, invoice_column: str) -> str:
    """SQL condition: the supervisor/visitor ``alias`` has left the company (fixed internal fragment)."""
    return f"""(
        EXISTS (SELECT 1 FROM (SELECT TOP (1) e.[LeaveDate] FROM dbo.[tblPR_Employee] e
                               WHERE e.[DLRef] = {alias}.[DLRef] ORDER BY e.[EmpDate] DESC, e.[ID] DESC) le
                WHERE le.[LeaveDate] IS NOT NULL AND le.[LeaveDate] <= CAST(GETDATE() AS date))
        AND NOT EXISTS (SELECT 1 FROM dbo.[tblFactorF] rf WHERE rf.[{invoice_column}] = {alias}.[ID]
                        AND rf.[DateE] >= DATEADD(day, -{LEFT_GRACE_DAYS}, CAST(GETDATE() AS date)))
    )"""


SUPERVISOR_LEFT = _left_sql("s", "SupervisorRef")
VISITOR_LEFT = _left_sql("v", "VisitorRef")

_ledger_cache: dict[str, tuple[float, dict[int, dict[str, Any]]]] = {}
_ledger_lock = threading.Lock()
_file_cache: dict[tuple[str, int], tuple[float, dict[str, Any]]] = {}
_file_lock = threading.Lock()


def _num(value: Any) -> float:
    return round(float(value or 0), 2)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _as_date(value: Any) -> date | None:
    if value is None:
        return None
    return value.date() if isinstance(value, datetime) else value


def ledger_positions() -> dict[int, dict[str, Any]]:
    """All customer ledger balances (one ~14s query), cached for 10 minutes."""
    def load():
        from app.services.karamad_customer_account_service import KaramadCustomerAccountService
        return KaramadCustomerAccountService().bulk_account_positions()
    return swr_get(_ledger_cache, _ledger_lock, "positions", LEDGER_CACHE_SECONDS, load)


def _debt(dl_refs: list[int], positions: dict[int, dict[str, Any]]) -> dict[str, Any]:
    balances = [float(positions[d].get("balance_rial") or 0) for d in set(dl_refs) if d in positions]
    open_ar = sum(b for b in balances if b > 0)
    credit = sum(-b for b in balances if b < 0)
    return {
        "open_account_receivable_rial": _num(open_ar),
        "customer_credit_rial": _num(credit),
        "net_receivable_rial": _num(open_ar - credit),
        "debtor_customer_count": sum(1 for b in balances if b > 0),
        "customer_count": len(set(dl_refs)),
    }


def _deduct_credit_fifo(totals: dict[str, float], credit_rial: float) -> dict[str, float]:
    """Deduct branch-level customer credit FIFO starting from the oldest period."""
    from app.services.receivables_months import UNATTRIBUTED

    def _period_order(period: str) -> tuple[int, str]:
        if period == UNATTRIBUTED:
            return (0, period)
        if period == "before_1405":
            return (1, period)
        return (2, period)

    remaining = max(float(credit_rial or 0), 0.0)
    adjusted = dict(totals)
    for period in sorted(adjusted, key=_period_order):
        if remaining <= 0:
            break
        current = max(float(adjusted[period] or 0), 0.0)
        deduct = min(current, remaining)
        adjusted[period] = round(current - deduct, 2)
        remaining = round(remaining - deduct, 2)
    return {p: round(a, 2) for p, a in adjusted.items() if a > 0}


def _returned_ledger_debt(dl_refs: list[int], positions: dict[int, dict[str, Any]], returned: dict[int, float]) -> float:
    """Count only the portion of each customer's returned cheques still in ledger debt."""
    return _num(sum(
        min(max(float(positions.get(dl, {}).get("balance_rial") or 0), 0), returned[dl])
        for dl in set(dl_refs).intersection(returned)
    ))


# Sales are reported like the finance team's Karamad sales report: returns (tblFactorB) are
# subtracted in the year they were booked.
#   ناخالص (gross) = جمع قبل تخفیف (FactorPrice) of sales − returns
#   خالص (net)     = قابل پرداخت (FactorPriceP: after discounts, incl. VAT) of sales − returns
SALES_SOURCE = """(
    SELECT [ID], [BranchRef], [VisitorRef], [FiscalYear], [DateE], [FactorPrice], [FactorPriceP], 0 AS [is_return]
    FROM dbo.[tblFactorF]
    UNION ALL
    SELECT [ID], [BranchRef], [VisitorRef], [FiscalYear], [DateE], -[FactorPrice], -[FactorPriceP], 1
    FROM dbo.[tblFactorB]
)"""
SALES_COLUMNS = """SUM(CASE WHEN f.[is_return] = 0 THEN 1 ELSE 0 END) AS invoice_count,
                   SUM(f.[FactorPrice]) AS gross_amount, SUM(f.[FactorPriceP]) AS net_amount"""


def _sales_fields(cur: Any, prev: Any) -> dict[str, Any]:
    """Current/previous-year sales fields from two SALES_COLUMNS rows (net is the headline figure)."""
    return {
        "current_year_invoice_count": int(cur.get("invoice_count") or 0),
        "current_year_sales_rial": _num(cur.get("net_amount")),
        "current_year_gross_sales_rial": _num(cur.get("gross_amount")),
        "previous_year_invoice_count": int(prev.get("invoice_count") or 0),
        "previous_year_sales_rial": _num(prev.get("net_amount")),
        "previous_year_gross_sales_rial": _num(prev.get("gross_amount")),
    }


def _group_by_customer(invoices, returned) -> tuple[dict[int, list], dict[int, list]]:
    """Invoice rows (DLRef, VisitorRef, FactorPriceP, DateE, optional VoucherDate; newest first) and open
    returned-cheque rows (DLRef, VisitorRef, Price, DueDate) keyed by customer DL."""
    by_invoice: dict[int, list] = {}
    for r in invoices:
        by_invoice.setdefault(int(r["DLRef"]), []).append(
            (int(r["VisitorRef"]) if r["VisitorRef"] is not None else None, float(r["FactorPriceP"] or 0),
             _as_date(r["DateE"]), _as_date(r.get("VoucherDate"))))
    by_returned: dict[int, list] = {}
    for r in returned:
        by_returned.setdefault(int(r["DLRef"]), []).append(
            (int(r["VisitorRef"]) if r["VisitorRef"] is not None else None, float(r["Price"] or 0), _as_date(r["DueDate"])))
    return by_invoice, by_returned


def _allocate_debt(balance: float, invoices: list, returned: list) -> list[dict[str, Any]]:
    """Split one customer's ledger debt into slices, each owned by a visitor.

    An open returned cheque is debt the customer certainly still owes, so it is taken first
    and goes to the visitor of the invoice it paid. The rest follows FIFO: payments settle the
    oldest invoices first, so what is still owed belongs to the newest invoices (``invoices`` is
    newest first). A balance larger than all of that (e.g. an opening balance) is "unmatched" and
    goes to the visitor of the customer's latest invoice.
    """
    latest = next((v for v, *_ in invoices if v is not None), None)
    slices: list[dict[str, Any]] = []
    remaining = balance
    for kind, rows in (("returned_cheque", returned), ("invoice", invoices)):
        for visitor_id, amount, when, *voucher_dates in rows:
            if remaining <= 0:
                return slices
            share = min(remaining, max(amount, 0.0))
            if share > 0:
                remaining -= share
                slices.append({"visitor_id": visitor_id if visitor_id is not None else latest,
                               "kind": kind, "date": when, "amount": share,
                               "voucher_date": voucher_dates[0] if voucher_dates else None})
    if remaining > 0:
        slices.append({"visitor_id": latest, "kind": "unmatched", "date": None, "amount": remaining})
    return slices


def _visitor_debts(invoices, returned, positions: dict[int, dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """Box-1 debt per visitor (see ``_allocate_debt``); credit balances follow the latest invoice."""
    by_invoice, by_returned = _group_by_customer(invoices, returned)
    result: dict[int, dict[str, Any]] = {}

    def slot(visitor_id: int) -> dict[str, Any]:
        return result.setdefault(visitor_id, {"receivable": 0.0, "credit": 0.0, "debtors": set(), "customers": set(),
                                              "by_customer": defaultdict(float), "dates": defaultdict(list),
                                              "months": defaultdict(lambda: defaultdict(float))})

    for dl, rows in by_invoice.items():
        for visitor_id, *_ in rows:
            if visitor_id is not None:
                slot(visitor_id)["customers"].add(dl)
        latest = next((v for v, *_ in rows if v is not None), None)
        balance = float(positions.get(dl, {}).get("balance_rial") or 0)
        if balance < 0 and latest is not None:
            slot(latest)["credit"] += -balance
        for s in _allocate_debt(balance, rows, by_returned.get(dl, [])):
            if s["visitor_id"] is not None:
                slot(s["visitor_id"])["receivable"] += s["amount"]
                slot(s["visitor_id"])["debtors"].add(dl)
                slot(s["visitor_id"])["by_customer"][dl] += s["amount"]
                if s["date"] is not None:  # تاریخ فاکتور (یا سررسید چک برگشتی) همان تکه بدهی
                    slot(s["visitor_id"])["dates"][dl].append(s["date"])
                # ماه شمسی همان تکه («0000/00» = مانده بدون فاکتور، مثل مانده ابتدای دوره)
                month = format_jalali_date(s["date"])[:7] if s["date"] is not None else "0000/00"
                slot(s["visitor_id"])["months"][dl][month] += s["amount"]

    return {
        visitor_id: {
            "open_account_receivable_rial": _num(s["receivable"]),
            "customer_credit_rial": _num(s["credit"]),
            "debtor_customer_count": len(s["debtors"]),
            "customer_count": len(s["customers"]),
            "debtors_detail": sorted(({"dl_ref": dl, "amount_rial": _num(a),
                                       "oldest_date": min(s["dates"][dl]) if s["dates"].get(dl) else None,
                                       "latest_date": max(s["dates"][dl]) if s["dates"].get(dl) else None,
                                       "by_month": {m: _num(a) for m, a in sorted(s["months"][dl].items()) if a > 0}}
                                      for dl, a in s["by_customer"].items() if a > 0),
                                     key=lambda x: -x["amount_rial"]),
        }
        for visitor_id, s in result.items()
    }


def _allocate_visitor_returned_cheques(
    rows: list[Any], positions: dict[int, dict[str, Any]]
) -> dict[int, list[dict[str, Any]]]:
    """Allocate open returned cheques' unpaid balances (newest due date first) capped by each customer's positive ledger balance."""
    cheques: dict[int, list[dict[str, Any]]] = defaultdict(list)
    remaining_by_dl: dict[int, float] = {}
    for r in rows:
        unpaid = float(r["UnPaid"] or 0.0)
        if unpaid <= 0:
            continue
        if r["DLRef"] is not None:
            dl = int(r["DLRef"])
            avail = remaining_by_dl.get(dl)
            if avail is None:
                avail = max(float((positions.get(dl) or {}).get("balance_rial") or 0.0), 0.0)
                remaining_by_dl[dl] = avail
            effective = min(unpaid, avail)
            if effective <= 0:
                continue
            remaining_by_dl[dl] = max(avail - effective, 0.0)
        else:
            effective = unpaid
        cheques[int(r["VisitorRef"])].append({
            "customer_code": _text(r["DLCode"]),
            "customer_name": _text(r["DLName"]),
            "number": _text(r["ChequeNo"]),
            "serial": _text(r["Serial"]),
            "amount_rial": _num(effective),
            "due_date_jalali": format_jalali_date(r["DueDate"]),
            "status": _text(r["StatusName"]),
        })
    return cheques


_EMPTY_DEBT = {"open_account_receivable_rial": 0.0, "customer_credit_rial": 0.0, "debtor_customer_count": 0, "customer_count": 0}


class KaramadSalesNetworkService:
    def __init__(self, engine=None):
        self._engine = engine

    @property
    def engine(self):
        if self._engine is None:
            from app.database.karamad_sqlserver import get_karamad_sqlserver_engine
            self._engine = get_karamad_sqlserver_engine()
        return self._engine

    # ----------------------------------------------------------------- helpers
    def _parallel(self, tasks: dict[str, tuple[Any, tuple]]) -> dict[str, Any]:
        """Run independent sections on separate connections; the shared Karamad server
        is often busy, so sequential sections added up to 10-25s per file."""
        def run(fn, args):
            with self.engine.connect() as connection:
                return fn(connection, *args)
        with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
            futures = {name: pool.submit(run, fn, args) for name, (fn, args) in tasks.items()}
            return {name: f.result() for name, f in futures.items()}

    @staticmethod
    def _cached(key: tuple[str, int], build) -> dict[str, Any]:
        return swr_get(_file_cache, _file_lock, key, FILE_CACHE_SECONDS, build,
                       keep=lambda result: result.get("status") == "success")

    @staticmethod
    def _fiscal_years(connection) -> dict[str, Any]:
        years = connection.execute(text(
            "SELECT [ID], [Name], [DateStart], [DateEnd] FROM dbo.[tblFiscalYear] ORDER BY [DateStart] DESC"
        )).mappings().all()
        today = date.today()
        current = next((y for y in years if _as_date(y["DateStart"]) <= today <= _as_date(y["DateEnd"])), None)
        previous = next((y for y in years if current and _as_date(y["DateEnd"]) < _as_date(current["DateStart"])), None)
        return {
            "current_id": current["ID"] if current else -1,
            "previous_id": previous["ID"] if previous else -1,
            "current_label": _text(current["Name"]) if current else "",
            "previous_label": _text(previous["Name"]) if previous else "",
        }

    @staticmethod
    def _hybrids_by_branch(connection, branch_ids: list[int] | None = None) -> dict[int, list[str]]:
        sql = "SELECT [BranchRef], [Name] FROM dbo.[tblDL] WHERE [ClassRef] = :cls AND [BranchRef] IS NOT NULL"
        params: dict[str, Any] = {"cls": KARAMAD_HYBRID_DL_CLASS_ID}
        query = text(sql + " ORDER BY [Name]")
        if branch_ids is not None:
            query = text(sql + " AND [BranchRef] IN :branches ORDER BY [Name]").bindparams(bindparam("branches", expanding=True))
            params["branches"] = branch_ids or [-1]
        result: dict[int, list[str]] = {}
        for row in connection.execute(query, params).mappings():
            result.setdefault(int(row["BranchRef"]), []).append(_text(row["Name"]))
        return result

    @staticmethod
    def _return_balance_by_branch(positions: dict[int, dict[str, Any]]) -> dict[int, dict[str, Any]]:
        """Group the live Karamad returned-cheque report (same source & ledger split as
        the Financial Management tab) by branch_id."""
        try:
            from app.api.v1.finance_dashboard import _attach_return_report_ledger_split, _karamad_return_balance
            report = _attach_return_report_ledger_split(_karamad_return_balance(), positions)
        except Exception:
            return {}
        grouped: dict[int, dict[str, Any]] = {}
        for row in report.get("rows") or []:
            bid = row.get("branch_id")
            if bid is None:
                continue
            bid = int(bid)
            slot = grouped.setdefault(bid, {
                "remaining_rial": 0.0,
                "in_ledger_rial": 0.0,
                "outside_ledger_rial": 0.0,
                "cheque_count": 0,
                "rows": [],
            })
            slot["remaining_rial"] += float(row.get("remaining_rial") or 0)
            slot["in_ledger_rial"] += float(row.get("in_ledger_rial") or 0)
            slot["outside_ledger_rial"] += float(row.get("outside_ledger_rial") or 0)
            slot["cheque_count"] += len(row.get("cheques") or [])
            slot["rows"].append(row)
        for slot in grouped.values():
            slot["remaining_rial"] = _num(slot["remaining_rial"])
            slot["in_ledger_rial"] = _num(slot["in_ledger_rial"])
            slot["outside_ledger_rial"] = _num(slot["outside_ledger_rial"])
            slot["rows"].sort(key=lambda r: float(r.get("remaining_rial") or 0), reverse=True)
        return grouped

    # ---------------------------------------------------------------- overview
    def overview(self) -> dict[str, Any]:
        return self._cached(("overview", 0), self._overview)

    def _overview(self) -> dict[str, Any]:
        positions = ledger_positions()
        with self.engine.connect() as connection:
            fy = self._fiscal_years(connection)
            hybrids = self._hybrids_by_branch(connection)
            branch_ids = sorted(hybrids)
            expand = lambda sql: text(sql).bindparams(bindparam("branches", expanding=True))  # noqa: E731
            params = {"branches": branch_ids or [-1], "cur": fy["current_id"], "prev": fy["previous_id"]}
            names = {int(r["ID"]): _text(r["Name"]) for r in connection.execute(expand(
                "SELECT [ID], [Name] FROM dbo.[tblBranch] WHERE [ID] IN :branches"), params).mappings()}
            supervisors = {int(r["BranchRef"]): int(r["n"]) for r in connection.execute(expand(
                f"SELECT s.[BranchRef], COUNT(*) AS n FROM dbo.[tblSupervisor] s WHERE s.[Status] = 1 AND NOT {SUPERVISOR_LEFT} AND s.[BranchRef] IN :branches GROUP BY s.[BranchRef]"
            ), params).mappings()}
            visitors = {int(r["BranchRef"]): int(r["n"]) for r in connection.execute(expand(
                f"SELECT v.[BranchRef], COUNT(*) AS n FROM dbo.[tblVisitor] v WHERE v.[Status] = 1 AND NOT {VISITOR_LEFT} AND v.[BranchRef] IN :branches GROUP BY v.[BranchRef]"
            ), params).mappings()}
            sales: dict[tuple[int, Any], Any] = {
                (int(r["BranchRef"]), r["FiscalYear"]): r for r in connection.execute(expand(
                    f"""
                    SELECT [BranchRef], [FiscalYear], {SALES_COLUMNS}
                    FROM {SALES_SOURCE} f
                    WHERE [BranchRef] IN :branches AND [FiscalYear] IN (:cur, :prev)
                    GROUP BY [BranchRef], [FiscalYear]
                    """
                ), params).mappings()
            }
            # مشتری فعال = مشتری (tblCustomer، هر کد جدا) با فاکتور فروش در سال مالی جاری یا قبل
            active_sql = """
                SELECT {group} COUNT(DISTINCT [CustomerRef]) AS active,
                       COUNT(DISTINCT CASE WHEN [FiscalYear] = :cur THEN [CustomerRef] END) AS active_cur
                FROM dbo.[tblFactorF]
                WHERE [BranchRef] IN :branches AND [FiscalYear] IN (:cur, :prev) AND [CustomerRef] IS NOT NULL
                {group_by}
            """
            active = {int(r["BranchRef"]): r for r in connection.execute(expand(
                active_sql.format(group="[BranchRef],", group_by="GROUP BY [BranchRef]")), params).mappings()}
            active_total = connection.execute(expand(active_sql.format(group="", group_by="")), params).mappings().first() or {}
            customers: dict[int, list[int]] = {}
            for r in connection.execute(expand(
                "SELECT [BranchRef], [DLRef] FROM dbo.[tblCustomer] WHERE [DLRef] IS NOT NULL AND [BranchRef] IN :branches"
            ), params).mappings():
                customers.setdefault(int(r["BranchRef"]), []).append(int(r["DLRef"]))
            returned = self._open_returned_amounts(connection, branch_ids)
            cheques = {int(r["BranchRef"]): r for r in connection.execute(text(
                f"""
                SELECT [BranchRef], COUNT(*) AS n, SUM([Price]) AS amount
                FROM dbo.[tblChequeD]
                WHERE [StatusRef] IN ({",".join(str(s) for s in OPEN_CHEQUE_STATUSES)}) AND [BranchRef] IN :branches
                  AND {_returned_window("")} AND {not_guarantee_cheque("dbo.[tblChequeD]")}
                GROUP BY [BranchRef]
                """
            ).bindparams(bindparam("branches", expanding=True)), {**params, "returned_from": returned_from_date()}).mappings()}

        return_by_branch = self._return_balance_by_branch(positions)
        rows = []
        for bid in branch_ids:
            cur = sales.get((bid, fy["current_id"]), {})
            prev = sales.get((bid, fy["previous_id"]), {})
            debt = _debt(customers.get(bid, []), positions)
            ret = return_by_branch.get(bid) or {}
            ret_remaining = _num(ret.get("remaining_rial"))
            ret_in_ledger = _num(ret.get("in_ledger_rial"))
            ret_outside = _num(ret.get("outside_ledger_rial"))
            rows.append({
                "branch_id": bid,
                "branch_name": names.get(bid, str(bid)),
                "hybrids": hybrids.get(bid, []),
                "active_supervisor_count": supervisors.get(bid, 0),
                "active_visitor_count": visitors.get(bid, 0),
                "active_customer_count": int((active.get(bid) or {}).get("active") or 0),
                "active_customer_current_year_count": int((active.get(bid) or {}).get("active_cur") or 0),
                **_sales_fields(cur, prev),
                "debt": debt,
                "returned_debt_rial": _returned_ledger_debt(customers.get(bid, []), positions, returned),
                "return_balance_rial": ret_remaining,
                "return_balance_in_ledger_rial": ret_in_ledger,
                "return_balance_outside_ledger_rial": ret_outside,
                "return_cheque_count": int(ret.get("cheque_count") or 0),
                "account_balance_rial": _num(debt["net_receivable_rial"] - ret_in_ledger),
                "open_cheque_count": int((cheques.get(bid) or {}).get("n") or 0),
                "open_cheque_amount_rial": _num((cheques.get(bid) or {}).get("amount")),
            })
        rows.sort(key=lambda r: r["current_year_sales_rial"], reverse=True)
        return {
            "status": "success",
            "current_year_label": fy["current_label"],
            "previous_year_label": fy["previous_label"],
            "branches": rows,
            "summary": {
                "hybrid_count": sum(len(r["hybrids"]) for r in rows),
                "branch_count": len(rows),
                "active_visitor_count": sum(r["active_visitor_count"] for r in rows),
                # کل یکتا (مشتری‌ای که در دو شعبه خرید کرده یک بار شمرده می‌شود)
                "active_customer_count": int(active_total.get("active") or 0),
                "active_customer_current_year_count": int(active_total.get("active_cur") or 0),
                **{key: _num(sum(r[key] for r in rows)) for key in (
                    "current_year_sales_rial", "current_year_gross_sales_rial",
                    "previous_year_sales_rial", "previous_year_gross_sales_rial")},
                "open_account_receivable_rial": _num(sum(r["debt"]["open_account_receivable_rial"] for r in rows)),
                "customer_credit_rial": _num(sum(r["debt"]["customer_credit_rial"] for r in rows)),
                "net_receivable_rial": _num(sum(r["debt"]["net_receivable_rial"] for r in rows)),
                "account_balance_rial": _num(sum(r["account_balance_rial"] for r in rows)),
                "return_balance_rial": _num(sum(r["return_balance_rial"] for r in rows)),
                "return_balance_in_ledger_rial": _num(sum(r["return_balance_in_ledger_rial"] for r in rows)),
                "return_balance_outside_ledger_rial": _num(sum(r["return_balance_outside_ledger_rial"] for r in rows)),
                "return_cheque_count": sum(r["return_cheque_count"] for r in rows),
            },
            "debt_note": "مطالبات هر شعبه برابر با مانده خالص معین ۱۳۱۳ (بدهکاران منهای بستانکاران) و چک برگشتی مطابق گزارش خزانه‌داری کارآمد (هم‌منطق با تب مدیریت مالی) است.",
        }

    # ------------------------------------------------------------------- files
    @staticmethod
    def _open_returned_amounts(connection, branch_ids: list[int]) -> dict[int, float]:
        statuses = ",".join(str(status) for status in OPEN_RETURNED_CHEQUE_STATUSES)
        return_start, return_end, carryover_ids = return_balance_window()
        query = text(f"""
            SELECT d.[DLRef], SUM(r.[UnPaid]) AS amount
            FROM dbo.[tblChequeD] d
            INNER JOIN dbo.[vwReturnChequeRemain] r ON r.[inx] = d.[inx]
            WHERE d.[StatusRef] IN ({statuses})
              AND r.[UnPaid] > 0
              AND ((d.[DueDate] >= :return_start AND d.[DueDate] < :return_end) OR d.[inx] IN :carryover_ids)
              AND d.[DLRef] IN (SELECT [DLRef] FROM dbo.[tblCustomer] WHERE [BranchRef] IN :branches)
            GROUP BY d.[DLRef]
        """).bindparams(
            bindparam("branches", expanding=True),
            bindparam("carryover_ids", expanding=True),
        )
        return {
            int(row["DLRef"]): _num(row["amount"])
            for row in connection.execute(
                query,
                {
                    "branches": branch_ids or [-1],
                    "return_start": return_start,
                    "return_end": return_end,
                    "carryover_ids": list(carryover_ids),
                },
            ).mappings()
        }

    def _load_monthly_account_balances(self, *, include_customers: bool = False) -> dict[str, Any]:
        from app.services.karamad_customer_account_service import LEDGER_READ_ISOLATION

        branches = self.overview()["branches"]
        branch_ids = [branch["branch_id"] for branch in branches]
        if not branch_ids:
            return {"status": "success", "rows": []}
        positions = ledger_positions()
        customers = defaultdict(set)
        customer_info: dict[int, dict[str, str]] = {}
        with self.engine.connect().execution_options(isolation_level=LEDGER_READ_ISOLATION) as connection:
            scope = "SELECT [ID] FROM dbo.[tblCustomer] WHERE [BranchRef] IN :branches"
            params = {"branches": branch_ids}
            cols = (
                "cu.[DLRef], cu.[BranchRef], cu.[Code], cu.[Name], dl.[Name] AS [DLName]"
                if include_customers
                else "cu.[DLRef], cu.[BranchRef]"
            )
            dl_join = "LEFT JOIN dbo.[tblDL] dl ON dl.[ID] = cu.[DLRef]" if include_customers else ""
            query = text(f"""
                SELECT {cols} FROM dbo.[tblCustomer] cu
                {dl_join}
                WHERE cu.[DLRef] IS NOT NULL AND cu.[ID] IN ({scope})
            """).bindparams(bindparam("branches", expanding=True))
            for row in connection.execute(query, params).mappings():
                dl = int(row["DLRef"])
                customers[int(row["BranchRef"])].add(dl)
                if include_customers and dl not in customer_info:
                    customer_info[dl] = {
                        "code": _text(row["Code"]),
                        "name": _text(row.get("DLName")) or _text(row.get("Name")),
                    }
            returned = self._open_returned_amounts(connection, branch_ids)
            balances = {
                dl: max(float(positions.get(dl, {}).get("balance_rial") or 0) - returned.get(dl, 0), 0)
                for dl in set().union(*customers.values())
            }
            months = self._monthly_debt(connection, scope, params, balances, year_month=True)

        result = []
        for branch in branches:
            branch_id = branch["branch_id"]
            totals = defaultdict(float)
            for dl in customers[branch_id]:
                for period, amount in months[dl].items():
                    totals[period] += amount
            credit = float((branch.get("debt") or {}).get("customer_credit_rial") or 0)
            net_months = _deduct_credit_fifo(totals, credit)
            if not include_customers:
                result.append({
                    "branch_id": branch_id,
                    "months": net_months,
                })
                continue

            credit_months = {
                period: round(totals[period] - net_months.get(period, 0.0), 2)
                for period in totals
                if totals[period] - net_months.get(period, 0.0) > 0.01
            }
            customer_rows = []
            for dl in customers[branch_id]:
                bal = round(balances.get(dl, 0.0), 2)
                ret = round(float(returned.get(dl, 0) or 0), 2)
                if bal <= 0 and ret <= 0:
                    continue
                info = customer_info.get(dl) or {}
                customer_rows.append({
                    "dl_ref": dl,
                    "code": info.get("code", ""),
                    "name": info.get("name", ""),
                    "balance_rial": bal,
                    "returned_rial": ret,
                    "months": {p: round(a, 2) for p, a in months.get(dl, {}).items() if a > 0},
                })
            customer_rows.sort(key=lambda r: (r["balance_rial"] + r["returned_rial"], r["balance_rial"]), reverse=True)
            result.append({
                "branch_id": branch_id,
                "branch_name": branch["branch_name"],
                "months": net_months,
                "credit_rial": round(credit, 2),
                "credit_months": credit_months,
                "returned_rial": round(float(branch.get("returned_debt_rial") or 0), 2),
                "customers": customer_rows,
            })
        return {"status": "success", "rows": result}

    def monthly_account_balances(self) -> list[dict[str, Any]]:
        return self._cached(
            ("monthly_account_balances", 0),
            lambda: self._load_monthly_account_balances(include_customers=False),
        )["rows"]

    def monthly_account_balances_detailed(self) -> list[dict[str, Any]]:
        return self._cached(
            ("monthly_account_balances_detailed", 0),
            lambda: self._load_monthly_account_balances(include_customers=True),
        )["rows"]

    def branch_file(self, branch_id: int) -> dict[str, Any]:
        return self._cached(("branch", int(branch_id)), lambda: self._branch_file(int(branch_id)))

    def _fiscal_years_cached(self) -> dict[str, Any]:
        with _file_lock:
            hit = _file_cache.get(("fiscal_years", 0))
            if hit and time.time() - hit[0] < 3600:
                return hit[1]
        with self.engine.connect() as connection:
            fy = self._fiscal_years(connection)
        with _file_lock:
            _file_cache[("fiscal_years", 0)] = (time.time(), fy)
        return fy

    # Every round trip to the Karamad server costs ~0.5s, so each file runs its
    # sections (header, sales/debt, cheques, visitors) concurrently.
    def _branch_file(self, branch_id: int) -> dict[str, Any]:
        fy = self._fiscal_years_cached()
        parts = self._parallel({
            "header": (self._branch_header, (branch_id,)),
            "file": (self._branch_core, (fy, branch_id)),
            "cheques": (self._cheques, ("d.[BranchRef] = :scope_id", branch_id)),
            "visitors": (self._branch_visitors, (fy, branch_id)),
        })
        if parts["header"] is None:
            return {"status": "not_found"}
        positions = ledger_positions()
        branch_ret = self._return_balance_by_branch(positions).get(int(branch_id)) or {
            "remaining_rial": 0.0,
            "in_ledger_rial": 0.0,
            "outside_ledger_rial": 0.0,
            "cheque_count": 0,
            "rows": [],
        }
        debt = parts["file"].get("debt") or {}
        net_recv = float(debt.get("net_receivable_rial") if debt.get("net_receivable_rial") is not None else debt.get("open_account_receivable_rial") or 0)
        return {
            **parts["file"],
            **parts["header"],
            "cheques": parts["cheques"],
            "visitors": parts["visitors"],
            "return_balance": branch_ret,
            "account_balance_rial": _num(net_recv - float(branch_ret["in_ledger_rial"])),
            "scope": "branch",
            "branch_id": branch_id,
        }

    def _branch_header(self, connection, branch_id: int) -> dict[str, Any] | None:
        branch = connection.execute(text(
            "SELECT [ID], [Name] FROM dbo.[tblBranch] WHERE [ID] = :bid"), {"bid": branch_id}).mappings().first()
        if not branch:
            return None
        supervisors = [_text(r["Name"]) for r in connection.execute(text(
            f"SELECT s.[Name] FROM dbo.[tblSupervisor] s WHERE s.[BranchRef] = :bid AND s.[Status] = 1 AND NOT {SUPERVISOR_LEFT} ORDER BY s.[Name]"
        ), {"bid": branch_id}).mappings()]
        return {
            "branch_name": _text(branch["Name"]),
            "hybrids": self._hybrids_by_branch(connection, [branch_id]).get(branch_id, []),
            "supervisors": supervisors,
        }

    def _branch_core(self, connection, fy: dict[str, Any], branch_id: int) -> dict[str, Any]:
        dl_refs = [int(r[0]) for r in connection.execute(text(
            "SELECT [DLRef] FROM dbo.[tblCustomer] WHERE [BranchRef] = :bid AND [DLRef] IS NOT NULL"
        ), {"bid": branch_id}).all()]
        return self._file(connection, fy, "f.[BranchRef] = :scope_id", branch_id, dl_refs)

    def visitor_file(self, visitor_id: int) -> dict[str, Any]:
        return self._cached(("visitor", int(visitor_id)), lambda: self._visitor_file(int(visitor_id)))

    def _visitor_file(self, visitor_id: int) -> dict[str, Any]:
        fy = self._fiscal_years_cached()
        parts = self._parallel({
            "header": (self._visitor_header, (visitor_id,)),
            "file": (self._visitor_core, (fy, visitor_id)),
            "cheques": (self._cheques, ("fx.[VisitorRef] = :scope_id", visitor_id)),
        })
        if parts["header"] is None:
            return {"status": "not_found"}
        return {
            **parts["file"],
            **parts["header"],
            "cheques": parts["cheques"],
            "scope": "visitor",
            "visitor_id": visitor_id,
        }

    def _visitor_header(self, connection, visitor_id: int) -> dict[str, Any] | None:
        visitor = connection.execute(text(
            f"""
            SELECT v.[ID], v.[Name], v.[Status], v.[BranchRef], b.[Name] AS BranchName, s.[Name] AS SupervisorName,
                   (SELECT TOP (1) s.[Name] FROM dbo.[tblFactorF] ff
                    INNER JOIN dbo.[tblSupervisor] s ON s.[ID] = ff.[SupervisorRef]
                    WHERE ff.[VisitorRef] = v.[ID] AND NOT {SUPERVISOR_LEFT}
                    ORDER BY ff.[DateE] DESC, ff.[ID] DESC) AS InvoiceSupervisor
            FROM dbo.[tblVisitor] v
            LEFT JOIN dbo.[tblBranch] b ON b.[ID] = v.[BranchRef]
            LEFT JOIN dbo.[tblSupervisor] s ON s.[ID] = v.[SupervisorRef] AND NOT {SUPERVISOR_LEFT}
            WHERE v.[ID] = :vid
            """
        ), {"vid": visitor_id}).mappings().first()
        if not visitor:
            return None
        branch_id = visitor["BranchRef"]
        return {
            "visitor_name": _text(visitor["Name"]),
            "active": bool(visitor["Status"]),
            "branch_id": int(branch_id) if branch_id is not None else None,
            "branch_name": _text(visitor["BranchName"]),
            "supervisor": _text(visitor["SupervisorName"]) or _text(visitor["InvoiceSupervisor"]),
            "hybrids": self._hybrids_by_branch(connection, [int(branch_id)]).get(int(branch_id), []) if branch_id is not None else [],
        }

    @staticmethod
    def _customer_invoices(connection, customer_scope: str, params: dict[str, Any], *, include_voucher_date: bool = False):
        """Every invoice (all visitors, all years) of the customers in ``customer_scope``
        (a fixed internal SQL fragment), ordered for ``_group_by_customer``."""
        voucher_date = ", v.[DateE] AS [VoucherDate]" if include_voucher_date else ""
        voucher_join = "LEFT JOIN dbo.[tblVoucher] v ON v.[ID] = f.[VoucherRef]" if include_voucher_date else ""
        return connection.execute(text(
            f"""
            SELECT cu.[DLRef], f.[VisitorRef], f.[FactorPriceP], f.[DateE]{voucher_date}
            FROM dbo.[tblFactorF] f INNER JOIN dbo.[tblCustomer] cu ON cu.[ID] = f.[CustomerRef]
            {voucher_join}
            WHERE cu.[DLRef] IS NOT NULL AND f.[CustomerRef] IN ({customer_scope})
            ORDER BY cu.[DLRef], f.[DateE] DESC, f.[ID] DESC
            """
        ), params).mappings().all()

    @staticmethod
    def _customer_returned_cheques(connection, customer_scope: str, params: dict[str, Any]):
        """Open (not yet settled) returned cheques of the customers in ``customer_scope``."""
        statuses = ",".join(str(s) for s in OPEN_RETURNED_CHEQUE_STATUSES)
        return_start, return_end, carryover_ids = return_balance_window()
        query = text(
            f"""
            SELECT d.[DLRef], fx.[VisitorRef], r.[UnPaid] AS [Price], d.[DueDate]
            FROM dbo.[tblChequeD] d
            INNER JOIN dbo.[vwReturnChequeRemain] r ON r.[inx] = d.[inx]
            LEFT JOIN dbo.[tblFactorF] fx ON fx.[ID] = d.[FactorRef]
            WHERE d.[StatusRef] IN ({statuses}) AND r.[UnPaid] > 0
              AND ((d.[DueDate] >= :return_start AND d.[DueDate] < :return_end) OR d.[inx] IN :carryover_ids)
              AND d.[DLRef] IN (SELECT cu.[DLRef] FROM dbo.[tblCustomer] cu WHERE cu.[ID] IN ({customer_scope}))
            ORDER BY d.[DLRef], d.[DueDate] DESC
            """
        ).bindparams(bindparam("carryover_ids", expanding=True))
        return connection.execute(
            query,
            {
                **params,
                "return_start": return_start,
                "return_end": return_end,
                "carryover_ids": list(carryover_ids),
            },
        ).mappings().all()

    def _visitor_core(self, connection, fy: dict[str, Any], visitor_id: int) -> dict[str, Any]:
        # Debt attribution: returned cheques + FIFO over the invoices of every customer this visitor sold to.
        scope, params = VISITOR_CUSTOMERS, {"sid": visitor_id}
        debt = _visitor_debts(
            self._customer_invoices(connection, scope, params),
            self._customer_returned_cheques(connection, scope, params),
            ledger_positions(),
        ).get(visitor_id, _EMPTY_DEBT)
        return self._file(connection, fy, "f.[VisitorRef] = :scope_id", visitor_id, [], debt=debt)

    def _file(self, connection, fy: dict[str, Any], invoice_scope: str, scope_id: int, dl_refs: list[int],
              debt: dict[str, Any] | None = None) -> dict[str, Any]:
        # invoice_scope (like cheque_scope in _cheques) is a fixed internal SQL fragment, never user input.
        params = {"scope_id": scope_id, "cur": fy["current_id"], "prev": fy["previous_id"]}
        by_year = connection.execute(text(
            f"""
            SELECT f.[FiscalYear], {SALES_COLUMNS},
                   MIN(CASE WHEN f.[is_return] = 0 THEN f.[DateE] END) AS first_date,
                   MAX(CASE WHEN f.[is_return] = 0 THEN f.[DateE] END) AS last_date
            FROM {SALES_SOURCE} f WHERE {invoice_scope} GROUP BY f.[FiscalYear]
            """
        ), params).mappings().all()
        year = {r["FiscalYear"]: r for r in by_year}
        cur, prev = year.get(fy["current_id"], {}), year.get(fy["previous_id"], {})
        stats = {
            "invoice_count": int(sum(r["invoice_count"] or 0 for r in by_year)),
            "sales_amount_rial": _num(sum(float(r["net_amount"] or 0) for r in by_year)),
            "gross_sales_amount_rial": _num(sum(float(r["gross_amount"] or 0) for r in by_year)),
            **_sales_fields(cur, prev),
            "first_invoice_date_jalali": format_jalali_date(min((r["first_date"] for r in by_year if r["first_date"]), default=None)),
            "last_invoice_date_jalali": format_jalali_date(max((r["last_date"] for r in by_year if r["last_date"]), default=None)),
        }

        last = [
            {
                "invoice_id": int(r["ID"]),
                "number": _text(r["Code"]),
                "date": r["DateE"],
                "amount_rial": _num(r["FactorPriceP"]),
                "visitor_name": _text(r["VisitorName"]),
            }
            for r in connection.execute(text(
                f"""
                SELECT TOP ({LAST_INVOICE_COUNT}) f.[ID], f.[Code], f.[DateE], f.[FactorPriceP], v.[Name] AS VisitorName
                FROM dbo.[tblFactorF] f LEFT JOIN dbo.[tblVisitor] v ON v.[ID] = f.[VisitorRef] AND NOT {VISITOR_LEFT}
                WHERE {invoice_scope} AND f.[FiscalYear] = :cur AND f.[FactorPriceP] >= :min_amount
                ORDER BY f.[DateE] DESC, f.[ID] DESC
                """
            ), {**params, "min_amount": MIN_LAST_INVOICE_AMOUNT_RIAL}).mappings()
        ]
        current_unpaid = connection.execute(text(
            f"""
            SELECT COALESCE(SUM(CASE WHEN r.[UnPaid] > 0 THEN r.[UnPaid] END), 0) AS unpaid,
                   SUM(CASE WHEN r.[UnPaid] > 0 THEN 1 ELSE 0 END) AS unpaid_count
            FROM dbo.[tblFactorF] f INNER JOIN dbo.[vwFactorFRemain] r ON r.[ID] = f.[ID]
            WHERE {invoice_scope} AND f.[FiscalYear] = :cur
            """
        ), params).mappings().one()

        return {
            "status": "success",
            "current_year_label": fy["current_label"],
            "previous_year_label": fy["previous_label"],
            "sales_stats": stats,
            "last_invoices": karamad_invoice_settlements(connection, last),
            "debt": {
                **(debt if debt is not None else _debt(dl_refs, ledger_positions())),
                "current_year_unpaid_invoice_rial": _num(current_unpaid["unpaid"]),
                "current_year_unpaid_invoice_count": int(current_unpaid["unpaid_count"] or 0),
            },
        }

    def _branch_visitors(self, connection, fy: dict[str, Any], branch_id: int) -> list[dict[str, Any]]:
        params = {"bid": branch_id, "cur": fy["current_id"], "prev": fy["previous_id"]}
        rows = connection.execute(text(
            f"""
            SELECT v.[ID], v.[Name], v.[Status], s.[Name] AS SupervisorName,
                   SUM(CASE WHEN f.[FiscalYear] = :cur THEN 1 ELSE 0 END) AS cur_count,
                   SUM(CASE WHEN f.[FiscalYear] = :prev THEN 1 ELSE 0 END) AS prev_count,
                   MAX(f.[DateE]) AS last_date,
                   MAX(CASE WHEN f.[DateE] = lastf.[DateE] THEN f.[SupervisorRef] END) AS last_supervisor_ref
            FROM dbo.[tblVisitor] v
            LEFT JOIN dbo.[tblSupervisor] s ON s.[ID] = v.[SupervisorRef] AND NOT {SUPERVISOR_LEFT}
            LEFT JOIN dbo.[tblFactorF] f ON f.[VisitorRef] = v.[ID] AND f.[FiscalYear] IN (:cur, :prev)
            OUTER APPLY (SELECT MAX(x.[DateE]) AS [DateE] FROM dbo.[tblFactorF] x
                         WHERE x.[VisitorRef] = v.[ID] AND x.[FiscalYear] IN (:cur, :prev)) lastf
            WHERE v.[BranchRef] = :bid AND NOT {VISITOR_LEFT}
            GROUP BY v.[ID], v.[Name], v.[Status], s.[Name]
            """
        ), params).mappings().all()
        sales: dict[tuple[int, Any], Any] = {
            (int(s["VisitorRef"]), s["FiscalYear"]): s for s in connection.execute(text(
                f"""
                SELECT f.[VisitorRef], f.[FiscalYear], {SALES_COLUMNS}
                FROM {SALES_SOURCE} f INNER JOIN dbo.[tblVisitor] v ON v.[ID] = f.[VisitorRef]
                WHERE v.[BranchRef] = :bid AND f.[FiscalYear] IN (:cur, :prev)
                GROUP BY f.[VisitorRef], f.[FiscalYear]
                """
            ), params).mappings()
        }
        sup_ids = sorted({int(r["last_supervisor_ref"]) for r in rows if r["last_supervisor_ref"] is not None and not r["SupervisorName"]})
        sup_names = {
            int(r["ID"]): _text(r["Name"]) for r in connection.execute(text(
                f"SELECT s.[ID], s.[Name] FROM dbo.[tblSupervisor] s WHERE s.[ID] IN :ids AND NOT {SUPERVISOR_LEFT}"
            ).bindparams(bindparam("ids", expanding=True)), {"ids": sup_ids or [-1]}).mappings()
        }
        # Debt per visitor: same attribution as the visitor file, over every customer the branch's visitors sold to.
        scope, scope_params = BRANCH_VISITOR_CUSTOMERS, {"sid": branch_id}
        debts = _visitor_debts(
            self._customer_invoices(connection, scope, scope_params),
            self._customer_returned_cheques(connection, scope, scope_params),
            ledger_positions(),
        )

        result = []
        for r in rows:
            active = bool(r["Status"])
            if not active and not (r["cur_count"] or r["prev_count"]):
                continue  # inactive and silent for two years: not part of the current network
            result.append({
                "visitor_id": int(r["ID"]),
                "visitor_name": _text(r["Name"]),
                "active": active,
                "supervisor": _text(r["SupervisorName"]) or sup_names.get(int(r["last_supervisor_ref"] or -1), ""),
                **_sales_fields(sales.get((int(r["ID"]), fy["current_id"]), {}), sales.get((int(r["ID"]), fy["previous_id"]), {})),
                "last_invoice_date_jalali": format_jalali_date(r["last_date"]),
                "debt": debts.get(int(r["ID"]), _EMPTY_DEBT),
            })
        result.sort(key=lambda x: (x["current_year_sales_rial"], x["previous_year_sales_rial"]), reverse=True)
        return result

    # ------------------------------------------------- visitors' debt (commission sheet)
    def visitor_finance(self, upcoming_days: int = DEFAULT_UPCOMING_CHEQUE_DAYS) -> dict[str, Any]:
        """Debt, open returned cheques, and upcoming cheques of every hybrid visitor in one call (page «تحقق و پورسانت»)."""
        days = max(0, int(upcoming_days))
        return self._cached(("visitor_finance", days), lambda: self._visitor_finance(days))

    def _visitor_finance(self, upcoming_days: int = DEFAULT_UPCOMING_CHEQUE_DAYS) -> dict[str, Any]:
        with self.engine.connect() as connection:
            branch_ids = sorted(self._hybrids_by_branch(connection))
            # شعبه زنجیره‌ای هم در جدول پورسانت می‌آید (sales/backend/commission.CHANNEL_BRANCHES)
            branch_ids += [int(r["ID"]) for r in connection.execute(text(
                "SELECT [ID] FROM dbo.[tblBranch] WHERE REPLACE(REPLACE([Name], NCHAR(1610), NCHAR(1740)), NCHAR(8204), N' ') = N'زنجیره ای' OPTION(MAXDOP 1)"
            )).mappings() if int(r["ID"]) not in branch_ids]
            ids = ",".join(str(int(b)) for b in branch_ids) or "-1"
            visitors = connection.execute(text(
                f"""
                SELECT v.[ID], v.[Code], v.[Name], b.[Code] AS BranchCode, b.[Name] AS BranchName
                FROM dbo.[tblVisitor] v INNER JOIN dbo.[tblBranch] b ON b.[ID] = v.[BranchRef]
                WHERE v.[BranchRef] IN ({ids})
                OPTION(MAXDOP 1)
                """
            )).mappings().all()
            hybrid_vids = {int(v["ID"]) for v in visitors}
            # Same attribution as the visitor file: returned cheques first, then FIFO over the invoices
            # of every customer these visitors sold to.
            scope = f"""SELECT x.[CustomerRef] FROM dbo.[tblFactorF] x
                INNER JOIN dbo.[tblVisitor] xv ON xv.[ID] = x.[VisitorRef] WHERE xv.[BranchRef] IN ({ids})"""
            invoices_rows = self._customer_invoices(connection, scope, {})
            latest_visitor_by_dl: dict[int, int] = {}
            for inv in invoices_rows:
                dl = int(inv["DLRef"])
                vid_raw = inv["VisitorRef"]
                if dl not in latest_visitor_by_dl and vid_raw is not None and int(vid_raw) in hybrid_vids:
                    latest_visitor_by_dl[dl] = int(vid_raw)
            positions = ledger_positions()
            debts = _visitor_debts(
                invoices_rows,
                self._customer_returned_cheques(connection, scope, {}),
                positions,
            )
            # Open returned cheques by the visitor of the invoice they paid: unpaid remainder
            # (vwReturnChequeRemain.UnPaid) capped by each customer's positive ledger balance.
            statuses = ",".join(str(s) for s in OPEN_RETURNED_CHEQUE_STATUSES)
            returned_rows = connection.execute(text(
                f"""
                SELECT fx.[VisitorRef], d.[DLRef], dl.[Code] AS DLCode, dl.[Name] AS DLName,
                       d.[Code] AS ChequeNo, d.[Serial], r.[UnPaid] AS UnPaid, d.[DueDate],
                       st.[Name] AS StatusName
                FROM dbo.[tblChequeD] d
                INNER JOIN dbo.[vwReturnChequeRemain] r ON r.[inx] = d.[inx]
                INNER JOIN dbo.[tblFactorF] fx ON fx.[ID] = d.[FactorRef]
                INNER JOIN dbo.[tblVisitor] v ON v.[ID] = fx.[VisitorRef]
                LEFT JOIN dbo.[tblDL] dl ON dl.[ID] = d.[DLRef]
                LEFT JOIN dbo.[tblChequeDStatus] st ON st.[Code] = d.[StatusRef]
                WHERE d.[StatusRef] IN ({statuses}) AND r.[UnPaid] > 0
                  AND d.[DueDate] >= :returned_from
                  AND v.[BranchRef] IN ({ids}) AND {not_guarantee_cheque("d")}
                ORDER BY d.[DueDate] DESC, d.[inx] DESC
                OPTION(MAXDOP 1)
                """
            ), {"returned_from": returned_from_date()}).mappings().all()
            cheques = _allocate_visitor_returned_cheques(returned_rows, positions)

            # چک‌های در شرف سررسید (غیرقطعی، نزد صندوق، واگذار شده) بدون چک تضمینی
            today = date.today()
            up_statuses = ",".join(str(s) for s in OPEN_UPCOMING_CHEQUE_STATUSES)
            upcoming_raw: list[tuple[int, int | None, dict[str, Any]]] = []
            up_dl_refs: set[int] = set()
            for r in connection.execute(text(
                f"""
                SELECT fx.[VisitorRef] AS FactorVisitorRef,
                       d.[DLRef], d.[DL2Ref], d.[DL3Ref], d.[Code] AS ChequeNo, d.[Serial],
                       d.[Price], d.[DueDate], st.[Name] AS StatusName, bk.[Name] AS BankName
                FROM dbo.[tblChequeD] d
                LEFT JOIN dbo.[tblFactorF] fx ON fx.[ID] = d.[FactorRef]
                LEFT JOIN dbo.[tblChequeDStatus] st ON st.[Code] = d.[StatusRef]
                LEFT JOIN dbo.[tblBankList] bk ON bk.[Code] = d.[BankIDRef]
                WHERE d.[StatusRef] IN ({up_statuses}) AND {not_guarantee_cheque("d")}
                  AND d.[DueDate] >= CAST(GETDATE() AS date)
                  AND d.[DueDate] < DATEADD(day, :days_plus_one, CAST(GETDATE() AS date))
                ORDER BY d.[DueDate] ASC, d.[inx] ASC
                OPTION(MAXDOP 1)
                """
            ), {"days_plus_one": int(upcoming_days) + 1}).mappings():
                fvid = int(r["FactorVisitorRef"]) if r["FactorVisitorRef"] is not None else None
                matched_dl = next(
                    (int(x) for x in (r["DLRef"], r["DL2Ref"], r["DL3Ref"]) if x is not None and int(x) in latest_visitor_by_dl),
                    None,
                )
                vid: int | None = None
                if fvid is not None and fvid in hybrid_vids:
                    vid = fvid
                elif matched_dl is not None:
                    vid = latest_visitor_by_dl[matched_dl]
                if vid is None:
                    continue
                cust_dl = matched_dl if matched_dl is not None else (
                    int(r["DLRef"]) if r["DLRef"] is not None else (
                        int(r["DL2Ref"]) if r["DL2Ref"] is not None else (int(r["DL3Ref"]) if r["DL3Ref"] is not None else None)
                    )
                )
                if cust_dl is not None:
                    up_dl_refs.add(cust_dl)
                due = _as_date(r["DueDate"])
                upcoming_raw.append((
                    vid,
                    cust_dl,
                    {
                        "number": _text(r["ChequeNo"]),
                        "serial": _text(r["Serial"]),
                        "due_date_jalali": format_jalali_date(due),
                        "days_to_due": (due - today).days if due else None,
                        "bank": _text(r["BankName"]),
                        "status": _text(r["StatusName"]),
                        "amount_rial": _num(r["Price"]),
                    },
                ))

            # فاکتورهای توزیع‌نشده هر ویزیتور، با همان تعریف تب «توزیع بار»: سال مالی جاری، حواله خروج ندارد
            # (خروجی کمتر از ۱) و کاملاً مرجوع نشده؛ مبلغ = مبلغ فاکتور
            fy = self._fiscal_years(connection)
            undist: dict[int, list[dict[str, Any]]] = defaultdict(list)
            for r in connection.execute(text(
                f"""
                SELECT f.[VisitorRef], f.[Code], f.[DateE], f.[FactorPriceP], cu.[Name] AS CustomerName, cu.[Code] AS CustomerCode
                FROM dbo.[tblFactorF] f INNER JOIN dbo.[tblVisitor] v ON v.[ID] = f.[VisitorRef]
                LEFT JOIN dbo.[tblCustomer] cu ON cu.[ID] = f.[CustomerRef]
                WHERE f.[FiscalYear] = :fy AND f.[FactorPriceP] >= :min_amount AND v.[BranchRef] IN ({ids})
                  AND NOT EXISTS (SELECT 1 FROM dbo.[tblExit] e WHERE e.[ID] = f.[ExitRef] AND e.[Code] >= 1)
                  AND NOT EXISTS (SELECT 1 FROM dbo.[tblFactorB] rb WHERE rb.[FactorFRef] = f.[ID]
                                  GROUP BY rb.[FactorFRef] HAVING SUM(rb.[FactorPriceP]) >= f.[FactorPriceP])
                ORDER BY f.[DateE], f.[ID]
                OPTION(MAXDOP 1)
                """
            ), {"fy": fy["current_id"], "min_amount": MIN_LAST_INVOICE_AMOUNT_RIAL}).mappings():
                undist[int(r["VisitorRef"])].append({
                    "number": _text(r["Code"]), "date_jalali": format_jalali_date(r["DateE"]),
                    "customer_code": _text(r["CustomerCode"]), "customer_name": _text(r["CustomerName"]),
                    "amount_rial": _num(r["FactorPriceP"])})
            # نام و کد مشتریان بدهکار و چک‌های در شرف سررسید
            refs = sorted({d["dl_ref"] for x in debts.values() for d in x.get("debtors_detail", [])} | up_dl_refs)
            names: dict[int, tuple[str, str]] = {}
            for i in range(0, len(refs), 2000):
                chunk = ",".join(str(int(x)) for x in refs[i:i + 2000])
                for r in connection.execute(text(f"SELECT [ID], [Code], [Name] FROM dbo.[tblDL] WHERE [ID] IN ({chunk}) OPTION(MAXDOP 1)")).mappings():
                    names[int(r["ID"])] = (_text(r["Code"]), _text(r["Name"]))

            upcoming_by_visitor: dict[int, list[dict[str, Any]]] = defaultdict(list)
            for vid, cust_dl, ch in upcoming_raw:
                code, cname = names.get(cust_dl, ("", "")) if cust_dl is not None else ("", "")
                upcoming_by_visitor[vid].append({
                    "customer_code": code,
                    "customer_name": cname,
                    **ch,
                })

        rows = []
        for v in visitors:
            vid = int(v["ID"])
            debt = debts.get(vid, _EMPTY_DEBT)
            chq_list = cheques.get(vid, [])
            up_list = upcoming_by_visitor.get(vid, [])
            rows.append({
                "visitor_id": vid,
                # same key as the sales dashboard's seller_key («branch code-visitor code»)
                "seller_key": f"{_text(v['BranchCode'])}-{_text(v['Code'])}",
                "visitor_name": _text(v["Name"]),
                "branch_name": _text(v["BranchName"]),
                "open_account_receivable_rial": debt["open_account_receivable_rial"],
                "debtor_customer_count": debt["debtor_customer_count"],
                "returned_cheque_count": len(chq_list),
                "returned_cheque_rial": _num(sum(x["amount_rial"] for x in chq_list)),
                "upcoming_cheque_count": len(up_list),
                "upcoming_cheque_rial": _num(sum(float(x.get("amount_rial") or 0) for x in up_list)),
                # تاریخ: قدیمی‌ترین و جدیدترین فاکتور (یا سررسید چک برگشتی) که بدهی مشتری از آن‌هاست؛ مانده ابتدای دوره تاریخ ندارد
                "debtors": [{"customer_code": names.get(d["dl_ref"], ("", ""))[0], "customer_name": names.get(d["dl_ref"], ("", ""))[1],
                             "amount_rial": d["amount_rial"],
                             "oldest_date_jalali": format_jalali_date(d.get("oldest_date")) if d.get("oldest_date") else "",
                             "latest_date_jalali": format_jalali_date(d.get("latest_date")) if d.get("latest_date") else "",
                             "age_days": (date.today() - d["oldest_date"]).days if d.get("oldest_date") else None,
                             "by_month": d.get("by_month") or {}}
                            for d in debt.get("debtors_detail", [])],
                "returned_cheques": chq_list,
                "upcoming_cheques": up_list,
                "undistributed_rial": sum(x["amount_rial"] for x in undist.get(vid, [])),
                "undistributed_count": len(undist.get(vid, [])),
                "undistributed": undist.get(vid, []),
            })
        return {"status": "success", "visitors": rows,
                "upcoming_days": upcoming_days,
                "returned_from_jalali": format_jalali_date(returned_from_date())}

    # ------------------------------------------------------------ debt detail
    def debt_detail(self, kind: str, scope_id: int) -> dict[str, Any]:
        """Breakdown of box 1 (مانده بدهی مشتریان): age, origin, visitors and debtor customers."""
        return self._cached((f"debt_{kind}", int(scope_id)), lambda: self._debt_detail(kind, int(scope_id)))

    def _debt_detail(self, kind: str, scope_id: int) -> dict[str, Any]:
        # Same customers as box 1: a branch file shows its main-branch customers, a visitor
        # file shows the visitor's slices of every customer they sold to.
        scope = BRANCH_MAIN_CUSTOMERS if kind == "branch" else VISITOR_CUSTOMERS
        params = {"sid": scope_id}
        positions = ledger_positions()
        from app.services.karamad_customer_account_service import LEDGER_READ_ISOLATION
        with self.engine.connect().execution_options(isolation_level=LEDGER_READ_ISOLATION) as connection:
            customers = {int(r["DLRef"]): r for r in connection.execute(text(
                f"""
                SELECT cu.[DLRef], dl.[Name] AS [DLName], cu.[Name] AS [Name], cu.[Code]
                FROM dbo.[tblCustomer] cu
                LEFT JOIN dbo.[tblDL] dl ON dl.[ID] = cu.[DLRef]
                WHERE cu.[DLRef] IS NOT NULL AND cu.[ID] IN ({scope})
                """
            ), params).mappings()}
            by_invoice, by_returned = _group_by_customer(
                self._customer_invoices(connection, scope, params, include_voucher_date=True),
                self._customer_returned_cheques(connection, scope, params))

            today = date.today()
            aging = [["زیر ۳۰ روز", 30], ["۳۱ تا ۹۰ روز", 90], ["۹۱ تا ۱۸۰ روز", 180], ["۱۸۱ تا ۳۶۵ روز", 365], ["بیش از یک سال", None]]
            aging_rows = [{"label": label, "amount_rial": 0.0, "customers": set()} for label, _ in aging]
            origin = {"invoice": 0.0, "returned_cheque": 0.0, "unmatched": 0.0}
            returned_nominal_total = 0.0
            returned_nominal_settled = 0.0  # customers who owe nothing although a cheque is still «returned»
            settled_customers: set[int] = set()
            by_visitor: dict[int | None, dict[str, Any]] = {}
            debtors = []
            for dl, row in customers.items():
                balance = float(positions.get(dl, {}).get("balance_rial") or 0)
                # Face value of the customer's open returned cheques (a visitor file: only that visitor's
                # cheques). The debt share is capped at the ledger debt, so it can be smaller.
                latest_visitor = next((v for v, *_ in by_invoice.get(dl, []) if v is not None), None)
                returned_nominal = sum(
                    amount for visitor_id, amount, _ in by_returned.get(dl, [])
                    if kind != "visitor" or (visitor_id if visitor_id is not None else latest_visitor) == scope_id
                )
                if balance <= 0:
                    if returned_nominal > 0:
                        returned_nominal_settled += returned_nominal
                        settled_customers.add(dl)
                    continue
                slices = _allocate_debt(balance, by_invoice.get(dl, []), by_returned.get(dl, []))
                if kind == "visitor":
                    slices = [s for s in slices if s["visitor_id"] == scope_id]
                if not slices:
                    continue
                for s in slices:
                    origin[s["kind"]] += s["amount"]
                    v = by_visitor.setdefault(s["visitor_id"], {"amount_rial": 0.0, "customers": set()})
                    v["amount_rial"] += s["amount"]
                    v["customers"].add(dl)
                    if s["kind"] == "invoice":
                        age = (today - s["date"]).days if s["date"] else None
                        bucket = next(i for i, (_, limit) in enumerate(aging) if limit is None or (age is not None and age <= limit))
                        aging_rows[bucket]["amount_rial"] += s["amount"]
                        aging_rows[bucket]["customers"].add(dl)
                returned_nominal_total += returned_nominal
                invoice_dates = [
                    s["voucher_date"] or s["date"]
                    for s in slices
                    if s["kind"] == "invoice" and (s["voucher_date"] or s["date"])
                ]
                debt_by_date: dict[tuple[str, date | None], float] = defaultdict(float)
                for s in slices:
                    debt_date = (s["voucher_date"] or s["date"]) if s["kind"] == "invoice" else s["date"]
                    debt_by_date[(s["kind"], debt_date)] += s["amount"]
                visitor_totals: dict[int | None, float] = {}
                for s in slices:
                    visitor_totals[s["visitor_id"]] = visitor_totals.get(s["visitor_id"], 0.0) + s["amount"]
                debtors.append({
                    "dl_ref": dl,
                    "customer_name": _text(row.get("DLName")) or _text(row.get("Name")),
                    "customer_code": _text(row["Code"]),
                    "debt_rial": _num(sum(s["amount"] for s in slices)),
                    "returned_cheque_rial": _num(sum(s["amount"] for s in slices if s["kind"] == "returned_cheque")),
                    "returned_cheque_nominal_rial": _num(returned_nominal),
                    "oldest_unpaid_invoice_date_jalali": format_jalali_date(min(invoice_dates)) if invoice_dates else "",
                    "debt_by_date": [
                        {"kind": debt_kind, "date_jalali": format_jalali_date(debt_date), "amount_rial": _num(amount)}
                        for (debt_kind, debt_date), amount in sorted(
                            debt_by_date.items(), key=lambda item: (item[0][1] or date.max, item[0][0]))
                    ],
                    "last_invoice_date_jalali": format_jalali_date(max((d for _, _, d, _ in by_invoice.get(dl, []) if d), default=None)),
                    "_visitors": visitor_totals,
                })

            visitor_ids = sorted(v for v in by_visitor if v is not None)
            names = {int(r["ID"]): _text(r["Name"]) for r in connection.execute(text(
                "SELECT [ID], [Name] FROM dbo.[tblVisitor] WHERE [ID] IN :ids"
            ).bindparams(bindparam("ids", expanding=True)), {"ids": visitor_ids or [-1]}).mappings()}
            last_payment = self._last_payment_dates(connection, scope, params)
            monthly = self._monthly_debt(connection, scope, params, {d["dl_ref"]: d["debt_rial"] for d in debtors}) if kind == "branch" else {}

        visitor_name = lambda vid: names.get(vid, "") if vid is not None else "نامشخص"  # noqa: E731
        debtors.sort(key=lambda d: d["debt_rial"], reverse=True)
        month_totals: dict[int, float] = {}
        for d in debtors:
            d["visitors"] = [{"visitor_name": visitor_name(vid), "amount_rial": _num(amount)}
                             for vid, amount in sorted(d.pop("_visitors").items(), key=lambda x: -x[1])]
            d["last_payment_date_jalali"] = format_jalali_date(last_payment.get(d["dl_ref"]))
            if kind == "branch":
                months = monthly.get(d["dl_ref"], {})
                d["months"] = {str(m): _num(v) for m, v in months.items()}
                for m, v in months.items():
                    month_totals[m] = month_totals.get(m, 0.0) + v
        return {
            "status": "success",
            "scope": kind,
            "total_debt_rial": _num(sum(d["debt_rial"] for d in debtors)),
            "debtor_customer_count": len(debtors),
            "aging": [{"label": r["label"], "amount_rial": _num(r["amount_rial"]), "customer_count": len(r["customers"])} for r in aging_rows],
            "origin": {key: _num(value) for key, value in origin.items()},
            "returned_cheque_nominal_rial": _num(returned_nominal_total),
            "returned_cheque_settled_nominal_rial": _num(returned_nominal_settled),
            "returned_cheque_settled_customer_count": len(settled_customers),
            "visitors": sorted(
                ({"visitor_name": visitor_name(vid), "amount_rial": _num(v["amount_rial"]), "customer_count": len(v["customers"])}
                 for vid, v in by_visitor.items()),
                key=lambda x: -x["amount_rial"]),
            "customers": debtors,
            # Branch only: debt aged by Jalali month of the ledger debit, like the finance team's
            # «مانده حساب‌های هیبرید مشتریان» report (months present, 1 = فروردین).
            "months": [{"month": m, "label": JALALI_MONTHS[m - 1], "amount_rial": _num(v)} for m, v in sorted(month_totals.items())],
        }

    @staticmethod
    def _monthly_debt(connection, customer_scope: str, params: dict[str, Any], balances: dict[int, float], *, year_month: bool = False) -> dict[int, dict]:
        """Each customer's debt by Jalali month, the same way the finance report ages it: credits
        settle the oldest debit lines first, so what is still owed sits on the newest debit lines
        (posted + not yet posted ledger), each counted in the month of its date."""
        from app.services.karamad_customer_account_service import _LEDGER_LINES, _RECEIVABLE_SL_CODES
        from app.services.receivables_months import CARRYOVER_1404, START_1405, START_1406, allocate_months
        codes = ", ".join(f"N'{code}'" for code in _RECEIVABLE_SL_CODES)
        sharing_kinds = ", ".join(str(k) for k in SHARING_VOUCHER_KINDS)
        dls = f"SELECT cu.[DLRef] FROM dbo.[tblCustomer] cu WHERE cu.[ID] IN ({customer_scope})"
        debit_date = "l.[DateE]"
        if year_month:
            # Karamad vouchers 14 and 19 are opening entries and opening debt respectively.
            debit_date = """CASE WHEN l.[VoucherKind] IN (14, 19) AND l.[DateE] >= :start_1405 AND l.[DateE] < :start_1406
                            THEN :carryover ELSE l.[DateE] END"""
            params = {**params, "start_1405": START_1405, "start_1406": START_1406, "carryover": CARRYOVER_1404}
        query = text(
            f"""
            WITH active_fy AS (
                SELECT TOP (1) [ID] AS FiscalYearRef FROM dbo.[tblFiscalYear]
                WHERE CAST(GETDATE() AS date) BETWEEN [DateStart] AND [DateEnd] ORDER BY [DateStart] DESC
            ),
            ledger AS ({_LEDGER_LINES}),
            scoped AS (
                SELECT {debit_date} AS [DateE], l.[VoucherKind], l.[Debtor], l.[Creditor], l.[DLRef]
                FROM ledger l JOIN dbo.[tblSL] sl ON sl.[ID] = l.[SLRef]
                WHERE sl.[Code] IN ({codes}) AND l.[DLRef] IN ({dls})
            ),
            non_sharing AS (
                SELECT [DLRef], [DateE], SUM([Debtor]) AS amount
                FROM scoped
                WHERE [Debtor] > 0 AND ([VoucherKind] IS NULL OR [VoucherKind] NOT IN ({sharing_kinds}))
                GROUP BY [DLRef], [DateE]
            ),
            sharing_net AS (
                SELECT [DLRef], [DateE], SUM(COALESCE([Debtor], 0)) - SUM(COALESCE([Creditor], 0)) AS amount
                FROM scoped
                WHERE [VoucherKind] IN ({sharing_kinds})
                GROUP BY [DLRef], [DateE], [VoucherKind]
                HAVING SUM(COALESCE([Debtor], 0)) > SUM(COALESCE([Creditor], 0))
            ),
            combined AS (
                SELECT [DLRef], [DateE], amount FROM non_sharing
                UNION ALL
                SELECT [DLRef], [DateE], amount FROM sharing_net
            )
            SELECT [DLRef] AS dl, [DateE], SUM(amount) AS amount
            FROM combined
            GROUP BY [DLRef], [DateE]
            ORDER BY [DLRef], [DateE] DESC
            """
        )
        if "branches" in params:
            query = query.bindparams(bindparam("branches", expanding=True))
        rows = connection.execute(query, params).mappings().all()
        lines: dict[int, list[tuple[Any, float]]] = {}
        for r in rows:
            lines.setdefault(int(r["dl"]), []).append((r["DateE"], float(r["amount"] or 0)))
        result: dict[int, dict] = {}
        for dl, balance in balances.items():
            remaining, months = float(balance), {}
            if year_month:
                result[dl] = allocate_months(remaining, lines.get(dl, []))
                continue
            for when, amount in lines.get(dl, []):  # newest first
                if remaining <= 0:
                    break
                share = min(remaining, amount)
                remaining -= share
                jalali = format_jalali_date(when)
                month = int(jalali[5:7]) if jalali and len(jalali) >= 7 else 1
                months[month] = months.get(month, 0.0) + share
            if remaining > 0:
                months[1] = months.get(1, 0.0) + remaining
            result[dl] = months
        return result

    @staticmethod
    def _last_payment_dates(connection, customer_scope: str, params: dict[str, Any]) -> dict[int, Any]:
        """Latest date each customer's receivable account was credited this fiscal year (a payment,
        cheque or return), from the same ledger lines box 1 reads (posted + not yet posted)."""
        from app.services.karamad_customer_account_service import _LEDGER_LINES, _RECEIVABLE_SL_CODES
        codes = ", ".join(f"N'{code}'" for code in _RECEIVABLE_SL_CODES)
        sharing_kinds = ", ".join(str(k) for k in SHARING_VOUCHER_KINDS)
        dls = f"SELECT cu.[DLRef] FROM dbo.[tblCustomer] cu WHERE cu.[ID] IN ({customer_scope})"
        rows = connection.execute(text(
            f"""
            WITH active_fy AS (
                SELECT TOP (1) [ID] AS FiscalYearRef FROM dbo.[tblFiscalYear]
                WHERE CAST(GETDATE() AS date) BETWEEN [DateStart] AND [DateEnd] ORDER BY [DateStart] DESC
            ),
            ledger AS ({_LEDGER_LINES}),
            scoped AS (
                SELECT l.[DateE], l.[VoucherKind], l.[Debtor], l.[Creditor], l.[DLRef]
                FROM ledger l JOIN dbo.[tblSL] sl ON sl.[ID] = l.[SLRef]
                WHERE sl.[Code] IN ({codes}) AND l.[DLRef] IN ({dls})
            ),
            credit AS (
                SELECT [DLRef], [DateE]
                FROM scoped
                WHERE [Creditor] > 0 AND ([VoucherKind] IS NULL OR [VoucherKind] NOT IN ({sharing_kinds}))
                UNION ALL
                SELECT [DLRef], [DateE]
                FROM scoped
                WHERE [VoucherKind] IN ({sharing_kinds})
                GROUP BY [DLRef], [DateE], [VoucherKind]
                HAVING SUM(COALESCE([Creditor], 0)) > SUM(COALESCE([Debtor], 0))
            )
            SELECT [DLRef] AS dl, MAX([DateE]) AS last_date FROM credit GROUP BY [DLRef]
            """
        ), params).mappings().all()
        return {int(r["dl"]): r["last_date"] for r in rows}

    def _cheques(self, connection, cheque_scope: str, scope_id: int) -> dict[str, Any]:
        statuses = ",".join(str(s) for s in OPEN_CHEQUE_STATUSES)
        rows = connection.execute(text(
            f"""
            SELECT d.[inx], d.[Code], d.[Serial], d.[InquiryCode], d.[Price], d.[BookDate], d.[DueDate], d.[DLRef],
                   st.[Name] AS StatusName, COALESCE(bk.[Name], d.[Bank]) AS BankName, v.[Name] AS VisitorName,
                   cu.[Name] AS CustomerName, cu.[Code] AS CustomerCode
            FROM dbo.[tblChequeD] d
            LEFT JOIN dbo.[tblFactorF] fx ON fx.[ID] = d.[FactorRef]
            LEFT JOIN dbo.[tblVisitor] v ON v.[ID] = fx.[VisitorRef] AND NOT {VISITOR_LEFT}
            OUTER APPLY (SELECT TOP (1) c.[Name], c.[Code] FROM dbo.[tblCustomer] c WHERE c.[DLRef] = d.[DLRef] ORDER BY c.[ID]) cu
            OUTER APPLY (SELECT TOP (1) s.[Name] FROM dbo.[tblChequeDStatus] s WHERE s.[Code] = d.[StatusRef]) st
            OUTER APPLY (SELECT TOP (1) b.[Name] FROM dbo.[tblBankList] b WHERE b.[Code] = d.[BankIDRef]) bk
            WHERE d.[StatusRef] IN ({statuses}) AND {cheque_scope} AND {_returned_window("d")} AND {not_guarantee_cheque("d")}
            ORDER BY d.[DueDate]
            """
        ), {"scope_id": scope_id, "returned_from": returned_from_date()}).mappings().all()

        today = date.today()
        cheques = []
        for r in rows:
            due = _as_date(r["DueDate"])
            booked = _as_date(r["BookDate"])
            cheques.append({
                "cheque_id": int(r["inx"]),
                "cheque_number": _text(r["Code"]) or _text(r["Serial"]),  # Code = شماره چک، Serial = سری
                "series": _text(r["Serial"]),
                "sayad_number": _text(r["InquiryCode"]),
                "amount_rial": _num(r["Price"]),
                "registration_date_jalali": format_jalali_date(r["BookDate"]),
                "due_date_jalali": format_jalali_date(due),
                "days_until_due": (due - today).days if due else None,
                "receipt_to_due_days": (due - booked).days if due and booked else None,
                "source_system": "karamad",
                "cheque_status": _text(r["StatusName"]),
                "bank": _text(r["BankName"]),
                "visitor_name": _text(r["VisitorName"]),
                "customer_name": _text(r["CustomerName"]),
                "customer_code": _text(r["CustomerCode"]),
                "_dl_ref": r["DLRef"],
            })

        # Bounce base rate per customer from their full history (the open list has no collected cheques).
        dl_refs = sorted({int(c["_dl_ref"]) for c in cheques if c["_dl_ref"] is not None})
        history: dict[int, dict[str, Any]] = {}
        if dl_refs:
            returned = ",".join(str(s) for s in RETURNED_CHEQUE_STATUSES)
            for h in connection.execute(text(
                f"""
                SELECT d.[DLRef],
                       SUM(CASE WHEN d.[StatusRef] = {COLLECTED_CHEQUE_STATUS} THEN 1 ELSE 0 END) AS collected_count,
                       SUM(CASE WHEN d.[StatusRef] IN ({returned}) THEN 1 ELSE 0 END) AS returned_count,
                       AVG(CASE WHEN d.[StatusRef] IN ({COLLECTED_CHEQUE_STATUS},{returned}) THEN d.[Price] END) AS average_amount_rial
                FROM dbo.[tblChequeD] d WHERE d.[DLRef] IN :dls GROUP BY d.[DLRef]
                """
            ).bindparams(bindparam("dls", expanding=True)), {"dls": dl_refs}).mappings():
                history[int(h["DLRef"])] = {
                    "collected_count": int(h["collected_count"] or 0),
                    "returned_count": int(h["returned_count"] or 0),
                    "average_amount_rial": float(h["average_amount_rial"] or 0),
                }
        groups: dict[Any, list[dict[str, Any]]] = {}
        for c in cheques:
            groups.setdefault(c["_dl_ref"], []).append(c)
        for dl, group in groups.items():
            attach_return_risk(group, history.get(int(dl)) if dl is not None else None)
        for c in cheques:
            c.pop("_dl_ref", None)  # never expose which customer a cheque belongs to

        def bucket(pred) -> dict[str, Any]:
            items = [c for c in cheques if pred(c.get("return_risk") or {})]
            return {"count": len(items), "amount_rial": _num(sum(c["amount_rial"] for c in items))}

        return {
            "rows": cheques,
            "summary": {
                "open": bucket(lambda r: r.get("state") == "open"),
                "high": bucket(lambda r: r.get("level") == "high"),
                "medium": bucket(lambda r: r.get("level") == "medium"),
                "low": bucket(lambda r: r.get("level") == "low"),
                "returned": bucket(lambda r: r.get("state") == "returned"),
            },
        }


def warm_up() -> None:
    """Fill the ledger and overview caches in the background at startup, so the first
    person opening «هیبرید من‌ها» does not wait ~20s for the cold ledger query."""
    def run():
        try:
            KaramadSalesNetworkService().overview()
        except Exception:
            pass  # Karamad server unreachable at startup: the page loads it on demand.
    threading.Thread(target=run, name="karamad-sales-network-warmup", daemon=True).start()
