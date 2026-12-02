from __future__ import annotations

import sys
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.auth import modules as auth_modules
from app.services import expenses_service
from app.services.expenses_service import EXCLUDED_GL_CODES, ExpensesService


class _FakeResult:
    def __init__(self, rows: list[dict[str, Any]] | None = None, scalar_value: Any = None):
        self._rows = rows or []
        self._scalar = scalar_value

    def mappings(self):
        return self

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def scalar(self):
        if self._scalar is not None:
            return self._scalar
        if self._rows:
            return next(iter(self._rows[0].values()))
        return None


class _FakeConn:
    def __init__(self, handler):
        self._handler = handler
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, stmt, params=None):
        sql = str(stmt)
        p = dict(params or {})
        self.calls.append((sql, p))
        return self._handler(sql, p)


class _FakeEngine:
    def __init__(self, handler):
        self.conn = _FakeConn(handler)

    def connect(self):
        return self.conn


class TestExpensesService(unittest.TestCase):
    def setUp(self):
        with expenses_service._lock:
            expenses_service._cache.clear()

    def tearDown(self):
        with expenses_service._lock:
            expenses_service._cache.clear()

    def test_overview_rollup_shares_and_exclusions(self):
        def handler(sql: str, params: dict[str, Any]):
            if "FROM GNR3.FiscalYear" in sql:
                return _FakeResult([{"id": 7, "title": "1405"}, {"id": 6, "title": "1404"}])
            if "GROUP BY v.FiscalYearRef" in sql:
                return _FakeResult(scalar_value=7)
            if "GROUP BY g.Code, g.Title, s.Code, s.Title" in sql:
                self.assertEqual(set(params["excluded_gls"]), {"7160", "7170", "7180"})
                self.assertEqual(set(params["excluded_vtypes"]), {5, 7})
                self.assertEqual(params["group_code"], "71")
                self.assertEqual(params["fy_id"], 7)
                return _FakeResult([
                    {
                        "gl_code": "7110",
                        "gl_title": "هزینه‌های حقوق و دستمزد",
                        "sl_code": "711001",
                        "sl_title": "حقوق پایه",
                        "debit_rial": 600_000_000,
                        "credit_rial": 0,
                        "net_rial": 600_000_000,
                        "item_count": 10,
                        "last_date": datetime(2026, 11, 20),
                    },
                    {
                        "gl_code": "7110",
                        "gl_title": "هزینه‌های حقوق و دستمزد",
                        "sl_code": "711008",
                        "sl_title": "حق بیمه کارفرما",
                        "debit_rial": 200_000_000,
                        "credit_rial": 50_000_000,
                        "net_rial": 150_000_000,
                        "item_count": 5,
                        "last_date": datetime(2026, 11, 25),
                    },
                    {
                        "gl_code": "7120",
                        "gl_title": "هزینه‌های عملیاتی",
                        "sl_code": "712022",
                        "sl_title": "کارمزد بانکی",
                        "debit_rial": 250_000_000,
                        "credit_rial": 0,
                        "net_rial": 250_000_000,
                        "item_count": 20,
                        "last_date": datetime(2026, 12, 1),
                    },
                ])
            raise AssertionError(f"Unexpected SQL: {sql}")

        res = ExpensesService(engine=_FakeEngine(handler)).overview()
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["fiscal_year_id"], 7)
        self.assertEqual(res["fiscal_year_title"], "1405")
        self.assertEqual(res["excluded_gl_codes"], list(EXCLUDED_GL_CODES))
        self.assertEqual(res["total_net_rial"], 1_000_000_000.0)
        self.assertEqual(res["gl_count"], 2)
        self.assertEqual(res["sl_count"], 3)
        self.assertEqual(res["item_count"], 35)

        gl0, gl1 = res["gls"]
        self.assertEqual(gl0["code"], "7120")
        self.assertEqual(gl0["share_percent"], 25.0)
        self.assertEqual(gl1["code"], "7110")
        self.assertEqual(gl1["net_rial"], 750_000_000.0)
        self.assertEqual(gl1["share_percent"], 75.0)
        self.assertEqual(gl1["sl_count"], 2)
        self.assertEqual(gl1["sls"][0]["code"], "711001")
        self.assertEqual(gl1["sls"][0]["share_of_gl_percent"], 80.0)
        self.assertEqual(gl1["sls"][0]["share_of_total_percent"], 60.0)

    def test_sl_detail_rejects_excluded_gls(self):
        for excluded_gl in ("7160", "7170", "7180"):
            with self.subTest(excluded_gl=excluded_gl):
                def handler(sql: str, params: dict[str, Any], gl=excluded_gl):
                    if "FROM FIN3.SL s" in sql and "WHERE s.Code = :sl_code" in sql:
                        return _FakeResult([
                            {
                                "sl_id": 1,
                                "sl_code": f"{gl}01",
                                "sl_title": "حساب کنارگذاشته",
                                "gl_code": gl,
                                "gl_title": "کل مستثنی",
                                "group_code": "71",
                            }
                        ])
                    raise AssertionError(f"Unexpected SQL: {sql}")

                with self.assertRaisesRegex(ValueError, "کنارگذاشته"):
                    ExpensesService(engine=_FakeEngine(handler)).sl_detail(f"{excluded_gl}01")

    def test_sl_detail_rejects_non_expense_group(self):
        def handler(sql: str, params: dict[str, Any]):
            return _FakeResult([
                {
                    "sl_id": 2,
                    "sl_code": "511002",
                    "sl_title": "حساب پرداختنی",
                    "gl_code": "5110",
                    "gl_title": "بدهی جاری",
                    "group_code": "51",
                }
            ])

        with self.assertRaisesRegex(ValueError, "گروه هزینه‌ها"):
            ExpensesService(engine=_FakeEngine(handler)).sl_detail("511002")

    def test_sl_detail_dl_breakdown_and_pagination(self):
        def handler(sql: str, params: dict[str, Any]):
            if "WHERE s.Code = :sl_code" in sql and "FROM FIN3.SL s" in sql and "JOIN FIN3.GL g" in sql:
                return _FakeResult([
                    {
                        "sl_id": 10,
                        "sl_code": "712022",
                        "sl_title": "هزینه کارمزدهای بانکی",
                        "gl_code": "7120",
                        "gl_title": "هزینه‌های عملیاتی",
                        "group_code": "71",
                    }
                ])
            if "FROM GNR3.FiscalYear" in sql:
                return _FakeResult([{"id": 7, "title": "1405"}])
            if "GROUP BY v.FiscalYearRef" in sql:
                return _FakeResult(scalar_value=7)
            if "SUM(ISNULL(vi.Debit, 0)) AS debit_rial" in sql and "GROUP BY" not in sql:
                return _FakeResult([{"debit_rial": 3000, "credit_rial": 500, "net_rial": 2500, "item_count": 3}])
            if "GROUP BY LTRIM(RTRIM(ISNULL(vi.DLLevel4" in sql:
                return _FakeResult([
                    {"dl_code": "500001", "dl_title": "مرکز تولیدی", "debit_rial": 2000, "credit_rial": 0, "net_rial": 2000, "item_count": 2},
                    {"dl_code": "", "dl_title": "", "debit_rial": 1000, "credit_rial": 500, "net_rial": 500, "item_count": 1},
                ])
            if "SELECT COUNT(*)" in sql:
                return _FakeResult(scalar_value=3)
            if "OFFSET :offset_rows ROWS FETCH NEXT :fetch_rows ROWS ONLY" in sql:
                self.assertEqual(params["fetch_rows"], 3)
                return _FakeResult([
                    {
                        "voucher_item_id": 101,
                        "voucher_number": 501,
                        "voucher_date": datetime(2026, 12, 1),
                        "row_number": 1,
                        "description": "کارمزد حواله",
                        "voucher_description": "",
                        "voucher_type": "دریافت و پرداخت",
                        "dl4_code": "500001",
                        "dl4_title": "مرکز تولیدی",
                        "dl5_code": "",
                        "dl5_title": "",
                        "debit_rial": 1200,
                        "credit_rial": 0,
                        "net_rial": 1200,
                    },
                    {
                        "voucher_item_id": 102,
                        "voucher_number": 500,
                        "voucher_date": datetime(2026, 11, 30),
                        "row_number": 2,
                        "description": "کارمزد پایا",
                        "voucher_description": "",
                        "voucher_type": "دریافت و پرداخت",
                        "dl4_code": "500001",
                        "dl4_title": "مرکز تولیدی",
                        "dl5_code": "",
                        "dl5_title": "",
                        "debit_rial": 800,
                        "credit_rial": 0,
                        "net_rial": 800,
                    },
                    {
                        "voucher_item_id": 103,
                        "voucher_number": 499,
                        "voucher_date": datetime(2026, 11, 29),
                        "row_number": 1,
                        "description": "ردیف سوم برای بررسی has_more",
                        "voucher_description": "",
                        "voucher_type": "عمومی",
                        "dl4_code": "",
                        "dl4_title": "",
                        "dl5_code": "",
                        "dl5_title": "",
                        "debit_rial": 500,
                        "credit_rial": 0,
                        "net_rial": 500,
                    },
                ])
            raise AssertionError(f"Unexpected SQL: {sql}")

        res = ExpensesService(engine=_FakeEngine(handler)).sl_detail("712022", limit=2, offset=0)
        self.assertTrue(res["has_more"])
        self.assertEqual(len(res["items"]), 2)
        self.assertEqual(res["filtered_count"], 3)
        self.assertEqual(res["by_dl"][0]["dl_code"], "500001")
        self.assertEqual(res["by_dl"][1]["dl_title"], "بدون تفصیلی")

    def test_auth_module_registration(self):
        self.assertIn("expenses", auth_modules.MODULES)
        self.assertEqual(auth_modules.MODULES["expenses"]["group"], "finance")
        self.assertIn("expenses", auth_modules.MODULES["expenses"]["views"])
        self.assertTrue(any(prefix == "/api/v1/finance/expenses" for prefix, _ in auth_modules.API_RULES))


if __name__ == "__main__":
    unittest.main()
