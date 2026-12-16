from datetime import date
from sqlalchemy import create_engine, text
from app.api.v1.finance_dashboard import _attach_return_report_ledger_split, _karamad_return_balance
from app.database import karamad_sqlserver


def test_due_year_and_unpaid_not_booking_year_or_face_value(monkeypatch):
    engine = create_engine("sqlite://")
    with engine.begin() as c:
        c.execute(text("ATTACH DATABASE ':memory:' AS dbo"))
        c.execute(text("CREATE TABLE dbo.tblChequeD (inx INTEGER, Code TEXT, BranchRef INTEGER, DLRef INTEGER, DueDate DATE, BookDate DATE, StatusRef INTEGER, Price NUMERIC)"))
        c.execute(text("CREATE TABLE dbo.vwReturnChequeRemain (inx INTEGER, UnPaid NUMERIC)"))
        c.execute(text("CREATE TABLE dbo.tblBranch (ID INTEGER, Name TEXT)"))
        c.execute(text("CREATE TABLE dbo.tblDL (ID INTEGER, Code TEXT, Name TEXT)"))
        for ident, due, status, remaining in [(1, '2026-03-20', 7, 250), (2, '2026-03-21', 7, 70), (3, '2027-03-20', 7, 30), (4, '2027-03-21', 7, 400), (5, '2026-06-01', 8, 500), (88802, '2025-04-05', 7, 250), (95547, '2026-03-16', 7, 120), (88622, '2026-03-01', 7, 110), (86820, '2026-02-20', 7, 1000)]:
            c.execute(text("INSERT INTO dbo.tblChequeD VALUES (:id, '001', 1, 1, :due, '2025-01-01', :status, 1000)"), {"id": ident, "due": due, "status": status})
            c.execute(text("INSERT INTO dbo.vwReturnChequeRemain VALUES (:id, :remaining)"), {"id": ident, "remaining": remaining})
    monkeypatch.setattr(karamad_sqlserver, "get_karamad_sqlserver_engine", lambda: engine)
    report = _karamad_return_balance()
    assert report["remaining_rial"] == 580
    assert {q["cheque_id"] for row in report["rows"] for q in row["cheques"]} == {2, 3, 88802, 95547, 88622}
    assert sum(q["remaining_rial"] for row in report["rows"] for q in row["cheques"]) == report["remaining_rial"]

    # Carryovers follow live status and settlements, rather than a fixed addition.
    with engine.begin() as c:
        c.execute(text("UPDATE dbo.tblChequeD SET StatusRef = 8 WHERE inx = 88802"))
        c.execute(text("UPDATE dbo.vwReturnChequeRemain SET UnPaid = 20 WHERE inx = 95547"))
    assert _karamad_return_balance()["remaining_rial"] == 230


def test_attach_return_report_ledger_split_preserves_integrity_before_and_after_posting():
    # Before posting/closing:
    # - DL 10: debtor 1000, returned 300 -> all 300 inside ledger
    # - DL 20: creditor -50, returned 200 -> 0 inside ledger, 200 outside
    # - DL 30: debtor 120, returned 250 -> 120 inside ledger, 130 outside
    report = {
        "remaining_rial": 750,
        "rows": [
            {"branch_id": 1, "dl_ref": 10, "remaining_rial": 300},
            {"branch_id": 1, "dl_ref": 20, "remaining_rial": 200},
            {"branch_id": 1, "dl_ref": 30, "remaining_rial": 250},
        ],
    }
    positions = {
        10: {"balance_rial": 1000.0},
        20: {"balance_rial": -50.0},
        30: {"balance_rial": 120.0},
    }
    out = _attach_return_report_ledger_split(report, positions)
    assert out["in_ledger_rial"] == 420.0
    assert out["outside_ledger_rial"] == 330.0
    assert [r["in_ledger_rial"] for r in out["rows"]] == [300.0, 0.0, 120.0]
    assert [r["outside_ledger_rial"] for r in out["rows"]] == [0.0, 200.0, 130.0]

    # After treasury closes DL 20's settled cheque and posts DL 30's missing 130 return voucher:
    report_after = {
        "remaining_rial": 550,
        "rows": [
            {"branch_id": 1, "dl_ref": 10, "remaining_rial": 300},
            {"branch_id": 1, "dl_ref": 30, "remaining_rial": 250},
        ],
    }
    positions_after = {
        10: {"balance_rial": 1000.0},
        20: {"balance_rial": -50.0},
        30: {"balance_rial": 250.0},
    }
    out_after = _attach_return_report_ledger_split(report_after, positions_after)
    assert out_after["in_ledger_rial"] == 550.0
    assert out_after["outside_ledger_rial"] == 0.0


def test_deduct_credit_fifo_removes_oldest_periods_first():
    from app.services.karamad_sales_network_service import _deduct_credit_fifo

    totals = {
        "1405/03": 500.0,
        "1405/01": 300.0,
        "before_1405": 200.0,
        "unattributed": 100.0,
    }
    # Credit 350 -> wipes unattributed (100), before_1405 (200), and 50 from 1405/01
    out = _deduct_credit_fifo(totals, 350.0)
    assert out == {"1405/01": 250.0, "1405/03": 500.0}
    assert sum(out.values()) == 750.0

    # Credit exceeding total debt wipes all periods cleanly
    assert _deduct_credit_fifo(totals, 5000.0) == {}


def test_sales_network_debt_includes_net_receivable():
    from app.services.karamad_sales_network_service import _debt

    positions = {
        1: {"balance_rial": 1000.0},
        2: {"balance_rial": 500.0},
        3: {"balance_rial": -300.0},
    }
    d = _debt([1, 2, 3], positions)
    assert d["open_account_receivable_rial"] == 1500.0
    assert d["customer_credit_rial"] == 300.0
    assert d["net_receivable_rial"] == 1200.0


def test_sales_network_returned_cheques_use_unpaid_and_match_ledger_split():
    from app.services.karamad_sales_network_service import (
        BRANCH_MAIN_CUSTOMERS,
        KaramadSalesNetworkService,
        _allocate_debt,
        _group_by_customer,
    )

    engine = create_engine("sqlite://")
    with engine.begin() as c:
        c.execute(text("ATTACH DATABASE ':memory:' AS dbo"))
        c.execute(
            text(
                "CREATE TABLE dbo.tblChequeD "
                "(inx INTEGER, BranchRef INTEGER, DLRef INTEGER, FactorRef INTEGER, DueDate DATE, StatusRef INTEGER, Price NUMERIC)"
            )
        )
        c.execute(text("CREATE TABLE dbo.vwReturnChequeRemain (inx INTEGER, UnPaid NUMERIC)"))
        c.execute(text("CREATE TABLE dbo.tblFactorF (ID INTEGER, VisitorRef INTEGER)"))
        c.execute(text("CREATE TABLE dbo.tblCustomer (ID INTEGER, BranchRef INTEGER, DLRef INTEGER)"))

        c.execute(text("INSERT INTO dbo.tblCustomer VALUES (1, 8, 101), (2, 8, 102), (3, 8, 103), (4, 8, 104)"))
        c.execute(text("INSERT INTO dbo.tblFactorF VALUES (10, 501), (11, 502)"))

        cheques = [
            # Fully settled in Karamad (Price=350, UnPaid=0) -> excluded
            (1, 8, 101, 10, "2026-06-01", 7, 350, 0),
            # Partially settled in Karamad (Price=246, UnPaid=46) -> 46, not 246
            (2, 8, 102, 11, "2026-06-05", 7, 246, 46),
            # Approved carryover cheque from 1404 -> included with UnPaid=110
            (88622, 8, 103, None, "2026-03-01", 7, 200, 110),
            # Non-carryover 1404 cheque -> excluded
            (86820, 8, 104, None, "2026-02-20", 7, 1000, 1000),
            # Wrong status (StatusRef=8) -> excluded
            (5, 8, 104, None, "2026-06-10", 8, 500, 500),
        ]
        for ident, bid, dl, fref, due, status, price, unpaid in cheques:
            c.execute(
                text("INSERT INTO dbo.tblChequeD VALUES (:id, :bid, :dl, :fref, :due, :status, :price)"),
                {"id": ident, "bid": bid, "dl": dl, "fref": fref, "due": due, "status": status, "price": price},
            )
            c.execute(
                text("INSERT INTO dbo.vwReturnChequeRemain VALUES (:id, :unpaid)"),
                {"id": ident, "unpaid": unpaid},
            )

    with engine.connect() as conn:
        open_amounts = KaramadSalesNetworkService._open_returned_amounts(conn, [8])
        returned_rows = KaramadSalesNetworkService._customer_returned_cheques(
            conn, BRANCH_MAIN_CUSTOMERS, {"sid": 8}
        )

    assert open_amounts == {102: 46.0, 103: 110.0}
    assert [(int(r["DLRef"]), float(r["Price"])) for r in returned_rows] == [(102, 46.0), (103, 110.0)]

    # Ledger balances: DL 101=500 (settled cheque), DL 102=200 (46 returned), DL 103=80 (<110 returned)
    positions = {
        101: {"balance_rial": 500.0},
        102: {"balance_rial": 200.0},
        103: {"balance_rial": 80.0},
        104: {"balance_rial": 1000.0},
    }
    _, by_returned = _group_by_customer([], returned_rows)
    table_returned_total = sum(
        s["amount"]
        for dl in (101, 102, 103, 104)
        for s in _allocate_debt(positions[dl]["balance_rial"], [], by_returned.get(dl, []))
        if s["kind"] == "returned_cheque"
    )
    report = {
        "remaining_rial": 156.0,
        "rows": [
            {"branch_id": 8, "dl_ref": 102, "remaining_rial": 46.0},
            {"branch_id": 8, "dl_ref": 103, "remaining_rial": 110.0},
        ],
    }
    split_report = _attach_return_report_ledger_split(report, positions)
    assert table_returned_total == split_report["in_ledger_rial"] == 126.0


def test_debt_detail_prefers_tbldl_name_with_customer_fallback(monkeypatch):
    from unittest.mock import patch
    from app.services import karamad_sales_network_service as mod

    engine = create_engine("sqlite://")
    with engine.begin() as c:
        c.execute(text("ATTACH DATABASE ':memory:' AS dbo"))
        c.execute(text("CREATE TABLE dbo.tblDL (ID INTEGER, Name TEXT)"))
        c.execute(text("CREATE TABLE dbo.tblCustomer (ID INTEGER, BranchRef INTEGER, DLRef INTEGER, Code TEXT, Name TEXT)"))
        c.execute(text("CREATE TABLE dbo.tblFactorF (ID INTEGER, CustomerRef INTEGER, VisitorRef INTEGER, FactorPriceP NUMERIC, DateE DATE, VoucherRef INTEGER)"))
        c.execute(text("CREATE TABLE dbo.tblVoucher (ID INTEGER, DateE DATE)"))
        c.execute(text("CREATE TABLE dbo.tblChequeD (inx INTEGER, BranchRef INTEGER, DLRef INTEGER, FactorRef INTEGER, DueDate DATE, StatusRef INTEGER, Price NUMERIC)"))
        c.execute(text("CREATE TABLE dbo.vwReturnChequeRemain (inx INTEGER, UnPaid NUMERIC)"))
        c.execute(text("CREATE TABLE dbo.tblVisitor (ID INTEGER, Name TEXT)"))

        c.execute(text("INSERT INTO dbo.tblDL VALUES (66953, 'حقیقت خواه علیرضا-بهداشتی توپولی'), (66954, '   ')"))
        c.execute(
            text(
                "INSERT INTO dbo.tblCustomer VALUES "
                "(1, 6, 66953, '60100216', 'حقیقت خواه زهرا-خرازی حقیقت خواه'), "
                "(2, 6, 66954, '60100217', 'نام مشتری بدون تفصیلی'), "
                "(3, 6, 66955, '60100218', 'نام مشتری بدون ردیف تفصیلی')"
            )
        )

    class _ConnProxy:
        def __init__(self, conn):
            self._conn = conn

        def execution_options(self, **kwargs):
            return self._conn

        def __enter__(self):
            return self._conn

        def __exit__(self, *args):
            return self._conn.__exit__(*args)

        def __getattr__(self, name):
            return getattr(self._conn, name)

    class _EngineProxy:
        def connect(self):
            return _ConnProxy(engine.connect())

    svc = mod.KaramadSalesNetworkService()
    svc._engine = _EngineProxy()
    positions = {
        66953: {"balance_rial": 17_655_803.0},
        66954: {"balance_rial": 5_000_000.0},
        66955: {"balance_rial": 2_000_000.0},
    }
    monkeypatch.setattr(mod, "ledger_positions", lambda: positions)
    with patch.object(svc, "_last_payment_dates", return_value={}), \
         patch.object(svc, "_monthly_debt", return_value={}):
        detail = svc._debt_detail("branch", 6)

    by_dl = {c["dl_ref"]: c["customer_name"] for c in detail["customers"]}
    assert by_dl[66953] == "حقیقت خواه علیرضا-بهداشتی توپولی"
    assert by_dl[66954] == "نام مشتری بدون تفصیلی"
    assert by_dl[66955] == "نام مشتری بدون ردیف تفصیلی"


def test_monthly_debt_and_last_payment_net_sharing_vouchers():
    import jdatetime
    from app.services.karamad_sales_network_service import BRANCH_MAIN_CUSTOMERS, KaramadSalesNetworkService

    engine = create_engine("sqlite://")
    with engine.begin() as c:
        c.execute(text("ATTACH DATABASE ':memory:' AS dbo"))
        c.execute(text("CREATE TABLE dbo.tblFiscalYear (ID INTEGER, DateStart DATE, DateEnd DATE)"))
        c.execute(text("CREATE TABLE dbo.tblSL (ID INTEGER, Code TEXT)"))
        c.execute(text("CREATE TABLE dbo.tblCustomer (ID INTEGER, BranchRef INTEGER, DLRef INTEGER)"))
        c.execute(text("CREATE TABLE dbo.tblVoucher (ID INTEGER, FiscalYear INTEGER, DateE DATE, BranchRef INTEGER, KindRef INTEGER)"))
        c.execute(
            text(
                "CREATE TABLE dbo.tblVoucherLines "
                "(SLRef INTEGER, DLRef INTEGER, DL2Ref INTEGER, DL3Ref INTEGER, Debtor NUMERIC, Creditor NUMERIC, Description TEXT, VoucherRef INTEGER, isDeleted INTEGER)"
            )
        )
        c.execute(
            text(
                "CREATE TABLE dbo.tblVoucherLinesTemp "
                "(SLRef INTEGER, DLRef INTEGER, DL2Ref INTEGER, DL3Ref INTEGER, Debtor NUMERIC, Creditor NUMERIC, DateE DATE, BranchRef INTEGER, Description TEXT, Kind INTEGER, FiscalYear INTEGER, isDeleted INTEGER)"
            )
        )

        fy_start = jdatetime.date(1405, 1, 1).togregorian()
        fy_end = jdatetime.date(1405, 12, 29).togregorian()
        c.execute(text("INSERT INTO dbo.tblFiscalYear VALUES (1, :s, :e)"), {"s": fy_start, "e": fy_end})
        c.execute(text("INSERT INTO dbo.tblSL VALUES (1, '1313')"))
        c.execute(text("INSERT INTO dbo.tblCustomer VALUES (1, 18, 72184), (2, 18, 72185)"))

        d_pay = jdatetime.date(1405, 5, 24).togregorian()
        d_aban = jdatetime.date(1405, 8, 30).togregorian()
        d_share = jdatetime.date(1405, 9, 2).togregorian()
        d_azar = jdatetime.date(1405, 9, 17).togregorian()

        vouchers = [
            (1, 1, d_pay, 18, 8),      # real cash payment
            (2, 1, d_aban, 18, 3),     # Aban invoice
            (3, 1, d_share, 18, 24),   # sharing invoice (self-canceling for 72184, net+ for 72185)
            (4, 1, d_share, 18, 30),   # sharing return (self-canceling for 72184)
            (5, 1, d_azar, 18, 3),     # Azar invoice
        ]
        for vid, fy, dt, bid, kind in vouchers:
            c.execute(
                text("INSERT INTO dbo.tblVoucher VALUES (:id, :fy, :dt, :bid, :kind)"),
                {"id": vid, "fy": fy, "dt": dt, "bid": bid, "kind": kind},
            )

        lines = [
            # DL 72184: real payment 100 in Mordad, Aban invoice 1400, Azar invoice 200
            (1, 72184, 0, 100, 1),
            (1, 72184, 1400, 0, 2),
            (1, 72184, 200, 0, 5),
            # DL 72184: self-canceling sharing pairs on 1405/09/02 (Kind 24 and 30)
            (1, 72184, 500, 0, 3),
            (1, 72184, 0, 500, 3),
            (1, 72184, 50, 0, 4),
            (1, 72184, 0, 50, 4),
            # DL 72185: Aban invoice 300, plus net-positive sharing transfer (+400 in Azar: Dr 600, Cr 200)
            (1, 72185, 300, 0, 2),
            (1, 72185, 600, 0, 3),
            (1, 72185, 0, 200, 3),
        ]
        for sl, dl, dr, cr, vref in lines:
            c.execute(
                text("INSERT INTO dbo.tblVoucherLines VALUES (:sl, :dl, NULL, NULL, :dr, :cr, '', :vref, 0)"),
                {"sl": sl, "dl": dl, "dr": dr, "cr": cr, "vref": vref},
            )

    class _MappingsProxy:
        def __init__(self, rows):
            self._rows = [
                {
                    k: (date.fromisoformat(v) if k in ("DateE", "last_date") and isinstance(v, str) else v)
                    for k, v in r.items()
                }
                for r in rows
            ]

        def all(self):
            return self._rows

    class _ResultProxy:
        def __init__(self, res):
            self._rows = list(res.mappings().all())

        def mappings(self):
            return _MappingsProxy(self._rows)

    class _TsqlSqliteConn:
        def __init__(self, conn):
            self._conn = conn

        def execute(self, statement, params=None):
            import re

            sql = str(statement)
            sql = sql.replace(
                "SELECT TOP (1) [ID] AS FiscalYearRef FROM dbo.[tblFiscalYear]\n                WHERE CAST(GETDATE() AS date) BETWEEN [DateStart] AND [DateEnd] ORDER BY [DateStart] DESC",
                "SELECT [ID] AS FiscalYearRef FROM dbo.[tblFiscalYear] ORDER BY [DateStart] DESC LIMIT 1",
            )
            sql = re.sub(r"N'([^']*)'", r"'\1'", sql)
            return _ResultProxy(self._conn.execute(text(sql), params or {}))

    with engine.connect() as raw_conn:
        conn = _TsqlSqliteConn(raw_conn)
        balances = {72184: 1600.0, 72185: 700.0}

        m_branch = KaramadSalesNetworkService._monthly_debt(
            conn, BRANCH_MAIN_CUSTOMERS, {"sid": 18}, balances, year_month=False
        )
        assert m_branch[72184] == {8: 1400.0, 9: 200.0}
        assert m_branch[72185] == {8: 300.0, 9: 400.0}

        m_ym = KaramadSalesNetworkService._monthly_debt(
            conn, BRANCH_MAIN_CUSTOMERS, {"sid": 18}, balances, year_month=True
        )
        assert m_ym[72184] == {"1405/08": 1400.0, "1405/09": 200.0}
        assert m_ym[72185] == {"1405/08": 300.0, "1405/09": 400.0}

        last_pay = KaramadSalesNetworkService._last_payment_dates(
            conn, BRANCH_MAIN_CUSTOMERS, {"sid": 18}
        )
        assert last_pay[72184] == d_pay
        assert 72185 not in last_pay



