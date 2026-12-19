import inspect
from datetime import date

from app.services.karamad_sales_network_service import (
    KaramadSalesNetworkService,
    _allocate_visitor_returned_cheques,
)


def _row(
    visitor_ref: int,
    dl_ref: int | None,
    unpaid: float,
    due_date: date,
    *,
    dl_code: str = "C1",
    dl_name: str = "مشتری ۱",
    cheque_no: str = "100",
    serial: str = "S100",
    status_name: str = "برگشتی نزد مشتری",
):
    return {
        "VisitorRef": visitor_ref,
        "DLRef": dl_ref,
        "DLCode": dl_code,
        "DLName": dl_name,
        "ChequeNo": cheque_no,
        "Serial": serial,
        "UnPaid": unpaid,
        "DueDate": due_date,
        "StatusName": status_name,
    }


def test_uses_unpaid_amount_for_partially_paid_cheque():
    rows = [_row(1, 10, 350.0, date(2026, 6, 1))]
    positions = {10: {"balance_rial": 1000.0}}

    result = _allocate_visitor_returned_cheques(rows, positions)

    assert list(result.keys()) == [1]
    assert len(result[1]) == 1
    assert result[1][0]["amount_rial"] == 350.0
    assert set(result[1][0].keys()) == {
        "customer_code",
        "customer_name",
        "number",
        "serial",
        "amount_rial",
        "due_date_jalali",
        "status",
    }


def test_excludes_cheques_when_customer_ledger_balance_is_zero_or_credit():
    rows = [
        _row(1, 10, 500.0, date(2026, 5, 1), cheque_no="1"),
        _row(1, 20, 400.0, date(2026, 5, 2), cheque_no="2"),
        _row(1, 30, 300.0, date(2026, 5, 3), cheque_no="3"),
    ]
    positions = {
        10: {"balance_rial": 0.0},
        20: {"balance_rial": -250.0},
        # 30 missing from positions => balance 0.0
    }

    result = _allocate_visitor_returned_cheques(rows, positions)

    assert result == {}


def test_caps_cheque_amount_at_positive_ledger_balance():
    rows = [_row(7, 10, 800.0, date(2026, 7, 1))]
    positions = {10: {"balance_rial": 275.5}}

    result = _allocate_visitor_returned_cheques(rows, positions)

    assert len(result[7]) == 1
    assert result[7][0]["amount_rial"] == 275.5


def test_allocates_newest_first_keeping_1404_and_splitting_across_visitors():
    # Rows come in DueDate DESC order: 1405 cheque (600), then 1404 cheque (500), then older 1404 cheque (300)
    rows = [
        _row(1, 10, 600.0, date(2026, 5, 1), cheque_no="1405-A", serial="SA"),
        _row(2, 10, 500.0, date(2025, 11, 1), cheque_no="1404-B", serial="SB"),
        _row(2, 10, 300.0, date(2025, 5, 1), cheque_no="1404-C", serial="SC"),
    ]
    # Ledger covers all of 1405-A (600) and part of 1404-B (350); 1404-C gets excluded
    positions = {10: {"balance_rial": 950.0}}

    result = _allocate_visitor_returned_cheques(rows, positions)

    assert [c["number"] for c in result[1]] == ["1405-A"]
    assert result[1][0]["amount_rial"] == 600.0
    assert [c["number"] for c in result[2]] == ["1404-B"]
    assert result[2][0]["amount_rial"] == 350.0


def test_keeps_1404_cheque_in_full_when_ledger_covers_both_and_skips_zero_unpaid():
    rows = [
        _row(1, 10, 0.0, date(2026, 6, 1), cheque_no="ZERO"),
        _row(1, 10, 400.0, date(2025, 10, 1), cheque_no="1404-FULL"),
        _row(3, None, 150.0, date(2025, 9, 1), cheque_no="NO-DL"),
    ]
    positions = {10: {"balance_rial": 1000.0}}

    result = _allocate_visitor_returned_cheques(rows, positions)

    assert [c["number"] for c in result[1]] == ["1404-FULL"]
    assert result[1][0]["amount_rial"] == 400.0
    assert [c["number"] for c in result[3]] == ["NO-DL"]
    assert result[3][0]["amount_rial"] == 150.0


def test_visitor_finance_sql_uses_vw_return_cheque_remain_and_returned_from_date():
    src = inspect.getsource(KaramadSalesNetworkService._visitor_finance)
    returned_section = src.split("returned_rows =", 1)[1].split("cheques = _allocate_visitor_returned_cheques", 1)[0]

    assert "vwReturnChequeRemain" in returned_section
    assert "r.[UnPaid]" in returned_section
    assert "returned_from_date()" in returned_section
    assert "d.[Price]" not in returned_section
    assert "not_guarantee_cheque(\"d\")" in returned_section
    assert "OPTION(MAXDOP 1)" in returned_section
    assert "return_balance_window" not in returned_section
    assert "\"returned_cheque_count\": len(chq_list)" in src
    assert "\"returned_cheque_rial\": _num(sum(x[\"amount_rial\"] for x in chq_list))" in src
    assert "\"returned_cheques\": chq_list" in src
