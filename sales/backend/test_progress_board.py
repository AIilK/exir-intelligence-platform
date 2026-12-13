import unittest

import pandas as pd

import progress_board as PB


class ProgressBoardNominalDiscountTest(unittest.TestCase):
    def test_nominal_discount_rates_unwraps_waterfall_discounts(self):
        promo, cash, mgmt = PB._nominal_discount_rates(100.0, 10.0, 18.0, 3.6)
        self.assertAlmostEqual(promo, 0.10)
        self.assertAlmostEqual(cash, 0.20)
        self.assertAlmostEqual(mgmt, 0.05)

    def test_nominal_discount_rates_handles_zero_and_exhausted_remainders(self):
        self.assertEqual(PB._nominal_discount_rates(0.0, 0.0, 0.0, 0.0), (None, None, None))
        promo, cash, mgmt = PB._nominal_discount_rates(100.0, 100.0, 0.0, 0.0)
        self.assertAlmostEqual(promo, 1.0)
        self.assertIsNone(cash)
        self.assertIsNone(mgmt)

    def test_karamad_quality_metrics_reports_nominal_rates(self):
        df = pd.DataFrame([
            {
                "is_return": False, "inv_id": "1", "gross": 1000.0, "net": 684.0,
                "vol_disc": 100.0, "cash_disc": 180.0, "mgmt_disc": 36.0, "qty": 10.0,
            },
            {
                "is_return": True, "inv_id": "2", "gross": -100.0, "net": -68.4,
                "vol_disc": -10.0, "cash_disc": -18.0, "mgmt_disc": -3.6, "qty": -1.0,
            },
        ])
        m = PB._karamad_quality_metrics(df)
        self.assertAlmostEqual(m["promo_pct"], 0.10)
        self.assertAlmostEqual(m["cash_pct"], 0.20)
        self.assertAlmostEqual(m["mgmt_pct"], 0.05)

    def test_rahkaran_board_page_reports_nominal_rates_on_rows_and_summary(self):
        snap = {
            "today": "1405/09/21",
            "customers": pd.DataFrame([
                {"code": "810074", "name": "فهیمی", "short": "فهیمی", "province": "فارس", "brand": "پادینا"},
            ]),
            "lines": pd.DataFrame([
                {
                    "kind": "S", "code": "810074", "date": "1405/09/18", "inv": "46347",
                    "product_code": "1100101001", "qty": 10.0,
                    "gross": 1000.0, "net": 684.0, "cash": 180.0, "mgmt": 36.0, "tax": 0.0,
                },
            ]),
        }
        page = PB._rahkaran_board_page(snap, "b2b", "1405/09", "نمایندگان B2B")
        row = page["rows"][0]
        self.assertAlmostEqual(row["promo_pct"], 0.10)
        self.assertAlmostEqual(row["cash_pct"], 0.20)
        self.assertAlmostEqual(row["mgmt_pct"], 0.05)
        self.assertAlmostEqual(page["summary"]["promo_pct"], 0.10)
        self.assertAlmostEqual(page["summary"]["cash_pct"], 0.20)
        self.assertAlmostEqual(page["summary"]["mgmt_pct"], 0.05)
