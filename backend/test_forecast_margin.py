"""Unit tests for Production Forecast unit COGS, selling price, margin %, and negative-margin alarms."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.api.v1 import production_forecast as pf_api  # noqa: E402
from app.services import production_forecast as pf_service  # noqa: E402


class ForecastMarginTests(unittest.TestCase):
    def test_enrich_product_economics_positive_and_weighted(self):
        row = {"code": "1001", "hybrid_3m": 300.0, "b2b_3m": 100.0, "unit_price_toman": 50_000.0}
        econ = {
            "cogs_unit_rial": 400_000.0,  # 40,000 Toman
            "cogs_source": "bom",
            "cogs_is_stale": False,
            "cogs_stale_components": 0,
            "cogs_total_components": 4,
            "cogs_oldest_invoice_jalali": "1405/08/10",
            "cogs_max_age_days": 20,
            "b2b_price_rial": 800_000.0,  # 80,000 Toman
            "hybrid_price_rial": 1_200_000.0,  # 120,000 Toman
            "is_promotional_price": False,
        }
        res = pf_service.enrich_product_economics(row, econ)
        # Weighted sell = (1200000*300 + 800000*100) / 400 = 1,100,000 Rial = 110,000 Toman
        self.assertEqual(res["cogs_unit_toman"], 40_000)
        self.assertEqual(res["sell_price_toman"], 110_000)
        self.assertEqual(res["sell_price_source"], "weighted")
        self.assertEqual(res["unit_profit_toman"], 70_000)
        self.assertEqual(res["margin_pct"], 63.6)
        self.assertEqual(res["b2b_margin_pct"], 50.0)
        self.assertEqual(res["hybrid_margin_pct"], 66.7)
        self.assertFalse(res["negative_margin"])
        self.assertFalse(res["channel_negative"])
        self.assertEqual(res["margin_alarm"], "ok")

    def test_enrich_product_economics_negative_margin(self):
        row = {"code": "1002", "hybrid_3m": 50.0, "b2b_3m": 50.0}
        econ = {
            "cogs_unit_rial": 1_500_000.0,  # 150,000 Toman
            "cogs_source": "bom",
            "b2b_price_rial": 1_000_000.0,  # 100,000 Toman
            "hybrid_price_rial": 1_000_000.0,
            "is_promotional_price": False,
        }
        res = pf_service.enrich_product_economics(row, econ)
        self.assertEqual(res["cogs_unit_toman"], 150_000)
        self.assertEqual(res["sell_price_toman"], 100_000)
        self.assertEqual(res["unit_profit_toman"], -50_000)
        self.assertEqual(res["margin_pct"], -50.0)
        self.assertTrue(res["negative_margin"])
        self.assertEqual(res["margin_alarm"], "negative")

    def test_enrich_product_economics_channel_negative(self):
        row = {"code": "1003", "hybrid_3m": 900.0, "b2b_3m": 100.0}
        econ = {
            "cogs_unit_rial": 1_000_000.0,  # 100,000 Toman
            "cogs_source": "bom",
            "b2b_price_rial": 900_000.0,  # 90,000 Toman -> -11.1%
            "hybrid_price_rial": 1_500_000.0,  # 150,000 Toman -> +33.3%
            "is_promotional_price": False,
        }
        res = pf_service.enrich_product_economics(row, econ)
        self.assertGreater(res["margin_pct"], 0)
        self.assertFalse(res["negative_margin"])
        self.assertTrue(res["channel_negative"])
        self.assertEqual(res["margin_alarm"], "channel_negative")

    def test_promotional_one_rial_price_excluded(self):
        row = {"code": "1004", "hybrid_3m": 100.0, "b2b_3m": 0.0, "unit_price_toman": 0.1}
        econ = {
            "cogs_unit_rial": 15_000_000.0,
            "cogs_source": "bom",
            "b2b_price_rial": None,
            "hybrid_price_rial": None,
            "is_promotional_price": True,
        }
        res = pf_service.enrich_product_economics(row, econ)
        self.assertIsNone(res["sell_price_toman"])
        self.assertIsNone(res["margin_pct"])
        self.assertFalse(res["negative_margin"])
        self.assertEqual(res["margin_alarm"], "unknown")

    def test_missing_cogs_and_price(self):
        res = pf_service.enrich_product_economics({"code": "1005"}, None)
        self.assertIsNone(res["cogs_unit_toman"])
        self.assertIsNone(res["sell_price_toman"])
        self.assertIsNone(res["margin_pct"])
        self.assertEqual(res["margin_alarm"], "unknown")

    def test_filtered_products_negative_margin_and_sort(self):
        fake_plan = {
            "overview": {
                "months": ["1405/09", "1405/10", "1405/11", "1405/12"],
                "closed_month": "1405/08",
                "seasonality": {"hybrid": [1.0] * 12, "b2b": [1.0] * 12},
                "totals": {},
            },
            "products": [
                {
                    "code": "A", "name": "کالای سودآور", "brand": "B1", "category": "C1",
                    "has_forecast": True, "scope_excluded": False,
                    "hybrid_3m": 100.0, "b2b_3m": 100.0, "demand_3m": 200.0, "safety": 20.0, "safety_3": 20.0,
                    "factory_stock_1_4": 10.0, "branch_stock": 0.0,
                    "hybrid_1405/09": 25.0, "b2b_1405/09": 25.0,
                    "hybrid_1405/10": 25.0, "b2b_1405/10": 25.0,
                    "hybrid_1405/11": 25.0, "b2b_1405/11": 25.0,
                    "hybrid_1405/12": 25.0, "b2b_1405/12": 25.0,
                },
                {
                    "code": "B", "name": "کالای زیان‌ده شدید", "brand": "B1", "category": "C1",
                    "has_forecast": True, "scope_excluded": False,
                    "hybrid_3m": 100.0, "b2b_3m": 100.0, "demand_3m": 200.0, "safety": 20.0, "safety_3": 20.0,
                    "factory_stock_1_4": 10.0, "branch_stock": 0.0,
                    "hybrid_1405/09": 25.0, "b2b_1405/09": 25.0,
                    "hybrid_1405/10": 25.0, "b2b_1405/10": 25.0,
                    "hybrid_1405/11": 25.0, "b2b_1405/11": 25.0,
                    "hybrid_1405/12": 25.0, "b2b_1405/12": 25.0,
                },
                {
                    "code": "C", "name": "کالای زیان‌ده ملایم", "brand": "B1", "category": "C1",
                    "has_forecast": True, "scope_excluded": False,
                    "hybrid_3m": 100.0, "b2b_3m": 100.0, "demand_3m": 200.0, "safety": 20.0, "safety_3": 20.0,
                    "factory_stock_1_4": 10.0, "branch_stock": 0.0,
                    "hybrid_1405/09": 25.0, "b2b_1405/09": 25.0,
                    "hybrid_1405/10": 25.0, "b2b_1405/10": 25.0,
                    "hybrid_1405/11": 25.0, "b2b_1405/11": 25.0,
                    "hybrid_1405/12": 25.0, "b2b_1405/12": 25.0,
                },
            ],
        }
        fake_econ = {
            "A": {"cogs_unit_rial": 500_000.0, "b2b_price_rial": 1_000_000.0, "hybrid_price_rial": 1_000_000.0},
            "B": {"cogs_unit_rial": 2_000_000.0, "b2b_price_rial": 1_000_000.0, "hybrid_price_rial": 1_000_000.0},
            "C": {"cogs_unit_rial": 1_100_000.0, "b2b_price_rial": 1_000_000.0, "hybrid_price_rial": 1_000_000.0},
        }
        with patch.object(pf_api, "data", return_value=fake_plan), patch.object(
            pf_service, "sku_unit_economics", return_value=fake_econ
        ):
            _, neg_rows, summary = pf_api._filtered_products("negative_margin", 4, "", scope="18m", sort="margin_asc")
        self.assertEqual([r["code"] for r in neg_rows], ["B", "C"])
        self.assertEqual(summary["negative_margin_skus"], 2)
        self.assertEqual(neg_rows[0]["margin_pct"], -100.0)
        self.assertEqual(neg_rows[1]["margin_pct"], -10.0)


if __name__ == "__main__":
    unittest.main()
