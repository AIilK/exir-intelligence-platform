"""Section 1 of the liquidity dashboard: open received cheques, «قطعی» and «اتکا».

Definitions agreed with management:
- قطعی  = 100% of the nominal amount of open cheques due inside the horizon (all clear);
- اتکا  = each cheque × its ``recommended_reliance_percent``: the customer's history
          (``CustomerChequeBehaviorEngine``) plus the cheque rules (``cheque_reliance_rules``).
- overdue open cheques get their own card and are NOT in the horizon totals;
- open returned cheques are an information card only;
- customer history counts every collected (3,30,32,33) / returned (4,10,17,26) state.

Rahkaran uses the existing open portfolio and reliance (``cheque_return_predictions``).
Karamad applies the same engine and cheque rules to its own history (``tblChequeD``):
open = StatusRef 1 غیرقطعی / 2 نزد صندوق / 3 واگذار شده (in bank).  Karamad never marks a
banked cheque collected, so a «واگذار شده» cheque more than 30 days past due without being
returned counts as collected (same rule as ``customer_cheque_return_risk``).

A Rahkaran cheque from a hybrid branch («هیبرید …») pays the company for stock: it is the
hybrid settlement, shown on its own and eliminated from the group total, like the cash
section.  Channels: B2B = Rahkaran, هیبرید = Karamad.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Callable

from sqlalchemy import bindparam, text

from app.services.customer_cheque_behavior_engine import CustomerChequeBehaviorEngine
from app.services.liquidity.account_map import is_hybrid_counterpart
from app.services.liquidity.cash_movements import CHANNEL_LABELS, CHANNEL_SYSTEMS, SYSTEM_CHANNEL, SalesChannel
from app.utils.jalali import format_jalali_date
from app.utils.swr_cache import swr_get

CACHE_TTL_SECONDS = 300
ALLOWED_TERM_DAYS = 90
KARAMAD_BANKED_COLLECTED_AFTER_DAYS = 30
MAX_CUSTOMERS = 300

HOLDING_LABELS = {"cashbox": "نزد صندوق", "bank": "نزد بانک", "collector": "نزد مأمور وصول", "pending": "غیرقطعی (کارآمد)"}
RAHKARAN_HOLDING = {"نزد صندوق": "cashbox", "نزد بانک": "bank", "نزد مأمور وصول": "collector"}

KARAMAD_OPEN = {1: "pending", 2: "cashbox", 3: "bank"}
KARAMAD_COLLECTED = {4}
KARAMAD_RETURNED = {6, 7, 8, 9, 10}      # history: returned at some point (8 = returned then collected)
KARAMAD_RETURNED_OPEN = {6}              # 6 «برگشت نزذ صندوق» flows into undetermined; 7,10 come from vwReturnChequeRemain
# Current returned-cheque report: only «برگشتی نزد مشتری» (7)
# count toward the returned cheque card (using vwReturnChequeRemain.UnPaid for the active fiscal year).
KARAMAD_RETURNED_STATES = {7}
KARAMAD_UNDETERMINED_STATUSES = ("نزد صندوق", "برگشت نزد صندوق", "واگذار شده")


def returned_from_date() -> date:
    """برگشتی‌ها فقط از اول سال شمسی جاری (مثلاً ۱۴۰۵/۰۱/۰۱) به بعد نمایش و جمع زده می‌شوند (تصمیم مدیریت ۱۴۰۵/۰۷)."""
    import jdatetime
    return jdatetime.date(jdatetime.date.today().year, 1, 1).togregorian()
def rahkaran_from_date() -> date:
    """چک‌های دریافتنی راهکاران با سررسید پیش از ۱۴۰۵/۰۱/۰۱ کنار گذاشته می‌شوند (تصمیم مدیریت ۱۴۰۵/۰۸)."""
    import jdatetime
    return jdatetime.date(1405, 1, 1).togregorian()


RAHKARAN_RETURNED_OPEN_STATES = (4, 17)  # fetched together: واخواست شده، حقوقی شده (not yet settled)
# Finance rule (1405/07): in Rahkaran only «واخواست» is a returned cheque; any other open overdue state
# — including «حقوقی شده» — is «وضعیت مشخص نشده» (status not determined).
RAHKARAN_PROTESTED_STATE = 4
RAHKARAN_STATE_LABELS = {4: "واخواست شده", 17: "حقوقی شده"}
RAHKARAN_UNDETERMINED_LABELS = {
    1: "نزد صندوق",
    2: "نزد بانک",
    29: "نزد مأمور وصول",
    -29: "در انتظار واگذاری به مأمور وصول",
}
KARAMAD_STATE_LABELS = {1: "غیرقطعی", 2: "نزد صندوق", 3: "واگذار شده", 6: "برگشت نزد صندوق (کد ۶)",
                        7: "برگشتی نزد مشتری", 8: "برگشتی وصول شده", 9: "عودت نزد مشتری", 10: "برگشتی نزد صندوق"}
RAHKARAN_HOLDING_LABELS = {"cashbox": "نزد صندوق", "bank": "نزد بانک", "collector": "نزد مأمور وصول"}

RELIANCE_BANDS = {"high": (80.0, None), "medium": (50.0, 80.0), "low": (None, 50.0)}
OVERDUE_AGE_BUCKETS = ((1, 30, "تا ۳۰ روز"), (31, 90, "۳۱ تا ۹۰ روز"), (91, None, "بیش از ۹۰ روز"))

KARAMAD_CHEQUES_SQL = text("""
    SELECT c.[inx] AS [ChequeID], c.[Price] AS [Amount], c.[DueDate],
           COALESCE(c.[ReceiptDate], c.[BookDate]) AS [ReceiptDate], c.[StatusRef], c.[Serial], CAST(c.[Code] AS nvarchar(50)) AS [ChequeCode],
           c.[DLRef] AS [CustomerRef], CAST(dl.[Code] AS nvarchar(50)) AS [CustomerCode], dl.[Name] AS [CustomerName],
           c.[BranchRef], br.[Name] AS [BranchName], v.[Name] AS [VisitorName], sl.[Name] AS [SLName]
    FROM dbo.[tblChequeD] AS c
    LEFT JOIN dbo.[tblDL] AS dl ON dl.[ID] = c.[DLRef]
    LEFT JOIN dbo.[tblSL] AS sl ON sl.[ID] = c.[SLRef]
    LEFT JOIN dbo.[tblBranch] AS br ON br.[ID] = c.[BranchRef]
    LEFT JOIN dbo.[tblFactorF] AS f ON f.[ID] = c.[FactorRef]
    LEFT JOIN dbo.[tblVisitor] AS v ON v.[ID] = f.[VisitorRef]
    WHERE c.[DueDate] IS NOT NULL AND c.[DLRef] IS NOT NULL
""")

KARAMAD_UNDETERMINED_SQL = text("""
    SELECT d.[Price] AS [Amount], d.[DueDate], d.[DLName] AS [CustomerName],
           d.[DLCode] AS [CustomerCode], d.[Code] AS [ChequeCode], d.[Serial],
           c.[InquiryCode] AS [SayadNumber], d.[BranchName], v.[Name] AS [VisitorName], s.[StatusName]
    FROM dbo.[vwChequeDList] AS d
    -- Karamad spells the cashbox return status with «نزذ» in the live view.
    CROSS APPLY (VALUES (LTRIM(RTRIM(REPLACE(REPLACE(REPLACE(
        d.[StatusName], NCHAR(8204), N' '), NCHAR(160), N' '), N'نزذ', N'نزد'))))) AS s([StatusName])
    LEFT JOIN dbo.[tblChequeD] AS c ON c.[inx] = d.[inx]
    LEFT JOIN dbo.[tblFactorF] AS f ON f.[ID] = c.[FactorRef]
    LEFT JOIN dbo.[tblVisitor] AS v ON v.[ID] = f.[VisitorRef]
    WHERE d.[DLRef] IS NOT NULL AND d.[DueDate] < :report_date
      AND ISNULL(d.[SLName], N'') NOT LIKE N'%تضمین%'
      AND s.[StatusName] IN :statuses
""").bindparams(bindparam("statuses", expanding=True))

KARAMAD_RETURNED_SETTLEMENT_SQL = text("""
    WITH active_fy AS (
        SELECT TOP (1) [ID], [Name], [DateStart]
        FROM dbo.[tblFiscalYear]
        WHERE CAST(GETDATE() AS date) BETWEEN [DateStart] AND [DateEnd]
        ORDER BY [DateStart] DESC
    )
    SELECT c.[inx] AS [ChequeID],
           v.[Price] AS [NominalAmount],
           v.[Paid] AS [PaidAmount],
           v.[Spend] AS [SpendAmount],
           v.[UnPaid] AS [Amount],
           c.[DueDate],
           c.[StatusRef],
           st.[Name] AS [StatusName],
           c.[Serial],
           CAST(c.[Code] AS nvarchar(50)) AS [ChequeCode],
           c.[InquiryCode] AS [SayadNumber],
           c.[DLRef] AS [CustomerRef],
           CAST(dl.[Code] AS nvarchar(50)) AS [CustomerCode],
           dl.[Name] AS [CustomerName],
           c.[BranchRef],
           br.[Name] AS [BranchName],
           vis.[Name] AS [VisitorName],
           sl.[Name] AS [SLName],
           fy.[Name] AS [FiscalYearName]
    FROM dbo.[tblChequeD] AS c
    CROSS JOIN active_fy AS fy
    INNER JOIN dbo.[vwReturnChequeRemain] AS v ON v.[inx] = c.[inx]
    LEFT JOIN dbo.[tblDL] AS dl ON dl.[ID] = c.[DLRef]
    LEFT JOIN dbo.[tblSL] AS sl ON sl.[ID] = c.[SLRef]
    LEFT JOIN dbo.[tblBranch] AS br ON br.[ID] = c.[BranchRef]
    LEFT JOIN dbo.[tblFactorF] AS f ON f.[ID] = c.[FactorRef]
    LEFT JOIN dbo.[tblVisitor] AS vis ON vis.[ID] = f.[VisitorRef]
    OUTER APPLY (SELECT TOP (1) s.[Name] FROM dbo.[tblChequeDStatus] s WHERE s.[Code] = c.[StatusRef]) st
    WHERE c.[StatusRef] IN (7, 10)
      AND EXISTS (
          SELECT 1 FROM dbo.[tblChequeDLines] l
          WHERE l.[ChequeRef] = c.[inx] AND l.[FiscalYearLines] = fy.[ID]
      )
""")

RAHKARAN_RETURNED_OPEN_SQL = text(f"""
    SELECT note.[ReceivableNoteID] AS [ChequeID], note.[Amount], note.[DueDate], note.[State],
           counterpart.[Title] AS [CustomerName], CAST(counterpart.[Code] AS nvarchar(50)) AS [CustomerCode],
           note.[SerialNumber], note.[SayadNumber], note.[BankBranchName]
    FROM RPA3.[ReceivableNote] AS note
    LEFT JOIN FIN3.[DL] AS counterpart ON counterpart.[DLID] = note.[CounterPartRef]
    WHERE note.[NoteType] = 1 AND note.[NormalORGuarantee] = 1
      AND note.[State] IN ({", ".join(str(s) for s in RAHKARAN_RETURNED_OPEN_STATES)})
""")

RAHKARAN_UNDETERMINED_SQL = text(f"""
    SELECT note.[Amount], note.[DueDate], note.[State],
           counterpart.[Title] AS [CustomerName], CAST(counterpart.[Code] AS nvarchar(50)) AS [CustomerCode],
           note.[SerialNumber], note.[SayadNumber], note.[BankBranchName]
    FROM RPA3.[ReceivableNote] AS note
    LEFT JOIN FIN3.[DL] AS counterpart ON counterpart.[DLID] = note.[CounterPartRef]
    WHERE note.[NoteType] = 1 AND note.[NormalORGuarantee] = 1
      AND note.[State] IN ({", ".join(map(str, RAHKARAN_UNDETERMINED_LABELS))})
      AND note.[DueDate] < :report_date
""")

RAHKARAN_RAW_MATERIAL_CODES_SQL = text("""
    SELECT DISTINCT CAST(dl.[Code] AS nvarchar(50)) AS [Code]
    FROM SLS3.[Invoice] inv
    INNER JOIN SLS3.[Customer] cust ON cust.[CustomerID] = inv.[CustomerRef]
    INNER JOIN FIN3.[DL] dl ON dl.[ReferenceID] = cust.[PartyRef]
    INNER JOIN SLS3.[InvoiceItem] it ON it.[InvoiceRef] = inv.[InvoiceID]
    INNER JOIN SLS3.[Product] p ON p.[ProductID] = it.[ProductRef]
    INNER JOIN LGS3.[Part] pt ON pt.[PartID] = p.[PartRef]
    WHERE LEFT(pt.[Code], 1) = N'2'
      AND NOT (LEN(LTRIM(RTRIM(dl.[Code]))) = 6 AND LEFT(LTRIM(RTRIM(dl.[Code])), 1) IN (N'7', N'8', N'9'))
    UNION
    SELECT DISTINCT CAST(vi.[DLLevel4] AS nvarchar(50)) AS [Code]
    FROM FIN3.[VoucherItem] vi
    INNER JOIN FIN3.[SL] sl ON sl.[SLID] = vi.[SLRef]
    WHERE sl.[Code] = N'124046' AND vi.[DLLevel4] IS NOT NULL
""")


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value:
        return date.fromisoformat(str(value)[:10])
    return None


def _code(value: Any) -> str | None:
    if value is None:
        return None
    text_value = str(value).strip()
    return text_value[:-2] if text_value.endswith(".0") else text_value or None


def _round(value: float) -> float:
    return round(float(value), 2)


def fetch_rahkaran_predictions() -> list[dict[str, Any]]:
    from app.services.finance_prediction_service import FinancePredictionService
    report = FinancePredictionService().cheque_return_predictions(limit=None, include_all_open=True)
    return report.get("cheques") or []


def fetch_rahkaran_returned_open() -> list[dict[str, Any]]:
    from app.database.sqlserver import get_sqlserver_engine
    with get_sqlserver_engine().connect() as connection:
        return [dict(r) for r in connection.execute(RAHKARAN_RETURNED_OPEN_SQL).mappings()]


def fetch_rahkaran_undetermined(report_date: date) -> list[dict[str, Any]]:
    from app.database.sqlserver import get_sqlserver_engine
    with get_sqlserver_engine().connect() as connection:
        return [dict(r) for r in connection.execute(
            RAHKARAN_UNDETERMINED_SQL, {"report_date": report_date}).mappings()]


def fetch_karamad_undetermined(report_date: date) -> list[dict[str, Any]]:
    from app.database.karamad_sqlserver import get_karamad_sqlserver_engine
    with get_karamad_sqlserver_engine().connect() as connection:
        return [dict(r) for r in connection.execute(KARAMAD_UNDETERMINED_SQL, {
            "report_date": report_date, "statuses": KARAMAD_UNDETERMINED_STATUSES,
        }).mappings()]


def fetch_karamad_cheques() -> list[dict[str, Any]]:
    from app.database.karamad_sqlserver import get_karamad_sqlserver_engine
    with get_karamad_sqlserver_engine().connect() as connection:
        return [dict(r) for r in connection.execute(KARAMAD_CHEQUES_SQL).mappings()]


def fetch_karamad_returned_settlement() -> list[dict[str, Any]]:
    from app.database.karamad_sqlserver import get_karamad_sqlserver_engine
    with get_karamad_sqlserver_engine().connect() as connection:
        return [dict(r) for r in connection.execute(KARAMAD_RETURNED_SETTLEMENT_SQL).mappings()]


def fetch_rahkaran_raw_material_codes() -> list[str]:
    from app.database.sqlserver import get_sqlserver_engine
    with get_sqlserver_engine().connect() as connection:
        return [str(x).strip() for x in connection.execute(RAHKARAN_RAW_MATERIAL_CODES_SQL).scalars() if x]


Fetcher = Callable[[], list[dict[str, Any]]]
DEFAULT_FETCHERS: dict[str, Fetcher] = {
    "rahkaran": fetch_rahkaran_predictions,
    "rahkaran_returned": fetch_rahkaran_returned_open,
    "rahkaran_raw_material_codes": fetch_rahkaran_raw_material_codes,
    "karamad": fetch_karamad_cheques,
    "karamad_returned": fetch_karamad_returned_settlement,
}

_cache: dict[tuple[str, date], tuple[float, Any]] = {}
_cache_lock = threading.Lock()
_refreshing: set[tuple[str, date]] = set()


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def _public(cheque: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in cheque.items() if not k.startswith("_")}


class ReceivedChequeService:
    def __init__(self, today: date | None = None, fetchers: dict[str, Fetcher] | None = None,
                 cache_ttl_seconds: int = CACHE_TTL_SECONDS):
        self.today = today or date.today()
        if fetchers is None:
            self.fetchers = dict(DEFAULT_FETCHERS)
        else:
            self.fetchers = {**DEFAULT_FETCHERS, **fetchers}
            if "rahkaran_raw_material_codes" not in fetchers:
                self.fetchers["rahkaran_raw_material_codes"] = lambda: []
        self.cache_ttl_seconds = cache_ttl_seconds

    def _cached(self, name: str, loader: Callable[[], Any], refresh: bool) -> Any:
        """کش ۵ دقیقه‌ای؛ بعد از انقضا همان داده قبلی فوراً برمی‌گردد و نسخه تازه در پس‌زمینه ساخته می‌شود
        (پیش‌بینی چک‌های راهکاران حدود ۲۰ ثانیه طول می‌کشد و کاربر نباید منتظرش بماند)."""
        return swr_get(_cache, _cache_lock, (name, self.today), self.cache_ttl_seconds, loader,
                       refresh=refresh, clock=time.monotonic)

    def _rahkaran(self, refresh: bool) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        from app.services.manager_combined_service import is_raw_material_collection

        predictions = self._cached("rahkaran", self.fetchers["rahkaran"], refresh)
        try:
            raw_codes = {
                str(c).strip()
                for c in self._cached("rahkaran_raw_material_codes", self.fetchers["rahkaran_raw_material_codes"], refresh)
                if c
            }
        except Exception:
            raw_codes = set()
        from_date = rahkaran_from_date()
        cheques = []
        for p in predictions:
            due = _as_date(p.get("due_date"))
            if due is None or due < from_date:
                continue
            name = p.get("counterpart_name") or "مشتری نامشخص"
            code = _code(p.get("counterpart_code"))
            hybrid = is_hybrid_counterpart(name)
            amount = float(p.get("amount") or 0)
            reliance = float(p.get("recommended_reliance_percent") or 0)
            breakdown = p.get("reliance_breakdown") or {}
            cheques.append({
                "cheque_id": f"rahkaran:{p.get('cheque_id')}",
                "system": "rahkaran",
                "channel": "b2b",
                "customer_key": f"rahkaran:{p.get('counterpart_ref')}",
                "customer_ref": p.get("counterpart_ref"),
                "customer_code": code,
                "customer_name": name,
                "serial_number": _code(p.get("serial_number")),
                "amount_rial": amount,
                "reliance_percent": round(reliance, 2),
                "reliance_amount_rial": _round(amount * reliance / 100),
                "customer_base_reliance_percent": p.get("customer_base_reliance_percent"),
                "deductions": breakdown.get("deductions") or [],
                "reliance_reasons": p.get("reliance_reasons") or [],
                "resolved_history_count": p.get("resolved_history_count"),
                "due_date": due.isoformat(),
                "due_date_jalali": format_jalali_date(due),
                "days_to_due": (due - self.today).days,
                "holding": RAHKARAN_HOLDING.get(p.get("holding_label") or "", "cashbox"),
                "branch_name": None,
                "visitor_name": None,
                "hybrid_settlement": hybrid,
                "is_raw_material": (not hybrid) and (is_raw_material_collection(None, code, name) or (bool(code) and code in raw_codes)),
            })
        returned = [{
            "system": "rahkaran", "customer_name": r.get("CustomerName"), "amount_rial": float(r["Amount"] or 0),
            "due_date": _as_date(r["DueDate"]), "state": r.get("State"),
            "status_label": RAHKARAN_STATE_LABELS.get(r.get("State"), "وضعیت " + str(r.get("State"))),
            "customer_code": _code(r.get("CustomerCode")), "serial_number": _code(r.get("SerialNumber")),
            "sayad_number": _code(r.get("SayadNumber")), "branch_name": (r.get("BankBranchName") or "").strip() or None,
            "visitor_name": None,
        } for r in self._cached("rahkaran_returned", self.fetchers["rahkaran_returned"], refresh)
            if (_as_date(r["DueDate"]) or from_date) >= from_date]
        return cheques, returned

    # -- Karamad --------------------------------------------------------------

    def _karamad_status(self, status: int, due: date) -> str:
        """open / collected / returned_history / other, with the banked-then-cleared rule."""
        if status in KARAMAD_OPEN:
            if status == 3 and (due - self.today).days < -KARAMAD_BANKED_COLLECTED_AFTER_DAYS:
                return "collected"
            return "open"
        if status in KARAMAD_COLLECTED:
            return "collected"
        if status in KARAMAD_RETURNED:
            return "returned"
        return "other"  # 5 خرج شده, 11 انتقال بین شعب: outcome unknown, not history

    def _karamad(self, refresh: bool) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        from app.services.finance_prediction_service import cheque_reliance_rules

        rows = [r for r in self._cached("karamad", self.fetchers["karamad"], refresh)
                if "تضمین" not in str(r.get("SLName") or "")]
        engine = CustomerChequeBehaviorEngine(allowed_term_days=ALLOWED_TERM_DAYS)
        stats: dict[Any, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        prepared = []
        for r in rows:
            due = _as_date(r["DueDate"])
            status = int(r["StatusRef"] or 0)
            kind = self._karamad_status(status, due)
            amount = float(r["Amount"] or 0)
            received = _as_date(r.get("ReceiptDate"))
            term = (due - received).days if received else None
            days = (due - self.today).days
            s = stats[r["CustomerRef"]]
            s["ChequeCount"] += 1
            s["TotalAmount"] += amount
            s["OverPolicyCount"] += 1 if term is not None and term > ALLOWED_TERM_DAYS else 0
            if kind == "collected":
                s["CollectedCount"] += 1
            elif kind == "returned":
                s["ReturnedCount"] += 1
            elif kind == "open":
                s["OpenCount"] += 1
                s["OpenAmount"] += amount
                if days < 0:
                    s["OverdueOpenCount"] += 1
                    s["OverdueOpenAmount"] += amount
                elif days <= 30:
                    s["UpcomingOpenAmount"] += amount
            prepared.append((r, due, status, kind, amount, term, days))

        customers: dict[Any, dict[str, Any]] = {}
        for ref, s in stats.items():
            row = dict(s)
            row["AverageChequeAmount"] = s["TotalAmount"] / s["ChequeCount"] if s["ChequeCount"] else 0.0
            prediction = engine.evaluate(row)
            prediction["historical_average_cheque_amount"] = row["AverageChequeAmount"]
            prediction["current_overdue_open_ratio_percent"] = prediction["customer_behavior"]["open_overdue_ratio_percent"]
            customers[ref] = prediction

        cheques, returned = [], []
        for r, due, status, kind, amount, term, days in prepared:
            if status in KARAMAD_RETURNED_OPEN:
                returned.append({"system": "karamad", "customer_name": (r.get("CustomerName") or "").strip() or "مشتری نامشخص",
                                 "amount_rial": amount, "due_date": due, "state": status,
                                 "status_label": KARAMAD_STATE_LABELS.get(status, "وضعیت " + str(status)),
                                 "customer_code": _code(r.get("CustomerCode")), "serial_number": _code(r.get("ChequeCode") or r.get("Serial")),
                                 "sayad_number": None, "branch_name": (r.get("BranchName") or "").strip() or None,
                                 "visitor_name": (r.get("VisitorName") or "").strip() or None})
            if kind != "open":
                continue
            customer = customers.get(r["CustomerRef"])
            rules = cheque_reliance_rules(customer, amount, term, ALLOWED_TERM_DAYS)
            reliance = rules["cheque_reliance"]
            cheques.append({
                "cheque_id": f"karamad:{r['ChequeID']}",
                "system": "karamad",
                "channel": "hybrid",
                "customer_key": f"karamad:{r['CustomerRef']}",
                "customer_ref": r["CustomerRef"],
                "customer_code": _code(r.get("CustomerCode")),
                "customer_name": (r.get("CustomerName") or "").strip() or "مشتری نامشخص",
                "serial_number": _code(r.get("ChequeCode") or r.get("Serial")),  # Code = شماره چک
                "amount_rial": amount,
                "reliance_percent": round(reliance, 2),
                "reliance_amount_rial": _round(amount * reliance / 100),
                "customer_base_reliance_percent": round(rules["customer_reliance"], 2),
                "deductions": rules["deductions"],
                "reliance_reasons": rules["reliance_reasons"],
                "resolved_history_count": (customer or {}).get("customer_behavior", {}).get("resolved_cheque_count"),
                "due_date": due.isoformat(),
                "due_date_jalali": format_jalali_date(due),
                "days_to_due": days,
                "holding": KARAMAD_OPEN[status],
                "status_label": KARAMAD_STATE_LABELS.get(status),
                "branch_name": (r.get("BranchName") or "").strip() or None,
                "visitor_name": (r.get("VisitorName") or "").strip() or None,
                "hybrid_settlement": False,
                "is_raw_material": False,
            })

        settlement_rows = self._cached("karamad_returned", self.fetchers["karamad_returned"], refresh)
        for r in settlement_rows:
            if "تضمین" in str(r.get("SLName") or ""):
                continue
            unpaid = float(r.get("Amount") or 0)
            if unpaid == 0:
                continue
            status = int(r.get("StatusRef") or 0)
            returned.append({
                "system": "karamad",
                "customer_name": (r.get("CustomerName") or "").strip() or "مشتری نامشخص",
                "amount_rial": unpaid,
                "nominal_amount_rial": float(r.get("NominalAmount") or 0),
                "paid_amount_rial": float(r.get("PaidAmount") or 0),
                "due_date": _as_date(r.get("DueDate")),
                "state": status,
                "status_label": (r.get("StatusName") or "").strip() or KARAMAD_STATE_LABELS.get(status, "وضعیت " + str(status)),
                "customer_code": _code(r.get("CustomerCode")),
                "serial_number": _code(r.get("ChequeCode") or r.get("Serial")),
                "sayad_number": _code(r.get("SayadNumber")),
                "branch_name": (r.get("BranchName") or "").strip() or None,
                "visitor_name": (r.get("VisitorName") or "").strip() or None,
            })
        return cheques, returned

    # -- assembly -------------------------------------------------------------

    def _load(self, channel: SalesChannel, refresh: bool):
        cheques: list[dict[str, Any]] = []
        returned: list[dict[str, Any]] = []
        sources: list[str] = []
        warnings: list[dict[str, str]] = []
        loaders = {"rahkaran": self._rahkaran, "karamad": self._karamad}
        for system in CHANNEL_SYSTEMS[channel]:
            try:
                open_rows, returned_rows = loaders[system](refresh)
            except Exception as exc:
                warnings.append({
                    "code": f"{system}_unavailable",
                    "message": f"چک‌های دریافتی {'راهکاران' if system == 'rahkaran' else 'کارآمد'} دریافت نشد؛ اعداد ناقص است. ({exc.__class__.__name__})",
                })
                continue
            sources.append(system)
            cheques.extend(open_rows)
            returned.extend(returned_rows)
        return cheques, returned, sources, warnings

    @staticmethod
    def _sum(items: list[dict[str, Any]]) -> dict[str, Any]:
        definite = sum(c["amount_rial"] for c in items)
        reliance = sum(c["reliance_amount_rial"] for c in items)
        return {
            "definite_rial": _round(definite),
            "reliance_rial": _round(reliance),
            "collection_risk_rial": _round(definite - reliance),
            "reliance_percent": round(reliance / definite * 100, 1) if definite else None,
            "count": len(items),
        }

    @staticmethod
    def _filter(cheques, branch, visitor, holding, reliance_band, search):
        if branch:
            cheques = [c for c in cheques if c["branch_name"] and branch in c["branch_name"]]
        if visitor:
            cheques = [c for c in cheques if c["visitor_name"] and visitor in c["visitor_name"]]
        if holding:
            cheques = [c for c in cheques if c["holding"] == holding]
        if reliance_band in RELIANCE_BANDS:
            low, high = RELIANCE_BANDS[reliance_band]
            cheques = [c for c in cheques if (low is None or c["reliance_percent"] >= low)
                       and (high is None or c["reliance_percent"] < high)]
        if search:
            needle = search.strip().lower()
            cheques = [c for c in cheques if needle in c["customer_name"].lower()
                       or needle == (c["customer_code"] or "") or needle == (c["serial_number"] or "")]
        return cheques

    def schedule(self, horizon_days: int, channel: SalesChannel = "all", refresh: bool = False) -> dict[str, dict[str, float]]:
        """Daily «قطعی» and «اتکا» inflow inside the horizon (overdue cheques are not in the forecast)."""
        cheques, _, _, _ = self._load(channel, refresh)
        daily: dict[str, dict[str, float]] = defaultdict(lambda: {"definite_rial": 0.0, "reliance_rial": 0.0})
        for c in cheques:
            if c["hybrid_settlement"] or not 0 <= c["days_to_due"] < horizon_days:
                continue
            daily[c["due_date"]]["definite_rial"] += c["amount_rial"]
            daily[c["due_date"]]["reliance_rial"] += c["reliance_amount_rial"]
        return dict(daily)

    def report(self, horizon_days: int = 30, channel: SalesChannel = "all", branch: str | None = None,
               visitor: str | None = None, holding: str | None = None, reliance_band: str | None = None,
               search: str | None = None, refresh: bool = False) -> dict[str, Any]:
        horizon_days = max(1, min(int(horizon_days), 365))
        cheques, returned, sources, warnings = self._load(channel, refresh)
        # برگشتی واقعی: راهکاران فقط «واخواست»؛ کارآمد «مانده تسویه چک‌های برگشتی نزد مشتری» (وضعیت ۷ سال مالی جاری).
        # بقیه (حقوقی راهکاران، «برگشت نزذ صندوق» کد ۶ کارآمد، …) «تعیین تکلیف نشده» حساب می‌شوند.
        def is_returned(r: dict[str, Any]) -> bool:
            if r["system"] == "rahkaran":
                return r.get("state") == RAHKARAN_PROTESTED_STATE
            return r.get("state") in KARAMAD_RETURNED_STATES
        legal = [r for r in returned if not is_returned(r)]
        since = returned_from_date()
        returned = [
            r for r in returned
            if is_returned(r) and (r["system"] != "rahkaran" or (r.get("due_date") and r["due_date"] >= since))
        ]
        cheques = self._filter(cheques, branch, visitor, holding, reliance_band, search)
        settlement = [c for c in cheques if c["hybrid_settlement"]]
        counted = [c for c in cheques if not c["hybrid_settlement"]]
        in_horizon = [c for c in counted if 0 <= c["days_to_due"] < horizon_days]
        overdue = [c for c in counted if c["days_to_due"] < 0]

        timeline = []
        by_day: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for c in in_horizon:
            by_day[c["days_to_due"]].append(c)
        for offset in range(horizon_days):
            day = self.today + timedelta(days=offset)
            timeline.append({"date": day.isoformat(), "date_jalali": format_jalali_date(day),
                             **self._sum(by_day.get(offset, []))})

        by_holding: dict[str, list[dict[str, Any]]] = defaultdict(list)
        by_channel: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for c in in_horizon:
            by_holding[c["holding"]].append(c)
            by_channel[c["channel"]].append(c)

        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for c in in_horizon:
            grouped[c["customer_key"]].append(c)
        customers = []
        for key, items in grouped.items():
            first = items[0]
            customers.append({
                "customer_key": key, "system": first["system"], "channel": first["channel"],
                "customer_code": first["customer_code"], "customer_name": first["customer_name"],
                **self._sum(items),
                "nearest_due_date_jalali": min(items, key=lambda c: c["days_to_due"])["due_date_jalali"],
                "resolved_history_count": first["resolved_history_count"],
            })
        customers.sort(key=lambda c: -c["collection_risk_rial"])

        buckets = []
        for low, high, label in OVERDUE_AGE_BUCKETS:
            items = [c for c in overdue if low <= -c["days_to_due"] and (high is None or -c["days_to_due"] <= high)]
            buckets.append({"label": label, **self._sum(items)})

        returned_card = {
            "amount_rial": _round(sum(r["amount_rial"] for r in returned)),
            "count": len(returned),
            "last_365_days_rial": _round(sum(r["amount_rial"] for r in returned
                                             if r["due_date"] and (self.today - r["due_date"]).days <= 365)),
            "by_system": [{"system": s, "channel": SYSTEM_CHANNEL[s], "label": CHANNEL_LABELS[SYSTEM_CHANNEL[s]],
                           "amount_rial": _round(sum(r["amount_rial"] for r in returned if r["system"] == s)),
                           "count": sum(1 for r in returned if r["system"] == s)}
                          for s in sorted({r["system"] for r in returned})],
            "in_totals": False,
            "rule": "راهکاران: چک واخواست‌شده از اول سال جاری؛ کارآمد: مانده تسویه چک‌های برگشتی نزد مشتری (vwReturnChequeRemain.UnPaid) در سال مالی جاری؛ فقط برای اطلاع است و در قطعی و اتکا نیست.",
            "from_date_jalali": format_jalali_date(since),
        }

        today_items = [c for c in in_horizon if c["days_to_due"] == 0]
        next_7 = [c for c in in_horizon if c["days_to_due"] < 7]
        data = {
            "horizon": {"days": horizon_days, "from": self.today.isoformat(),
                        "to": (self.today + timedelta(days=horizon_days - 1)).isoformat(),
                        "from_jalali": format_jalali_date(self.today),
                        "to_jalali": format_jalali_date(self.today + timedelta(days=horizon_days - 1))},
            "kpis": {"horizon": self._sum(in_horizon), "today": self._sum(today_items), "next_7_days": self._sum(next_7)},
            "by_holding": [{"holding": h, "label": HOLDING_LABELS[h], **self._sum(items)}
                           for h, items in sorted(by_holding.items(), key=lambda kv: -sum(c["amount_rial"] for c in kv[1]))],
            "by_channel": [{"channel": ch, "label": CHANNEL_LABELS[ch], **self._sum(items)} for ch, items in by_channel.items()],
            "overdue": {**self._sum(overdue), "age_buckets": buckets, "in_totals": False,
                        "by_system": [{"system": sy, **self._sum([c for c in overdue if c["system"] == sy])} for sy in ("rahkaran", "karamad")],
                        # «وضعیت مشخص نشده» = همین چک‌های سررسیدگذشته باز + چک‌های راهکاران با وضعیت غیر از واخواست (مثل حقوقی)
                        "other_state_rial": _round(sum(r["amount_rial"] for r in legal)), "other_state_count": len(legal),
                        "rule": "چک سررسیدگذشته‌ای که نه وصول شده و نه برگشتی است تعیین تکلیف نشده است (راهکاران: هر وضعیتی غیر از واخواست؛ کارآمد: هر وضعیتی غیر از برگشتی نزد مشتری، از جمله «برگشت نزذ صندوق») و در قطعی و اتکای بازه نیست."},
            "returned_open": returned_card,
            "timeline": timeline,
            "customers": customers[:MAX_CUSTOMERS],
            "customer_count": len(customers),
            "hybrid_settlement": {
                **self._sum([c for c in settlement if 0 <= c["days_to_due"] < horizon_days]),
                "eliminated_in_group": channel == "all",
                "rule": "چک‌هایی که هیبرید بابت موجودی به شرکت داده (مشتری راهکاران «هیبرید …») تسویه داخلی است؛ در جمع گروه حساب نمی‌شود.",
            },
            "rule": "قطعی = ۱۰۰٪ مبلغ اسمی چک‌های باز بازه؛ اتکا = مبلغ × درصد اتکای هر چک (سابقه مشتری + قواعد چک). ریسک وصول = قطعی − اتکا.",
        }
        filters = {"horizon_days": horizon_days, "channel": channel, "branch": branch, "visitor": visitor,
                   "holding": holding, "reliance_band": reliance_band, "search": search}
        return {"status": "success", "as_of": self.today.isoformat(), "as_of_jalali": format_jalali_date(self.today),
                "filters": filters, "data": data, "sources": sources, "warnings": warnings}

    @staticmethod
    def _is_returned(r: dict[str, Any]) -> bool:
        """برگشتی واقعی: راهکاران فقط «واخواست»؛ کارآمد «مانده تسویه چک‌های برگشتی نزد مشتری» (کد ۷)."""
        if r["system"] == "rahkaran":
            return r.get("state") == RAHKARAN_PROTESTED_STATE
        return r.get("state") in KARAMAD_RETURNED_STATES

    def status_detail(self, kind: str, refresh: bool = False) -> dict[str, Any]:
        """ریز کارت‌های خلاصه مدیریتی: «برگشتی» یا «تعیین تکلیف نشده»."""
        if kind not in {"returned", "undetermined"}:
            raise ValueError("نوع نامعتبر است؛ returned یا undetermined.")

        def row(c: dict[str, Any], status_label: str) -> dict[str, Any]:
            due = _as_date(c["due_date"])
            return {
                "system": c["system"], "system_label": "راهکاران" if c["system"] == "rahkaran" else "کارآمد",
                "customer_name": c.get("customer_name") or "مشتری نامشخص", "customer_code": c.get("customer_code"),
                "serial_number": c.get("serial_number"), "sayad_number": c.get("sayad_number"),
                "amount_rial": _round(c["amount_rial"]),
                "due_date_jalali": format_jalali_date(due) if due else "",
                "days_overdue": (self.today - due).days if due else None,
                "status_label": status_label, "branch_name": c.get("branch_name"), "visitor_name": c.get("visitor_name"),
            }

        if kind == "returned":
            _, returned, _, warnings = self._load("all", refresh)
            since = returned_from_date()
            rows = [row(r, r.get("status_label") or "") for r in returned
                    if self._is_returned(r) and (r["system"] != "rahkaran" or (r.get("due_date") and r["due_date"] >= since))]
            title = "چک‌های برگشتی"
            rule = ("راهکاران: واخواست‌شده از " + format_jalali_date(returned_from_date()) + " به بعد · "
                    "کارآمد: مانده تسویه چک‌های برگشتی نزد مشتری در سال مالی جاری (vwReturnChequeRemain.UnPaid).")
        else:
            rows, warnings = [], []
            try:
                karamad = self._cached("karamad_undetermined", lambda: fetch_karamad_undetermined(self.today), refresh)
            except Exception as exc:
                warnings.append({"code": "karamad_unavailable",
                                 "message": f"چک‌های تعیین تکلیف نشده کارآمد دریافت نشد. ({exc.__class__.__name__})"})
            else:
                rows += [row({
                    "system": "karamad", "amount_rial": float(r["Amount"] or 0), "due_date": r["DueDate"],
                    "customer_name": r["CustomerName"], "customer_code": _code(r["CustomerCode"]),
                    "serial_number": _code(r["ChequeCode"] or r["Serial"]),
                    "sayad_number": _code(r.get("SayadNumber")),
                    "branch_name": r["BranchName"], "visitor_name": r["VisitorName"],
                }, r["StatusName"]) for r in karamad]
            try:
                rahkaran = self._cached("rahkaran_undetermined", lambda: fetch_rahkaran_undetermined(self.today), refresh)
            except Exception as exc:
                warnings.append({"code": "rahkaran_unavailable",
                                 "message": f"چک‌های تعیین تکلیف نشده راهکاران دریافت نشد. ({exc.__class__.__name__})"})
            else:
                rows += [row({
                    "system": "rahkaran", "amount_rial": float(r["Amount"] or 0), "due_date": r["DueDate"],
                    "customer_name": r["CustomerName"], "customer_code": _code(r["CustomerCode"]),
                    "serial_number": _code(r["SerialNumber"]), "sayad_number": _code(r["SayadNumber"]),
                    "branch_name": r["BankBranchName"],
                }, RAHKARAN_UNDETERMINED_LABELS[r["State"]]) for r in rahkaran]
            title = "چک‌های تعیین تکلیف نشده"
            rule = ("راهکاران: چک دریافتی عادی با سررسید قبل از تاریخ گزارش، در وضعیت نزد بانک، نزد صندوق، "
                    "نزد مأمور وصول یا در انتظار واگذاری به مأمور وصول؛ "
                    "کارآمد: سررسید قبل از تاریخ گزارش و آخرین وضعیت «نزد صندوق»، «برگشت نزد صندوق» یا «واگذار شده».")
        rows.sort(key=lambda x: -(x["amount_rial"] or 0))

        def group(key: str) -> list[dict[str, Any]]:
            out: dict[Any, dict[str, Any]] = {}
            for x in rows:
                k = x[key] or "—"
                g = out.setdefault(k, {"label": k, "amount_rial": 0.0, "count": 0})
                g["amount_rial"] += x["amount_rial"]
                g["count"] += 1
            return sorted(({**g, "amount_rial": _round(g["amount_rial"])} for g in out.values()), key=lambda g: -g["amount_rial"])

        ages = []
        for low, high, label in ((1, 30, "تا ۳۰ روز"), (31, 90, "۳۱ تا ۹۰ روز"), (91, 365, "۹۱ تا ۳۶۵ روز"), (366, None, "بیش از یک سال")):
            items = [x for x in rows if x["days_overdue"] is not None and low <= x["days_overdue"]
                     and (high is None or x["days_overdue"] <= high)]
            ages.append({"label": label, "amount_rial": _round(sum(x["amount_rial"] for x in items)), "count": len(items)})
        customers = group("customer_name")
        return {
            "status": "success", "kind": kind, "title": title, "rule": rule,
            "as_of_jalali": format_jalali_date(self.today),
            "amount_rial": _round(sum(x["amount_rial"] for x in rows)), "count": len(rows),
            "customer_count": len(customers),
            "by_system": group("system_label"), "by_status": group("status_label"),
            "by_age": ages, "top_customers": customers[:8],
            "cheques": rows, "warnings": warnings,
        }

    def open_list(self, horizon_days: int = 365, refresh: bool = False) -> dict[str, Any]:
        """ریز کارت «چک‌های آینده» نمای مدیر: هر چک باز سررسیدنشده داخل افق (همان in_horizon گزارش، بدون تسویه هیبرید)،
        تا جمع ردیف‌ها دقیقاً همان kpis.horizon.definite_rial باشد."""
        horizon_days = max(1, min(int(horizon_days), 365))
        cheques, _, sources, warnings = self._load("all", refresh)
        rows = [{
            "cheque_id": c["cheque_id"], "system": c["system"], "channel": c["channel"],
            "system_label": "راهکاران" if c["system"] == "rahkaran" else "کارآمد",
            "customer_name": c["customer_name"], "customer_code": c["customer_code"],
            "serial_number": c["serial_number"], "amount_rial": _round(c["amount_rial"]),
            "due_date": c["due_date"], "due_date_jalali": c["due_date_jalali"], "days_to_due": c["days_to_due"],
            "holding": c["holding"], "holding_label": HOLDING_LABELS.get(c["holding"], c["holding"]),
            "status_label": c.get("status_label") or HOLDING_LABELS.get(c["holding"], ""),
            "branch_name": c["branch_name"], "visitor_name": c["visitor_name"],
            "reliance_percent": c["reliance_percent"], "reliance_amount_rial": c["reliance_amount_rial"],
            "is_raw_material": bool(c.get("is_raw_material")),
        } for c in cheques if not c["hybrid_settlement"] and 0 <= c["days_to_due"] < horizon_days]
        rows.sort(key=lambda x: (x["days_to_due"], -x["amount_rial"]))
        return {"status": "success", "as_of_jalali": format_jalali_date(self.today), "horizon_days": horizon_days,
                "amount_rial": _round(sum(x["amount_rial"] for x in rows)), "count": len(rows),
                "cheques": rows, "sources": sources, "warnings": warnings}

    def customer_detail(self, system: str, customer_ref: str, refresh: bool = False) -> dict[str, Any]:
        channel: SalesChannel = "b2b" if system == "rahkaran" else "hybrid"
        cheques, _, sources, warnings = self._load(channel, refresh)
        key = f"{system}:{customer_ref}"
        items = sorted((c for c in cheques if c["customer_key"] == key), key=lambda c: c["days_to_due"])
        future = [c for c in items if c["days_to_due"] >= 0]
        return {
            "status": "success", "as_of": self.today.isoformat(), "as_of_jalali": format_jalali_date(self.today),
            "filters": {"system": system, "customer_ref": customer_ref},
            "data": {
                "customer_name": items[0]["customer_name"] if items else None,
                "open": self._sum(future),
                "overdue": self._sum([c for c in items if c["days_to_due"] < 0]),
                "cheques": [_public(c) for c in items],
            },
            "sources": sources, "warnings": warnings,
        }
