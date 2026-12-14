from __future__ import annotations

from datetime import date

from app.services.karamad_customer_account_service import KaramadCustomerAccountService
from app.services.karamad_sales_network_service import KaramadSalesNetworkService
from app.services.karamad_unposted_payment_service import KaramadUnpostedPaymentService


class _FakeResult:
    def __init__(self, rows=None):
        self._rows = list(rows or [])

    def mappings(self):
        return self

    def all(self):
        return self._rows

    def first(self):
        return self._rows[0] if self._rows else None

    def __iter__(self):
        return iter(self._rows)


class _RecordingConnection:
    def __init__(self, responses):
        self.queries: list[str] = []
        self._responses = list(responses)

    def execution_options(self, **_kwargs):
        return self

    def execute(self, statement, _params=None):
        self.queries.append(str(statement))
        rows = self._responses.pop(0) if self._responses else []
        return _FakeResult(rows)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class _RecordingEngine:
    def __init__(self, responses=None):
        self.conn = _RecordingConnection(responses or [])

    def connect(self):
        return self.conn


def _strip_ledger_cte(sql: str) -> str:
    """Drop the shared _LEDGER_LINES CTE body so assertions check the outer matching/grouping."""
    marker = "t.[isDeleted] IS NULL)"
    idx = sql.index(marker) + len(marker)
    return sql[sql.index(")", idx) + 1 :]


def test_customer_account_service_matches_dlref_only():
    eng = _RecordingEngine([
        [{"DLRef": 549, "DebtorAmount": 1000, "CreditorAmount": 200}],
    ])
    svc = KaramadCustomerAccountService(engine=eng)
    pos = svc.bulk_account_positions()
    assert pos[549]["balance_rial"] == 800.0
    bulk_outer = _strip_ledger_cte(eng.conn.queries[0])
    assert "l.[DLRef]" in bulk_outer
    assert "DL2Ref" not in bulk_outer
    assert "DL3Ref" not in bulk_outer

    eng2 = _RecordingEngine([
        [{
            "DLID": 549,
            "DLName": "مشتری نمونه",
            "FiscalYearRef": 10,
            "DateStart": date(2026, 3, 21),
            "DateEnd": date(2027, 3, 20),
            "SLID": 1,
            "SLCode": "1313",
            "SLName": "بدهکاران تجاری",
            "DebtorAmount": 500,
            "CreditorAmount": 100,
            "NetAmount": 400,
            "TransactionCount": 1,
        }],
    ])
    svc2 = KaramadCustomerAccountService(engine=eng2)
    res = svc2.account_position(549)
    assert res["balance_rial"] == 400.0
    pos_outer = _strip_ledger_cte(eng2.conn.queries[0])
    assert "l.[DLRef] = dl.[ID]" in pos_outer
    assert "DL2Ref" not in pos_outer
    assert "DL3Ref" not in pos_outer

    eng3 = _RecordingEngine([[]])
    svc3 = KaramadCustomerAccountService(engine=eng3)
    svc3.ledger_entries(549, limit=10)
    entries_outer = _strip_ledger_cte(eng3.conn.queries[0])
    assert "l.[DLRef] = :dl_ref" in entries_outer
    assert "DL2Ref" not in entries_outer
    assert "DL3Ref" not in entries_outer


def test_sales_network_monthly_and_last_payment_match_dlref_only():
    conn = _RecordingConnection([
        [],
        [],
    ])
    KaramadSalesNetworkService._monthly_debt(
        conn, "SELECT [ID] FROM dbo.[tblCustomer] WHERE [BranchRef] = :sid", {"sid": 1}, {549: 1000.0}
    )
    KaramadSalesNetworkService._last_payment_dates(
        conn, "SELECT [ID] FROM dbo.[tblCustomer] WHERE [BranchRef] = :sid", {"sid": 1}
    )
    for sql in conn.queries:
        outer = _strip_ledger_cte(sql)
        assert "l.[DLRef]" in outer
        assert "DL2Ref" not in outer
        assert "DL3Ref" not in outer


def test_unposted_payment_service_matches_dlref_only():
    eng = _RecordingEngine([
        [{"ID": 10, "DateStart": date(2026, 3, 21)}],
        [{"DL": 549, "Posted": 500, "Temp": 100}],
        [],
        [],
    ])
    svc = KaramadUnpostedPaymentService(engine=eng)
    svc.build()
    balance_sql = eng.conn.queries[1]
    outer = balance_sql[balance_sql.index("lines AS (") :]
    assert "l.[DLRef]" in outer
    assert "DL2Ref" not in outer
    assert "DL3Ref" not in outer
