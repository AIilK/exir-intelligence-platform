"""Attribute the current receivable balance to the months of ledger debits."""
from collections import defaultdict
from datetime import timedelta
from typing import Any

import jdatetime
from sqlalchemy import text

from app.utils.jalali import format_jalali_date


UNATTRIBUTED = "unattributed"
START_1405 = jdatetime.date(1405, 1, 1).togregorian()
START_1406 = jdatetime.date(1406, 1, 1).togregorian()
CARRYOVER_1404 = START_1405 - timedelta(days=1)


def allocate_months(balance: float, debits: list[tuple[Any, float]]) -> dict[str, float]:
    """Under FIFO, the balance remains against the newest debits first."""
    remaining = balance
    months = defaultdict(float)
    for when, amount in debits:
        if remaining <= 0:
            break
        allocated = min(remaining, amount)
        if allocated <= 0:
            continue
        jalali = format_jalali_date(when)
        period = jalali[:7] if jalali else UNATTRIBUTED
        if jalali and period < "1405/01":
            period = "before_1405"
        months[period] += allocated
        remaining -= allocated
    if remaining > 0:
        months[UNATTRIBUTED] += remaining
    return dict(months)


def rahkaran_monthly_account_balances() -> list[dict]:
    from app.database.sqlserver import get_sqlserver_engine
    from app.services.customer_intelligence_service import MAIN_SLS
    from app.services.manager_combined_service import _cached, receivables_report

    def load():
        customers = receivables_report(include_details=True)["customers"]
        query = text("""
            WITH active_fy AS (
                SELECT TOP (1) [StartDate], [EndDate]
                FROM GNR3.[LedgerFiscalYear]
                WHERE [LedgerRef] = 1 AND CAST(GETDATE() AS date) BETWEEN [StartDate] AND [EndDate]
                ORDER BY [StartDate] DESC
            )
            SELECT vi.[DLLevel4] AS [Code], booked.[Day], SUM(vi.[Debit]) AS [Amount]
            FROM FIN3.[VoucherItem] vi
            JOIN FIN3.[Voucher] v ON v.[VoucherID] = vi.[VoucherRef]
            JOIN FIN3.[SL] sl ON sl.[SLID] = vi.[SLRef]
            CROSS JOIN active_fy fy
            CROSS APPLY (VALUES (CASE WHEN v.[VoucherTypeRef] IN (6, 11)
                AND v.[Date] >= :start_1405 AND v.[Date] < :start_1406 THEN :carryover
                ELSE CAST(v.[Date] AS date) END)) booked([Day])
            WHERE sl.[Code] IN (:account1, :account2) AND vi.[DLLevel4] IS NOT NULL AND vi.[Debit] > 0
              AND v.[Date] >= fy.[StartDate] AND v.[Date] < DATEADD(day, 1, fy.[EndDate])
            GROUP BY vi.[DLLevel4], booked.[Day]
            ORDER BY booked.[Day] DESC
        """)
        debits = defaultdict(list)
        with get_sqlserver_engine().connect() as connection:
            params = {"account1": MAIN_SLS[0], "account2": MAIN_SLS[1],
                      "start_1405": START_1405, "start_1406": START_1406, "carryover": CARRYOVER_1404}
            for row in connection.execute(query, params).mappings():
                debits[str(row["Code"])].append((row["Day"], float(row["Amount"])))
        return [{"code": row["code"], "months": allocate_months(row["balance_rial"], debits[row["code"].strip().lstrip("0")])}
                for row in customers if row["balance_rial"] > 0]

    return _cached("rahkaran_monthly_account_balances", load)
