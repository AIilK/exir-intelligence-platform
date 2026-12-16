"""Tests for expandable top-down (کل به جز) receivables monthly Excel workbook."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.receivables_monthly_excel import (
    build_receivables_monthly_workbook,
    classify_karamad_branch,
    is_rahkaran_online,
    period_label,
    sort_periods,
)


def _sample_karamad() -> list[dict]:
    return [
        {
            "branch_id": 1,
            "branch_name": "هیبرید خراسان",
            "months": {"before_1405": 1_000_000, "1405/08": 3_000_000, "1405/09": 5_000_000},
            "credit_rial": 500_000,
            "credit_months": {"before_1405": 500_000},
            "returned_rial": 200_000,
            "customers": [
                {
                    "dl_ref": 101,
                    "code": "1001",
                    "name": "فروشگاه آفتاب",
                    "balance_rial": 6_000_000,
                    "returned_rial": 200_000,
                    "months": {"1405/08": 1_000_000, "1405/09": 5_000_000},
                },
                {
                    "dl_ref": 102,
                    "code": "1002",
                    "name": "فروشگاه ماه",
                    "balance_rial": 3_500_000,
                    "returned_rial": 0,
                    "months": {"before_1405": 1_500_000, "1405/08": 2_000_000},
                },
            ],
        },
        {
            "branch_id": 2,
            "branch_name": "زنجيره اي",  # Arabic ي + space (must classify as chain)
            "months": {"1405/09": 2_000_000},
            "credit_rial": 0,
            "credit_months": {},
            "returned_rial": 0,
            "customers": [
                {
                    "dl_ref": 201,
                    "code": "2001",
                    "name": "فروشگاه زنجیره ای",
                    "balance_rial": 2_000_000,
                    "returned_rial": 0,
                    "months": {"1405/09": 2_000_000},
                }
            ],
        },
        {
            "branch_id": 3,
            "branch_name": "اینترنتی",
            "months": {"1405/09": 400_000},
            "credit_rial": 0,
            "credit_months": {},
            "returned_rial": 0,
            "customers": [
                {
                    "dl_ref": 301,
                    "code": "3001",
                    "name": "مشتری اینترنتی کارآمد",
                    "balance_rial": 400_000,
                    "returned_rial": 0,
                    "months": {"1405/09": 400_000},
                }
            ],
        },
    ]


def _sample_rahkaran() -> tuple[list[dict], list[dict]]:
    customers = [
        {"code": "4001", "name": "نماینده تهران", "balance_rial": 10_000_000, "returned_rial": 1_000_000},
        {"code": "4002", "name": "فروش اينترنتي راهکاران", "balance_rial": 2_500_000, "returned_rial": 0},
    ]
    monthly = [
        {"code": "4001", "months": {"1405/08": 4_000_000, "1405/09": 6_000_000}},
        {"code": "4002", "months": {"1405/09": 2_500_000}},
    ]
    return customers, monthly


class TestReceivablesMonthlyExcel(unittest.TestCase):
    def test_classification_and_period_helpers(self):
        assert classify_karamad_branch("زنجیره\u200cای") == "chain"
        assert classify_karamad_branch("زنجيره اي") == "chain"
        assert classify_karamad_branch("اینترنتی") == "karamadOnline"
        assert classify_karamad_branch("هیبرید خراسان") == "karamad"
        assert is_rahkaran_online("فروش اينترنتي")
        assert not is_rahkaran_online("نماینده تهران")
        assert sort_periods(["1405/09", "unattributed", "before_1405", "1405/01"]) == [
            "before_1405",
            "1405/01",
            "1405/09",
            "unattributed",
        ]
        assert period_label("before_1405") == "بدهی از ۱۴۰۴"
        assert period_label("1405/09") == "آذر ۱۴۰۵"

    def test_workbook_all_channels_outline_hierarchy_and_credit_reconciliation(self):
        rk_cust, rk_monthly = _sample_rahkaran()
        stream = build_receivables_monthly_workbook(
            channel="all",
            karamad_branches=_sample_karamad(),
            rahkaran_customers=rk_cust,
            rahkaran_monthly=rk_monthly,
        )
        wb = load_workbook(stream, data_only=False)
        assert wb.sheetnames == ["کل به جز (بازشونده)", "خلاصه ماهانه", "ریز افراد", "توضیحات"]

        ws = wb["کل به جز (بازشونده)"]
        assert ws.sheet_view.rightToLeft is True
        assert ws.sheet_properties.outlinePr.summaryBelow is False
        assert ws.sheet_view.showOutlineSymbols is True
        assert ws.freeze_panes == "C2"

        # Grand total row
        assert ws["A2"].value == "جمع کل مطالبات"
        assert str(ws["C2"].value).startswith("=SUM(")

        labels_by_row = {r: (ws.cell(r, 1).value, ws.row_dimensions[r].outlineLevel, bool(ws.row_dimensions[r].hidden))
                         for r in range(2, ws.max_row + 1)}

        # Channel row: Level 0, visible
        ch_rows = [r for r, (lbl, lvl, hid) in labels_by_row.items() if lbl == "سایر شعب کارآمد"]
        assert len(ch_rows) == 1
        assert labels_by_row[ch_rows[0]][1] == 0
        assert labels_by_row[ch_rows[0]][2] is False

        # Branch row under سایر شعب کارآمد: Level 1, hidden
        br_rows = [r for r, (lbl, lvl, hid) in labels_by_row.items() if str(lbl).strip() == "هیبرید خراسان"]
        assert len(br_rows) == 1
        br_row = br_rows[0]
        assert labels_by_row[br_row][1] == 1
        assert labels_by_row[br_row][2] is True
        assert str(ws.cell(br_row, 3).value).startswith("=SUM(")

        # Customer & credit rows under branch: Level 2, hidden
        cust_rows = [r for r, (lbl, lvl, hid) in labels_by_row.items() if str(lbl).strip() == "فروشگاه آفتاب"]
        assert len(cust_rows) == 1
        assert labels_by_row[cust_rows[0]][1] == 2
        assert labels_by_row[cust_rows[0]][2] is True
        assert ws.cell(cust_rows[0], 2).value == "1001"

        credit_rows = [r for r, (lbl, lvl, hid) in labels_by_row.items() if "کسر بستانکاری" in str(lbl)]
        assert len(credit_rows) == 1
        cr_row = credit_rows[0]
        assert labels_by_row[cr_row][1] == 2
        assert labels_by_row[cr_row][2] is True
        # 500,000 rial credit = -50,000 toman in before_1405 (col C)
        assert ws.cell(cr_row, 3).value == -50_000

        # Flat sheet has AutoFilter and all 6 customers
        ws_flat = wb["ریز افراد"]
        assert ws_flat.auto_filter.ref == "A1:J7"
        assert ws_flat["A8"].value == "جمع کل (ناخالص مشتریان)"

    def test_workbook_single_karamad_channel_filters_and_promotes_outline_levels(self):
        stream = build_receivables_monthly_workbook(
            channel="karamad",
            karamad_branches=_sample_karamad(),
        )
        wb = load_workbook(stream, data_only=False)
        ws = wb["کل به جز (بازشونده)"]

        all_labels = [str(ws.cell(r, 1).value or "").strip() for r in range(2, ws.max_row + 1)]
        assert "جمع کل سایر شعب کارآمد" in all_labels
        assert "هیبرید خراسان" in all_labels
        assert "زنجيره اي" not in all_labels
        assert "اینترنتی" not in all_labels

        # In single-channel Karamad view, branch is Level 0 (visible) and customers are Level 1 (hidden)
        br_row = all_labels.index("هیبرید خراسان") + 2
        cust_row = all_labels.index("فروشگاه آفتاب") + 2
        assert ws.row_dimensions[br_row].outlineLevel == 0
        assert bool(ws.row_dimensions[br_row].hidden) is False
        assert ws.row_dimensions[cust_row].outlineLevel == 1
        assert bool(ws.row_dimensions[cust_row].hidden) is True

    def test_workbook_single_rahkaran_online_channel(self):
        rk_cust, rk_monthly = _sample_rahkaran()
        stream = build_receivables_monthly_workbook(
            channel="rahkaranOnline",
            rahkaran_customers=rk_cust,
            rahkaran_monthly=rk_monthly,
        )
        wb = load_workbook(stream, data_only=False)
        ws = wb["کل به جز (بازشونده)"]

        all_labels = [str(ws.cell(r, 1).value or "").strip() for r in range(2, ws.max_row + 1)]
        assert "فروش اينترنتي راهکاران" in all_labels
        assert "نماینده تهران" not in all_labels

        cust_row = all_labels.index("فروش اينترنتي راهکاران") + 2
        assert ws.row_dimensions[cust_row].outlineLevel == 0
        assert bool(ws.row_dimensions[cust_row].hidden) is False
        assert ws.cell(cust_row, 3).value == 250_000  # 2,500,000 rial -> 250,000 toman

    def test_finance_dashboard_excel_endpoint_returns_xlsx_response(self):
        from app.api.v1.finance_dashboard import receivables_monthly_excel

        rk_cust, rk_monthly = _sample_rahkaran()
        fake_stream = build_receivables_monthly_workbook(
            channel="karamad",
            karamad_branches=_sample_karamad(),
        )
        with patch("app.services.receivables_monthly_excel.build_receivables_monthly_workbook", return_value=fake_stream) as mock_build:
            resp = receivables_monthly_excel(channel="karamad")
        mock_build.assert_called_once_with(channel="karamad")
        assert resp.media_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        assert "receivables-monthly-karamad.xlsx" in resp.headers["Content-Disposition"]
        wb = load_workbook(stream := __import__("io").BytesIO(resp.body), data_only=False)
        assert "کل به جز (بازشونده)" in wb.sheetnames

    def test_karamad_detailed_loader_dedupes_dl_and_computes_credit_months(self):
        from app.services.karamad_sales_network_service import KaramadSalesNetworkService

        svc = KaramadSalesNetworkService.__new__(KaramadSalesNetworkService)

        class _Mappings:
            def __init__(self, rows):
                self._rows = rows
            def mappings(self):
                return self
            def all(self):
                return self._rows
            def __iter__(self):
                return iter(self._rows)

        class _FakeConn:
            def execute(self, *args, **kwargs):
                return _Mappings([
                    {"DLRef": 101, "BranchRef": 1, "Code": "1001", "Name": "مشتری الف"},
                    {"DLRef": 101, "BranchRef": 1, "Code": "1001", "Name": "مشتری الف"},
                    {"DLRef": 102, "BranchRef": 1, "Code": "1002", "Name": "مشتری ب"},
                ])
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        class _FakeExec:
            def execution_options(self, **kwargs):
                return _FakeConn()

        class _FakeEngine:
            def connect(self):
                return _FakeExec()

        svc._engine = _FakeEngine()
        fake_overview = {
            "branches": [{
                "branch_id": 1,
                "branch_name": "هیبرید خراسان",
                "debt": {"customer_credit_rial": 500_000},
                "returned_debt_rial": 200_000,
            }]
        }
        fake_positions = {
            101: {"balance_rial": 6_200_000},
            102: {"balance_rial": 3_500_000},
        }
        fake_returned = {101: 200_000}
        fake_months = {
            101: {"1405/08": 1_000_000, "1405/09": 5_000_000},
            102: {"before_1405": 1_500_000, "1405/08": 2_000_000},
        }
        with patch.object(svc, "overview", return_value=fake_overview), \
             patch("app.services.karamad_sales_network_service.ledger_positions", return_value=fake_positions), \
             patch.object(svc, "_open_returned_amounts", return_value=fake_returned), \
             patch.object(svc, "_monthly_debt", return_value=fake_months):
            out = svc._load_monthly_account_balances(include_customers=True)

        rows = out["rows"]
        assert len(rows) == 1
        b = rows[0]
        assert b["branch_id"] == 1
        assert b["credit_rial"] == 500_000
        assert b["credit_months"] == {"before_1405": 500_000.0}
        assert b["months"] == {"before_1405": 1_000_000.0, "1405/08": 3_000_000.0, "1405/09": 5_000_000.0}
        assert [c["code"] for c in b["customers"]] == ["1001", "1002"]
        assert b["customers"][0]["balance_rial"] == 6_000_000.0
        assert b["customers"][0]["returned_rial"] == 200_000.0


if __name__ == "__main__":
    unittest.main()
