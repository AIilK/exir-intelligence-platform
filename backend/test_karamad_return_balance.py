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
