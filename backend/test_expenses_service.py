from __future__ import annotations

import sys
import unittest
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.auth import modules as auth_modules
from app.services import expenses_service
from app.services.expenses_service import (
    EXCLUDED_GL_CODES,
    KARAMAD_EXCLUDED_VOUCHER_KINDS,
    KARAMAD_EXPENSE_GROUP_CODE,
    ExpensesService,
)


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
        self.options: dict[str, Any] = {}

    def execution_options(self, **kwargs):
        self.options.update(kwargs)
        return self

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

    def test_karamad_overview_posted_and_temp(self):
        def karamad_handler(sql: str, params: dict[str, Any]):
            if "FROM dbo.tblFiscalYear" in sql:
                return _FakeResult([
                    {
                        "id": 10,
                        "title": "1405",
                        "DateStart": date(2026, 3, 21),
                        "DateEnd": date(2027, 3, 20),
                    },
                    {
                        "id": 9,
                        "title": "1404",
                        "DateStart": date(2025, 3, 21),
                        "DateEnd": date(2026, 3, 20),
                    },
                ])
            if "FROM dbo.tblVoucherLinesTemp" in sql and "GROUP BY g.Code, g.Name, s.Code, s.Name" in sql:
                self.assertEqual(params["group_code"], KARAMAD_EXPENSE_GROUP_CODE)
                self.assertEqual(set(params["excluded_vkinds"]), set(KARAMAD_EXCLUDED_VOUCHER_KINDS))
                self.assertEqual(params["fy_id"], 10)
                return _FakeResult([
                    {
                        "gl_code": "81",
                        "gl_title": "هزینه های حقوق و دستمزد",
                        "sl_code": "8138",
                        "sl_title": "هزینه پورسانت",
                        "debit_rial": Decimal("475957269490"),
                        "credit_rial": Decimal("1290766676"),
                        "net_rial": Decimal("474666502814"),
                        "item_count": 120,
                        "last_date": date(2026, 12, 5),
                    },
                    {
                        "gl_code": "83",
                        "gl_title": "هزینه های اداری وتشکیلاتی",
                        "sl_code": "8315",
                        "sl_title": "هزینه های عمومی و اداری",
                        "debit_rial": Decimal("30705038091"),
                        "credit_rial": Decimal("492000000"),
                        "net_rial": Decimal("30213038091"),
                        "item_count": 40,
                        "last_date": date(2026, 12, 4),
                    },
                ])
            raise AssertionError(f"Unexpected Karamad SQL: {sql}")

        k_engine = _FakeEngine(karamad_handler)
        res = ExpensesService(karamad_engine=k_engine).overview(source="karamad")
        self.assertEqual(k_engine.conn.options.get("isolation_level"), "READ UNCOMMITTED")
        self.assertEqual(res["source"], "karamad")
        self.assertEqual(res["fiscal_year_id"], 10)
        self.assertEqual(res["fiscal_year_title"], "1405")
        self.assertEqual(res["gl_count"], 2)
        self.assertEqual(res["sl_count"], 2)
        self.assertEqual(res["item_count"], 160)
        self.assertEqual(res["total_net_rial"], 504_879_540_905.0)
        self.assertEqual(res["gls"][0]["source"], "karamad")
        self.assertEqual(res["gls"][0]["sls"][0]["source"], "karamad")

    def test_combined_overview_matches_fiscal_year_and_handles_missing_year(self):
        def rahkaran_handler(sql: str, params: dict[str, Any]):
            if "FROM GNR3.FiscalYear" in sql:
                return _FakeResult([{"id": 7, "title": "1405"}, {"id": 6, "title": "1404"}])
            if "GROUP BY v.FiscalYearRef" in sql:
                return _FakeResult(scalar_value=7)
            if "GROUP BY g.Code, g.Title, s.Code, s.Title" in sql:
                return _FakeResult([
                    {
                        "gl_code": "7120",
                        "gl_title": "هزینه‌های عملیاتی",
                        "sl_code": "712022",
                        "sl_title": "کارمزد بانکی",
                        "debit_rial": 600_000_000,
                        "credit_rial": 0,
                        "net_rial": 600_000_000,
                        "item_count": 10,
                        "last_date": datetime(2026, 12, 1),
                    }
                ])
            raise AssertionError(f"Unexpected Rahkaran SQL: {sql}")

        def karamad_handler(sql: str, params: dict[str, Any]):
            if "FROM dbo.tblFiscalYear" in sql:
                return _FakeResult([
                    {"id": 10, "title": "1405", "DateStart": date(2026, 3, 21), "DateEnd": date(2027, 3, 20)},
                    {"id": 4, "title": "1399", "DateStart": date(2020, 3, 20), "DateEnd": date(2021, 3, 20)},
                ])
            if "FROM dbo.tblVoucherLinesTemp" in sql:
                if params["fy_id"] == 10:
                    return _FakeResult([
                        {
                            "gl_code": "81",
                            "gl_title": "هزینه های حقوق و دستمزد",
                            "sl_code": "8111",
                            "sl_title": "حقوق پایه",
                            "debit_rial": 400_000_000,
                            "credit_rial": 0,
                            "net_rial": 400_000_000,
                            "item_count": 5,
                            "last_date": date(2026, 12, 2),
                        }
                    ])
                if params["fy_id"] == 4:
                    return _FakeResult([
                        {
                            "gl_code": "83",
                            "gl_title": "هزینه اداری",
                            "sl_code": "8315",
                            "sl_title": "عمومی",
                            "debit_rial": 100_000_000,
                            "credit_rial": 0,
                            "net_rial": 100_000_000,
                            "item_count": 2,
                            "last_date": date(2021, 1, 10),
                        }
                    ])
            raise AssertionError(f"Unexpected Karamad SQL: {sql}")

        svc = ExpensesService(
            engine=_FakeEngine(rahkaran_handler),
            karamad_engine=_FakeEngine(karamad_handler),
        )
        res = svc.overview(source="all")
        self.assertEqual(res["source"], "all")
        self.assertEqual(res["fiscal_year_title"], "1405")
        self.assertEqual([fy["title"] for fy in res["fiscal_years"]], ["1405", "1404", "1399"])
        self.assertEqual(res["total_net_rial"], 1_000_000_000.0)
        self.assertEqual(res["gl_count"], 2)
        self.assertEqual(res["sl_count"], 2)
        self.assertEqual(res["item_count"], 15)
        self.assertEqual(res["gls"][0]["share_percent"], 60.0)
        self.assertEqual(res["gls"][1]["share_percent"], 40.0)
        self.assertEqual(res["gls"][1]["sls"][0]["share_of_total_percent"], 40.0)
        self.assertEqual(res["source_breakdown"]["rahkaran"]["net_rial"], 600_000_000.0)
        self.assertEqual(res["source_breakdown"]["rahkaran"]["share_percent"], 60.0)
        self.assertEqual(res["source_breakdown"]["karamad"]["net_rial"], 400_000_000.0)
        self.assertEqual(res["source_breakdown"]["karamad"]["share_percent"], 40.0)

        # Year 1399 exists only in Karamad: Rahkaran cleanly contributes 0
        res_1399 = svc.overview(source="all", fiscal_year="1399")
        self.assertEqual(res_1399["fiscal_year_title"], "1399")
        self.assertEqual(res_1399["total_net_rial"], 100_000_000.0)
        self.assertEqual(res_1399["source_breakdown"]["rahkaran"]["net_rial"], 0.0)
        self.assertEqual(res_1399["source_breakdown"]["karamad"]["net_rial"], 100_000_000.0)

    def test_karamad_sl_detail_and_validation(self):
        def karamad_handler(sql: str, params: dict[str, Any]):
            if "FROM dbo.tblSL s" in sql and "WHERE CAST(s.Code AS NVARCHAR(50)) = :sl_code" in sql:
                if params["sl_code"] == "9999":
                    return _FakeResult([
                        {
                            "sl_id": 1,
                            "sl_code": "9999",
                            "sl_title": "غيرهزینه",
                            "gl_code": "61",
                            "gl_title": "فروش",
                            "group_code": 6,
                        }
                    ])
                return _FakeResult([
                    {
                        "sl_id": 331,
                        "sl_code": "8138",
                        "sl_title": "هزینه پورسانت",
                        "gl_code": "81",
                        "gl_title": "هزینه های حقوق و دستمزد",
                        "group_code": 8,
                    }
                ])
            if "FROM dbo.tblFiscalYear" in sql:
                return _FakeResult([
                    {"id": 10, "title": "1405", "DateStart": date(2026, 3, 21), "DateEnd": date(2027, 3, 20)}
                ])
            if "SUM(l.debit_rial) AS debit_rial" in sql and "GROUP BY" not in sql:
                return _FakeResult([{"debit_rial": 5000, "credit_rial": 1000, "net_rial": 4000, "item_count": 2}])
            if "GROUP BY CASE WHEN l.dl1_ref" in sql:
                return _FakeResult([
                    {"dl_code": Decimal("118013"), "dl_title": "هیبرید اصفهان", "debit_rial": 5000, "credit_rial": 1000, "net_rial": 4000, "item_count": 2}
                ])
            if "SELECT COUNT(*)" in sql:
                return _FakeResult(scalar_value=2)
            if "OFFSET :offset_rows ROWS FETCH NEXT :fetch_rows ROWS ONLY" in sql:
                return _FakeResult([
                    {
                        "voucher_item_id": -10,
                        "voucher_number": "موقت",
                        "voucher_date": date(2026, 12, 6),
                        "row_number": 0,
                        "description": "پورسانت موقت",
                        "voucher_description": "",
                        "voucher_type": "وجه پرداختی (موقت)",
                        "dl4_code": Decimal("118013"),
                        "dl4_title": "هیبرید اصفهان",
                        "dl5_code": "",
                        "dl5_title": "",
                        "debit_rial": 5000,
                        "credit_rial": 1000,
                        "net_rial": 4000,
                    }
                ])
            raise AssertionError(f"Unexpected Karamad SQL: {sql}")

        svc = ExpensesService(karamad_engine=_FakeEngine(karamad_handler))
        with self.assertRaisesRegex(ValueError, "گروه هزینه‌های کارآمد"):
            svc.sl_detail("9999", source="karamad")

        with self.assertRaisesRegex(ValueError, "منبع هزینه نامعتبر"):
            svc.overview(source="unknown")

        detail = svc.sl_detail("8138", source="karamad", fiscal_year="1405")
        self.assertEqual(detail["source"], "karamad")
        self.assertEqual(detail["fiscal_year_id"], 10)
        self.assertEqual(detail["by_dl"][0]["dl_code"], "118013")
        self.assertEqual(detail["items"][0]["voucher_number"], "موقت")
        self.assertEqual(detail["items"][0]["dl4_code"], "118013")

    def test_combined_overview_consolidates_matching_gls(self):
        def rahkaran_handler(sql: str, params: dict[str, Any]):
            if "FROM GNR3.FiscalYear" in sql:
                return _FakeResult([{"id": 7, "title": "1405"}])
            if "GROUP BY v.FiscalYearRef" in sql:
                return _FakeResult(scalar_value=7)
            if "GROUP BY g.Code, g.Title, s.Code, s.Title" in sql:
                return _FakeResult([
                    {
                        "gl_code": "7110",
                        "gl_title": "هزینه‌های حقوق و دستمزد",
                        "sl_code": "711001",
                        "sl_title": "حقوق پایه راهکاران",
                        "debit_rial": 600_000_000,
                        "credit_rial": 0,
                        "net_rial": 600_000_000,
                        "item_count": 8,
                        "last_date": datetime(2026, 12, 1),
                    }
                ])
            raise AssertionError(f"Unexpected Rahkaran SQL: {sql}")

        def karamad_handler(sql: str, params: dict[str, Any]):
            if "FROM dbo.tblFiscalYear" in sql:
                return _FakeResult([
                    {"id": 10, "title": "1405", "DateStart": date(2026, 3, 21), "DateEnd": date(2027, 3, 20)},
                ])
            if "FROM dbo.tblVoucherLinesTemp" in sql:
                return _FakeResult([
                    {
                        "gl_code": "81",
                        "gl_title": "هزینه های حقوق و دستمزد",
                        "sl_code": "8138",
                        "sl_title": "هزینه پورسانت کارآمد",
                        "debit_rial": 400_000_000,
                        "credit_rial": 0,
                        "net_rial": 400_000_000,
                        "item_count": 4,
                        "last_date": date(2026, 12, 3),
                    }
                ])
            raise AssertionError(f"Unexpected Karamad SQL: {sql}")

        svc = ExpensesService(
            engine=_FakeEngine(rahkaran_handler),
            karamad_engine=_FakeEngine(karamad_handler),
        )
        res = svc.overview(source="all")
        self.assertEqual(res["gl_count"], 1)
        self.assertEqual(res["sl_count"], 2)
        self.assertEqual(res["total_net_rial"], 1_000_000_000.0)

        gl = res["gls"][0]
        self.assertTrue(gl["is_consolidated"])
        self.assertEqual(gl["source"], "all")
        self.assertEqual(gl["source_label"], "تجمیعی")
        self.assertEqual(gl["code"], "7110 / 81")
        self.assertEqual(gl["net_rial"], 1_000_000_000.0)
        self.assertEqual(gl["share_percent"], 100.0)
        self.assertEqual(gl["source_totals"]["rahkaran_net_rial"], 600_000_000.0)
        self.assertEqual(gl["source_totals"]["karamad_net_rial"], 400_000_000.0)
        self.assertEqual([s["source"] for s in gl["sls"]], ["rahkaran", "karamad"])

    def test_sales_analysis_1405_and_1404(self):
        def rahkaran_handler(sql: str, params: dict[str, Any]):
            if "FROM GNR3.FiscalYear" in sql:
                return _FakeResult([{"id": 7, "title": "1405"}, {"id": 6, "title": "1404"}])
            if "GROUP BY g.Code, g.Title, s.Code, s.Title" in sql:
                if params["fy_id"] == 7:
                    return _FakeResult([
                        {
                            "gl_code": "7110",
                            "gl_title": "هزینه‌های حقوق و دستمزد",
                            "sl_code": "711001",
                            "sl_title": "حقوق پایه",
                            "debit_rial": 600_000_000,
                            "credit_rial": 0,
                            "net_rial": 600_000_000,
                            "item_count": 5,
                            "last_date": datetime(2026, 4, 10),
                        }
                    ])
                return _FakeResult([
                    {
                        "gl_code": "7110",
                        "gl_title": "هزینه‌های حقوق و دستمزد",
                        "sl_code": "711001",
                        "sl_title": "حقوق پایه",
                        "debit_rial": 500_000_000,
                        "credit_rial": 0,
                        "net_rial": 500_000_000,
                        "item_count": 5,
                        "last_date": datetime(2025, 4, 10),
                    }
                ])
            if "sales_sl_codes" in sql:
                if params["fy_id"] == 7:
                    return _FakeResult([
                        {"sl_code": "611001", "dl_code": "810001", "dl_title": "مشتری B2B", "voucher_date": date(2026, 4, 25), "credit_minus_debit": 4_000_000_000},
                        {"sl_code": "611017", "dl_code": "900001", "dl_title": "مشتری صادراتی", "voucher_date": date(2026, 4, 25), "credit_minus_debit": 2_000_000_000},
                        # Excluded from Rahkaran: mapped hybrid/tehran wh/e.sales & unmapped raw material
                        {"sl_code": "611001", "dl_code": "810200", "dl_title": "هیبرید تهران", "voucher_date": date(2026, 4, 25), "credit_minus_debit": 9_000_000_000},
                        {"sl_code": "611001", "dl_code": "810300", "dl_title": "انبار پخش تهران", "voucher_date": date(2026, 4, 25), "credit_minus_debit": 3_000_000_000},
                        {"sl_code": "611001", "dl_code": "106132", "dl_title": "دیلمی - خریدار مواد اولیه", "voucher_date": date(2026, 4, 25), "credit_minus_debit": 5_000_000_000},
                    ])
                return _FakeResult([
                    {"sl_code": "611001", "dl_code": "810001", "dl_title": "مشتری B2B", "voucher_date": date(2025, 4, 25), "credit_minus_debit": 4_000_000_000},
                ])
            if "ag.Code = :expense_group_code" in sql and "GROUP BY v.Date" in sql:
                if params["fy_id"] == 7:
                    return _FakeResult([
                        {"voucher_date": date(2026, 4, 25), "debit_minus_credit": 600_000_000},
                    ])
                return _FakeResult([
                    {"voucher_date": date(2025, 4, 25), "debit_minus_credit": 500_000_000},
                ])
            raise AssertionError(f"Unexpected Rahkaran SQL: {sql}")

        def karamad_handler(sql: str, params: dict[str, Any]):
            if "FROM dbo.tblFiscalYear" in sql:
                return _FakeResult([
                    {"id": 10, "title": "1405", "DateStart": date(2026, 3, 21), "DateEnd": date(2027, 3, 20)},
                    {"id": 9, "title": "1404", "DateStart": date(2025, 3, 21), "DateEnd": date(2026, 3, 20)},
                ])
            if "FROM dbo.tblVoucherLinesTemp" in sql and "GROUP BY g.Code, g.Name, s.Code, s.Name" in sql:
                if params["fy_id"] == 10:
                    return _FakeResult([
                        {
                            "gl_code": "81",
                            "gl_title": "هزینه های حقوق و دستمزد",
                            "sl_code": "8138",
                            "sl_title": "پورسانت",
                            "debit_rial": 400_000_000,
                            "credit_rial": 0,
                            "net_rial": 400_000_000,
                            "item_count": 3,
                            "last_date": date(2026, 4, 15),
                        }
                    ])
                return _FakeResult([
                    {
                        "gl_code": "81",
                        "gl_title": "هزینه های حقوق و دستمزد",
                        "sl_code": "8138",
                        "sl_title": "پورسانت",
                        "debit_rial": 500_000_000,
                        "credit_rial": 0,
                        "net_rial": 500_000_000,
                        "item_count": 3,
                        "last_date": date(2025, 4, 15),
                    }
                ])
            if "GROUP BY gr.Code, g.Code" in sql:
                if params["fy_id"] == 10:
                    return _FakeResult([
                        {"group_code": 6, "gl_code": 61, "branch_name": "هیبرید تهران", "voucher_date": date(2026, 4, 25), "credit_minus_debit": 3_000_000_000, "debit_minus_credit": 0},
                        {"group_code": 6, "gl_code": 61, "branch_name": "زنجیره ای", "voucher_date": date(2026, 4, 25), "credit_minus_debit": 1_200_000_000, "debit_minus_credit": 0},
                        {"group_code": 6, "gl_code": 62, "branch_name": "اینترنتی", "voucher_date": date(2026, 4, 25), "credit_minus_debit": -200_000_000, "debit_minus_credit": 0},
                        # Excluded: non-sales branch or non-sales GL (63/65)
                        {"group_code": 6, "gl_code": 61, "branch_name": "دفتر مرکزی", "voucher_date": date(2026, 4, 25), "credit_minus_debit": 7_000_000_000, "debit_minus_credit": 0},
                        {"group_code": 8, "gl_code": 81, "branch_name": "هیبرید تهران", "voucher_date": date(2026, 4, 25), "credit_minus_debit": 0, "debit_minus_credit": 400_000_000},
                    ])
                return _FakeResult([
                    {"group_code": 6, "gl_code": 61, "branch_name": "هیبرید تهران", "voucher_date": date(2025, 4, 25), "credit_minus_debit": 4_000_000_000, "debit_minus_credit": 0},
                    {"group_code": 8, "gl_code": 81, "branch_name": "هیبرید تهران", "voucher_date": date(2025, 4, 25), "credit_minus_debit": 0, "debit_minus_credit": 500_000_000},
                ])
            raise AssertionError(f"Unexpected Karamad SQL: {sql}")

        svc = ExpensesService(
            engine=_FakeEngine(rahkaran_handler),
            karamad_engine=_FakeEngine(karamad_handler),
            channel_map={"810001": "b2b", "810200": "hybrid", "810300": "tehran wh"},
        )
        res = svc.sales_analysis(source="all", years=("1405", "1404"))
        self.assertEqual(res["status"], "success")
        y1405 = res["years"]["1405"]
        y1404 = res["years"]["1404"]
        self.assertEqual(y1405["total_sales_rial"], 10_000_000_000.0)
        self.assertEqual(y1405["total_expenses_rial"], 1_000_000_000.0)
        self.assertEqual(y1405["expense_to_sales_pct"], 10.0)
        self.assertEqual(y1405["sales_per_expense_ratio"], 10.0)
        self.assertEqual(y1405["top_categories"][0]["pct_of_sales"], 10.0)
        self.assertEqual(y1405["monthly"][0]["month"], 2)
        self.assertTrue(all(row["month"] != 1 for row in y1405["monthly"]))
        self.assertEqual(y1405["monthly"][0]["expense_to_sales_pct"], 10.0)

        self.assertEqual(y1404["total_sales_rial"], 8_000_000_000.0)
        self.assertEqual(y1404["total_expenses_rial"], 1_000_000_000.0)
        self.assertEqual(y1404["expense_to_sales_pct"], 12.5)
        self.assertEqual(res["comparison"]["ratio_diff_pp"], -2.5)
        self.assertEqual(res["comparison"]["status"], "improved")
        self.assertTrue(len(res["comparison"]["insights"]) >= 3)

    def test_sales_analysis_excludes_intercompany_raw_materials_and_non_operating(self):
        def rahkaran_handler(sql: str, params: dict[str, Any]):
            if "FROM GNR3.FiscalYear" in sql:
                return _FakeResult([{"id": 7, "title": "1405"}])
            if "GROUP BY g.Code, g.Title, s.Code, s.Title" in sql:
                return _FakeResult([])
            if "sales_sl_codes" in sql:
                return _FakeResult([
                    {"sl_code": "611001", "dl_code": "810001", "dl_title": "مشتری B2B", "voucher_date": date(2026, 4, 1), "credit_minus_debit": 5_000_000_000},
                    {"sl_code": "611001", "dl_code": "999999", "dl_title": "مشتری جدید B2B", "voucher_date": date(2026, 4, 1), "credit_minus_debit": 1_000_000_000},
                    {"sl_code": "611017", "dl_code": "777777", "dl_title": "صادراتی", "voucher_date": date(2026, 4, 1), "credit_minus_debit": 2_000_000_000},
                    {"sl_code": "611001", "dl_code": "810200", "dl_title": "هیبرید غرب", "voucher_date": date(2026, 4, 1), "credit_minus_debit": 4_000_000_000},
                    {"sl_code": "611001", "dl_code": "810300", "dl_title": "انبار تهران", "voucher_date": date(2026, 4, 1), "credit_minus_debit": 3_000_000_000},
                    {"sl_code": "611001", "dl_code": "810400", "dl_title": "دیجی کالا", "voucher_date": date(2026, 4, 1), "credit_minus_debit": 1_500_000_000},
                    {"sl_code": "611001", "dl_code": "106132", "dl_title": "خریدار مواد اولیه", "voucher_date": date(2026, 4, 1), "credit_minus_debit": 6_000_000_000},
                    {"sl_code": "612004", "dl_code": "100001", "dl_title": "سایر درآمد", "voucher_date": date(2026, 4, 1), "credit_minus_debit": 900_000_000},
                ])
            if "ag.Code = :expense_group_code" in sql and "GROUP BY v.Date" in sql:
                return _FakeResult([])
            raise AssertionError(f"Unexpected Rahkaran SQL: {sql}")

        def karamad_handler(sql: str, params: dict[str, Any]):
            if "FROM dbo.tblFiscalYear" in sql:
                return _FakeResult([{"id": 10, "title": "1405", "DateStart": date(2026, 3, 21), "DateEnd": date(2027, 3, 20)}])
            if "FROM dbo.tblVoucherLinesTemp" in sql and "GROUP BY g.Code, g.Name, s.Code, s.Name" in sql:
                return _FakeResult([])
            if "GROUP BY gr.Code, g.Code" in sql:
                return _FakeResult([
                    {"group_code": 6, "gl_code": 61, "branch_name": "هیبرید اصفهان", "voucher_date": date(2026, 4, 1), "credit_minus_debit": 3_000_000_000, "debit_minus_credit": 0},
                    {"group_code": 6, "gl_code": 61, "branch_name": "تهران - شرق", "voucher_date": date(2026, 4, 1), "credit_minus_debit": 500_000_000, "debit_minus_credit": 0},
                    {"group_code": 6, "gl_code": 61, "branch_name": "زنجیره ای", "voucher_date": date(2026, 4, 1), "credit_minus_debit": 1_000_000_000, "debit_minus_credit": 0},
                    {"group_code": 6, "gl_code": 61, "branch_name": "اینترنتی", "voucher_date": date(2026, 4, 1), "credit_minus_debit": 500_000_000, "debit_minus_credit": 0},
                    {"group_code": 6, "gl_code": 63, "branch_name": "هیبرید اصفهان", "voucher_date": date(2026, 4, 1), "credit_minus_debit": 800_000_000, "debit_minus_credit": 0},
                    {"group_code": 6, "gl_code": 61, "branch_name": "بدون شعبه", "voucher_date": date(2026, 4, 1), "credit_minus_debit": 700_000_000, "debit_minus_credit": 0},
                ])
            raise AssertionError(f"Unexpected Karamad SQL: {sql}")

        svc = ExpensesService(
            engine=_FakeEngine(rahkaran_handler),
            karamad_engine=_FakeEngine(karamad_handler),
            channel_map={"810001": "b2b", "810200": "hybrid", "810300": "tehran wh", "810400": "e.sales"},
        )
        res = svc.sales_analysis(source="all", years=("1405",))
        # Rahkaran: 5B (mapped b2b) + 1B (unmapped b2b) + 2B (export) = 8B
        # Karamad: 3B (hybrid) + 0.5B (tehran-shargh) + 1B (chain) + 0.5B (online) = 5B
        self.assertEqual(res["years"]["1405"]["total_sales_rial"], 13_000_000_000.0)
        # All vouchers in this test are in Farvardin (2026-04-01), so monthly excludes month 1
        self.assertEqual(res["years"]["1405"]["monthly"], [])

    def test_auth_module_registration(self):
        self.assertIn("expenses", auth_modules.MODULES)
        self.assertEqual(auth_modules.MODULES["expenses"]["group"], "finance")
        self.assertIn("expenses", auth_modules.MODULES["expenses"]["views"])
        self.assertTrue(any(prefix == "/api/v1/finance/expenses" for prefix, _ in auth_modules.API_RULES))


if __name__ == "__main__":
    unittest.main()
