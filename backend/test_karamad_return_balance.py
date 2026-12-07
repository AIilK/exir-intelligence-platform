from datetime import date
from sqlalchemy import create_engine, text
from app.api.v1.finance_dashboard import _karamad_return_balance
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
