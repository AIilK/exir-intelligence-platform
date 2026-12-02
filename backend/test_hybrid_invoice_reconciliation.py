from __future__ import annotations

from datetime import date
from io import BytesIO
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.api.v1.finance_dashboard import _normalize_reconciliation_date
from app.services.hybrid_invoice_reconciliation_service import (
    HybridInvoiceReconciliationService,
    _clean_inv_no,
    _inv_match_key,
)


def _sample_data():
    return {
        "rk_prods": {
            "1001": "شیر پاک",
            "1002": "ماست پاک",
        },
        "rk_sales": [
            {
                "InvoiceID": 1,
                "InvNo": "004512",
                "Date": date(2026, 3, 25),
                "CustCode": "C1",
                "CustName": "هیبرید اصفهان - پادینا",
                "ProductCode": "1001",
                "ProductName": "شیر پاک",
                "Qty": 10,
                "Gross": 100000,
                "Discount": 0,
                "Vat": 9000,
                "Net": 109000,
            },
            {
                "InvoiceID": 2,
                "InvNo": "4513",
                "Date": date(2026, 3, 26),
                "CustCode": "C1",
                "CustName": "هیبرید اصفهان - پادینا",
                "ProductCode": "1002",
                "ProductName": "ماست پاک",
                "Qty": 8,
                "Gross": 80000,
                "Discount": 0,
                "Vat": 7200,
                "Net": 87200,
            },
            {
                "InvoiceID": 3,
                "InvNo": "4514",
                "Date": date(2026, 3, 27),
                "CustCode": "C1",
                "CustName": "هیبرید اصفهان - پادینا",
                "ProductCode": "1001",
                "ProductName": "شیر پاک",
                "Qty": 5,
                "Gross": 50000,
                "Discount": 0,
                "Vat": 4500,
                "Net": 54500,
            },
        ],
        "rk_returns": [],
        "kd_goods": {
            "1001": {"name": "شیر پاک", "unity": 12, "supplier_code": "1001"},
            "1002": {"name": "ماست پاک", "unity": 6, "supplier_code": "1002"},
        },
        "kd_purchases": [
            {
                "ID": 101,
                "FactorCode": 7001,
                "DateE": date(2026, 3, 25),
                "BranchCode": 5,
                "BranchName": "هیبرید اصفهان",
                "SupplierName": "کارخانه",
                "BrandName": "پاک",
                "Description": "خرید عادی",
                "SupplierFactorNo": "۴۵۱۲",
                "GoodsCode": "1001",
                "GoodsName": "شیر پاک",
                "Unity": 12,
                "MasterT": 0,
                "SlaveT": 10,
                "Qty": 10,
                "UnitPrice": 10000,
                "Gross": 100000,
                "Discount": 0,
                "Vat": 9000,
                "Net": 109000,
            },
            {
                "ID": 102,
                "FactorCode": 7002,
                "DateE": date(2026, 3, 26),
                "BranchCode": 5,
                "BranchName": "هیبرید اصفهان",
                "SupplierName": "کارخانه",
                "BrandName": "پاک",
                "Description": "اشانتیون",
                "SupplierFactorNo": "4513",
                "GoodsCode": "1002",
                "GoodsName": "ماست پاک",
                "Unity": 6,
                "MasterT": 1,
                "SlaveT": 0,
                "Qty": 6,
                "UnitPrice": 0,
                "Gross": 0,
                "Discount": 0,
                "Vat": 0,
                "Net": 0,
            },
            {
                "ID": 103,
                "FactorCode": 7003,
                "DateE": date(2026, 3, 28),
                "BranchCode": 5,
                "BranchName": "هیبرید اصفهان",
                "SupplierName": "کارخانه",
                "BrandName": "پاک",
                "Description": "خرید بدون فروش",
                "SupplierFactorNo": "9999",
                "GoodsCode": "1001",
                "GoodsName": "شیر پاک",
                "Unity": 12,
                "MasterT": 0,
                "SlaveT": 2,
                "Qty": 2,
                "UnitPrice": 10000,
                "Gross": 20000,
                "Discount": 0,
                "Vat": 1800,
                "Net": 21800,
            },
            {
                "ID": 104,
                "FactorCode": 7004,
                "DateE": date(2026, 3, 28),
                "BranchCode": 5,
                "BranchName": "هیبرید اصفهان",
                "SupplierName": "کارخانه",
                "BrandName": "پاک",
                "Description": "بدون شماره مرجع",
                "SupplierFactorNo": None,
                "GoodsCode": "1001",
                "GoodsName": "شیر پاک",
                "Unity": 12,
                "MasterT": 0,
                "SlaveT": 1,
                "Qty": 1,
                "UnitPrice": 10000,
                "Gross": 10000,
                "Discount": 0,
                "Vat": 900,
                "Net": 10900,
            },
        ],
        "kd_returns": [],
    }


class TestHybridInvoiceReconciliation(unittest.TestCase):
    def _make_service(self):
        svc = HybridInvoiceReconciliationService()
        svc._clear_cache()
        return svc

    def test_inv_no_normalization(self):
        self.assertEqual(_clean_inv_no("  ۰۴۵۱۲.۰ "), "04512")
        self.assertEqual(_clean_inv_no("٠١٢٣"), "0123")
        self.assertEqual(_clean_inv_no(None), "")
        self.assertEqual(_inv_match_key("004512"), "4512")
        self.assertEqual(_inv_match_key("۴۵۱۲"), "4512")
        self.assertEqual(_inv_match_key(" ab-12 "), "AB-12")

    def test_report_exposes_join_invoice_numbers(self):
        svc = self._make_service()
        with patch.object(svc, "_fetch_data", return_value=_sample_data()), patch.object(
            svc, "_load_saved_custom_mapping", return_value={}
        ):
            rep = svc.report(from_date="2026-03-21", refresh=True)

        self.assertEqual(rep["summary"]["invoice_total_count"], 5)
        self.assertEqual(rep["summary"]["invoice_matched_count"], 2)

        by_join = {x["join_inv_no"] or f"kd:{x['kd_factor_codes']}": x for x in rep["invoice_matches"]}
        self.assertEqual(by_join["004512"]["join_status"], "تطبیق کامل")
        self.assertEqual(by_join["004512"]["kd_supplier_factor_no"], "4512")
        self.assertEqual(by_join["004512"]["kd_factor_codes"], "7001")

        self.assertEqual(by_join["4513"]["join_status"], "متصل با اختلاف تعداد")
        self.assertEqual(by_join["4513"]["qty_diff"], -2.0)

        self.assertEqual(by_join["4514"]["join_status"], "فقط در راهکاران")
        self.assertEqual(by_join["9999"]["join_status"], "فقط در کارآمد (بدون تطبیق)")
        self.assertEqual(by_join["kd:7004"]["join_status"], "بدون شماره مرجع در کارآمد")

        disc_by_code = {d["canon_code"]: d for d in rep["discrepancies"]}
        self.assertIn("4512", disc_by_code["1001"]["matched_inv_nos"])
        self.assertIn("4513", disc_by_code["1002"]["matched_inv_nos"])

        zp = rep["zero_price_rows"]
        self.assertEqual(len(zp), 1)
        self.assertEqual(zp[0]["supplier_factor_no"], "4513")
        self.assertEqual(zp[0]["rk_matched_inv_no"], "4513")

    def test_sku_detail_cross_matches_invoices(self):
        svc = self._make_service()
        with patch.object(svc, "_fetch_data", return_value=_sample_data()), patch.object(
            svc, "_load_saved_custom_mapping", return_value={}
        ):
            detail = svc.sku_detail(region="اصفهان", code="1001", from_date="2026-03-21")

        rk_by_no = {x["inv_no"]: x for x in detail["rahkaran_invoices"]}
        self.assertTrue(rk_by_no["004512"]["join_matched"])
        self.assertEqual(rk_by_no["004512"]["matched_kd_factors"], [7001])
        self.assertFalse(rk_by_no["4514"]["join_matched"])
        self.assertEqual(rk_by_no["4514"]["matched_kd_factors"], [])

        kd_by_fc = {x["factor_code"]: x for x in detail["karamad_invoices"]}
        self.assertEqual(kd_by_fc[7001]["supplier_factor_no"], "4512")
        self.assertEqual(kd_by_fc[7001]["matched_rk_inv_no"], "004512")
        self.assertTrue(kd_by_fc[7001]["join_matched"])
        self.assertFalse(kd_by_fc[7003]["join_matched"])
        self.assertEqual(kd_by_fc[7004]["supplier_factor_no"], "")
        self.assertFalse(kd_by_fc[7004]["join_matched"])

    def test_workbook_contains_join_sheet_and_columns(self):
        svc = self._make_service()
        with patch.object(svc, "_fetch_data", return_value=_sample_data()), patch.object(
            svc, "_load_saved_custom_mapping", return_value={}
        ):
            raw = svc.workbook(from_date="2026-03-21")
        wb = load_workbook(BytesIO(raw.getvalue()))
        self.assertIn("تطبیق فاکتورها (Join)", wb.sheetnames)
        join_ws = wb["تطبیق فاکتورها (Join)"]
        headers = [c.value for c in join_ws[1]]
        self.assertIn("شماره فاکتور مبنای Join", headers)
        self.assertIn("شماره فاکتور فروش در کارآمد", headers)

        disc_ws = wb["مغایرت کالایی"]
        disc_headers = [c.value for c in disc_ws[1]]
        self.assertIn("شماره فاکتور مرجع (Join)", disc_headers)

        zp_ws = wb["ردیف‌های فی صفر کارآمد"]
        zp_headers = [c.value for c in zp_ws[1]]
        self.assertIn("شماره فاکتور فروش (مرجع)", zp_headers)

    def test_normalize_reconciliation_date_accepts_jalali_and_iso(self):
        self.assertEqual(_normalize_reconciliation_date("1405/01/01"), "2026-03-21")
        self.assertEqual(_normalize_reconciliation_date("۱۴۰۵/۰۱/۰۵"), "2026-03-25")
        self.assertEqual(_normalize_reconciliation_date("2026-03-21"), "2026-03-21")
        self.assertEqual(_normalize_reconciliation_date("", default="2026-03-21"), "2026-03-21")
        self.assertIsNone(_normalize_reconciliation_date(None, default=None))
        with self.assertRaises(HTTPException) as ctx:
            _normalize_reconciliation_date("not-a-date")
        self.assertEqual(ctx.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
