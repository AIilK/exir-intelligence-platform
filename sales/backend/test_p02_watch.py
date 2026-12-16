"""Unit tests for P02 Pre-Invoice Shortage & Near-Expiry Watch."""

from datetime import date
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

import p02_source
import p02_watch


def _req():
    return SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        headers={"x-exir-p02-source": "x" * 40},
        scope={},
    )


class ParseBatchExpiryTest(unittest.TestCase):
    def test_parses_gregorian_jalali_pair_and_rejects_typos(self):
        self.assertEqual(p02_watch.parse_batch_expiry("2027/03/15,1405/12/24"), date(2027, 3, 15))
        self.assertEqual(p02_watch.parse_batch_expiry("۲۰۲۶/۱۲/۳۱,۱۴۰۵/۱۰/۱۰"), date(2026, 12, 31))
        self.assertIsNone(p02_watch.parse_batch_expiry("1667/10/20,1046/07/28"))
        self.assertIsNone(p02_watch.parse_batch_expiry("9030/11/11,8409/08/20"))
        self.assertIsNone(p02_watch.parse_batch_expiry(""))


class BuildShortageReportTest(unittest.TestCase):
    def test_detects_multi_order_cumulative_shortage_zero_stock_and_redaction(self):
        d1, d2 = date(2026, 12, 1), date(2026, 12, 12)
        out = p02_watch.build_shortage_report(
            scopes=["k:8"],
            date_from=d1,
            date_to=d2,
            branches={8: "هیبرید البرز"},
            stock_rows=[
                {"branch_ref": 8, "goods_ref": 10, "sellable_qty": 100},  # two orders of 70 each -> 140 > 100!
                {"branch_ref": 8, "goods_ref": 11, "sellable_qty": 0},    # zero stock
                {"branch_ref": 8, "goods_ref": 12, "sellable_qty": 200},  # plenty of stock
            ],
            open_line_rows=[
                {
                    "branch_ref": 8, "order_id": 501, "order_number": "D501", "date": "2026-12-10",
                    "order_total_rial": 90_000_000, "goods_ref": 10, "qty": 70, "reserved_qty": 10,
                    "line_total_rial": 70_000_000, "goods_code": "G10", "goods_name": "شامپو",
                    "brand_name": "برند", "category_name": "گروه", "customer_code": "C1", "customer_name": "مشتری محرمانه",
                },
                {
                    "branch_ref": 8, "order_id": 502, "order_number": "D502", "date": "2026-12-11",
                    "order_total_rial": 70_000_000, "goods_ref": 10, "qty": 70, "reserved_qty": 0,
                    "line_total_rial": 70_000_000, "goods_code": "G10", "goods_name": "شامپو",
                    "brand_name": "برند", "category_name": "گروه", "customer_code": "C2", "customer_name": "مشتری دو",
                },
                {
                    "branch_ref": 8, "order_id": 501, "order_number": "D501", "date": "2026-12-10",
                    "order_total_rial": 90_000_000, "goods_ref": 11, "qty": 20, "reserved_qty": 0,
                    "line_total_rial": 20_000_000, "goods_code": "G11", "goods_name": "ماسک مو",
                    "brand_name": "برند", "category_name": "گروه", "customer_code": "C1", "customer_name": "مشتری محرمانه",
                },
                {
                    "branch_ref": 8, "order_id": 503, "order_number": "D503", "date": "2026-12-11",
                    "order_total_rial": 15_000_000, "goods_ref": 12, "qty": 15, "reserved_qty": 0,
                    "line_total_rial": 15_000_000, "goods_code": "G12", "goods_name": "کرم",
                    "brand_name": "برند", "category_name": "گروه", "customer_code": "C3", "customer_name": "مشتری سه",
                },
            ],
            include_customer=False,
        )
        kpis = out["kpis"]
        self.assertEqual(kpis["open_sku_pairs"], 3)
        self.assertEqual(kpis["shortage_skus"], 2)
        self.assertEqual(kpis["zero_stock_skus"], 1)
        self.assertEqual(kpis["contention_skus"], 1)
        self.assertEqual(kpis["at_risk_orders"], 2)
        self.assertEqual(kpis["reserved_qty_total"], 10.0)
        self.assertTrue(all(o["customer_name"] is None for o in out["at_risk_orders"]))


class BuildExpiryReportTest(unittest.TestCase):
    def test_classifies_expiry_buckets_and_filters_invalid(self):
        today = date(2026, 12, 12)
        out = p02_watch.build_expiry_report(
            batch_rows=[
                {"store_name": "انبار یک محصول", "part_ref": 1, "part_code": "P1", "part_name": "کالا ۱", "batch_number": "B1", "qty": 10, "expiry_raw": "2026/12/01,1405/09/10", "prod_raw": "2024/12/01,1403/09/11"},
                {"store_name": "انبار یک محصول", "part_ref": 2, "part_code": "P2", "part_name": "کالا ۲", "batch_number": "B2", "qty": 20, "expiry_raw": "2027/01/05,1405/10/15", "prod_raw": None},
                {"store_name": "انبار دو محصول", "part_ref": 3, "part_code": "P3", "part_name": "کالا ۳", "batch_number": "B3", "qty": 30, "expiry_raw": "2027/02/20,1405/12/01", "prod_raw": None},
                {"store_name": "انبار دو محصول", "part_ref": 4, "part_code": "P4", "part_name": "کالا ۴", "batch_number": "B4", "qty": 40, "expiry_raw": "2028/05/01,1407/02/11", "prod_raw": None},
                {"store_name": "انبار دو محصول", "part_ref": 5, "part_code": "P5", "part_name": "کالا ۵", "batch_number": "B5", "qty": 50, "expiry_raw": "9030/11/11,8409/08/20", "prod_raw": None},
            ],
            today=today,
            horizon_days=180,
        )
        s = out["summary"]
        self.assertEqual(s["expired"], 1)
        self.assertEqual(s["expiring_30d"], 1)
        self.assertEqual(s["expiring_90d"], 1)
        self.assertEqual(s["healthy"], 1)
        self.assertEqual(s["invalid_date_batches"], 1)
        self.assertEqual([item["bucket"] for item in out["items"]], ["expired", "expiring_30d", "expiring_90d"])


class StockWatchSourceRouteTest(unittest.TestCase):
    def test_route_guards_and_controlled_exclusion(self):
        client = TestClient(p02_source.app)
        with patch.dict("os.environ", {"P02_SOURCE_ENABLED": "1", "P02_KARAMAD_ENABLED": "1", "P02_SOURCE_SCOPES": "k:8", "P02_SOURCE_TOKEN": "x" * 40}):
            r = client.get(
                "/api/internal/p02/stock-watch?scopes=k:8&date_from=2026-12-01&date_to=2026-12-10",
                headers={"x-exir-p02-source": "x" * 40},
            )
            self.assertEqual(r.status_code, 404)
            with self.assertRaises(HTTPException) as ctx:
                p02_source.stock_watch(_req(), scopes="k:8", date_from=date(2026, 11, 1), date_to=date(2026, 12, 12))
            self.assertEqual(ctx.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
