import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.v1.production_forecast import _build_supplier_proposal, _enrich_available_suppliers, _filter_mrp_rows  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.services import mrp_supplier_claims_service as claims_svc  # noqa: E402
from app.services import production_forecast as svc  # noqa: E402


def _temp_dir_context():
    return tempfile.TemporaryDirectory()


def _sample_plan():
    return {
        "overview": {
            "closed_month": "1405/08",
            "months": ["1405/09", "1405/10", "1405/11", "1405/12"],
            "totals": {"hybrid_3m": 100.0, "b2b_3m": 0.0, "demand_3m": 100.0, "production_need": 80.0},
            "seasonality": {"hybrid": [1.0] * 12, "b2b": [1.0] * 12},
        },
        "products": [
            {
                "code": "SKU1",
                "name": "محصول تست ۱",
                "brand": "بیس",
                "category": "اکسیدان",
                "has_forecast": True,
                "inactive": False,
                "produced_18m": True,
                "produced_12m": True,
                "hybrid_class": "A",
                "b2b_class": "B",
                "factory_stock_1_4": 20.0,
                "branch_stock": 0.0,
                "safety": 0.0,
                "safety_3": 0.0,
                "annual_base": 400.0,
                "hybrid_1405/09": 25.0,
                "hybrid_1405/10": 25.0,
                "hybrid_1405/11": 25.0,
                "hybrid_1405/12": 25.0,
                "b2b_1405/09": 0.0,
                "b2b_1405/10": 0.0,
                "b2b_1405/11": 0.0,
                "b2b_1405/12": 0.0,
                "hybrid_3m": 75.0,
                "b2b_3m": 0.0,
                "demand_3m": 75.0,
                "production_need": 55.0,
            },
            {
                "code": "1509901001",
                "name": "کاتالوگ مویی JEVO",
                "brand": "جوو",
                "category": "کاتالوگ",
                "has_forecast": True,
                "inactive": False,
                "produced_18m": False,
                "produced_12m": False,
                "hybrid_class": "B",
                "b2b_class": "C",
                "factory_stock_1_4": 0.0,
                "branch_stock": 0.0,
                "safety": 0.0,
                "safety_3": 0.0,
                "annual_base": 240.0,
                "hybrid_1405/09": 20.0,
                "hybrid_1405/10": 20.0,
                "hybrid_1405/11": 20.0,
                "hybrid_1405/12": 20.0,
                "b2b_1405/09": 0.0,
                "b2b_1405/10": 0.0,
                "b2b_1405/11": 0.0,
                "b2b_1405/12": 0.0,
                "hybrid_3m": 60.0,
                "b2b_3m": 0.0,
                "demand_3m": 60.0,
                "production_need": 60.0,
            },
        ],
    }


def _sample_mrp_doc():
    return {
        "generated_at": "2026-12-09T12:00:00+03:30",
        "formula_rule": "IsMajor=1 AND Status=1",
        "voucher_rule": "iv.State = 2 (فقط اسناد دائم)",
        "active_stores": ["5", "6", "7"],
        "non_bom_default_stores": ["4", "5", "6", "7"],
        "weighing_stores": ["31", "32", "33"],
        "sku_bom": {
            "SKU1": {"bom_title": "فرمول تست", "items": [["RAW1", 2.0]]},
        },
        "ingredients": {
            "RAW1": {
                "code": "RAW1",
                "name": "ماده اولیه تست",
                "unit": "عدد",
                "kind": "raw",
                "is_non_bom": False,
                "stores": [{"store": "5", "store_name": "انبار ۵", "qty": 100.0}],
                "weighing_stock": 10.0,
                "dormant_stock": 0.0,
                "temp_stock": 50.0,
                "open_pr_qty": 40.0,
                "open_prs": [
                    {
                        "number": "7294",
                        "d": "2026-12-07",
                        "pd": "1405/09/16",
                        "demand_d": "2026-12-20",
                        "demand_pd": "1405/09/29",
                        "req_qty": 40.0,
                        "delivered_qty": 0.0,
                        "open_qty": 40.0,
                        "state_label": "در حال اقدام",
                        "description": "درخواست تست",
                    }
                ],
                "suppliers": ["تأمین‌کننده الف"],
            },
            "1509901001": {
                "code": "1509901001",
                "name": "کاتالوگ مویی JEVO",
                "unit": "عدد",
                "kind": "other",
                "is_non_bom": True,
                "non_bom_forecast": {"monthly_base": 15.0, "monthly_sd": 2.0, "abc_class": "B"},
                "stores": [{"store": "4", "store_name": "انبار چهار", "qty": 30.0}],
                "weighing_stock": 0.0,
                "dormant_stock": 0.0,
                "temp_stock": 0.0,
                "open_pr_qty": 0.0,
                "open_prs": [],
                "suppliers": [],
            },
            "1159919001": {
                "code": "1159919001",
                "name": "کاسه رنگ BASE",
                "unit": "عدد",
                "kind": "other",
                "is_non_bom": True,
                "non_bom_forecast": {"monthly_base": 50.0, "monthly_sd": 5.0, "abc_class": "A"},
                "stores": [{"store": "4", "store_name": "انبار چهار", "qty": 95.0}],
                "weighing_stock": 0.0,
                "dormant_stock": 0.0,
                "temp_stock": 0.0,
                "open_pr_qty": 0.0,
                "open_prs": [],
                "suppliers": [],
            },
        },
    }


def test_apply_batch_rounding():
    assert svc.apply_batch_rounding(0, 1000) == (0, 0.0)
    assert svc.apply_batch_rounding(80, 1000) == (250, 250.0)
    assert svc.apply_batch_rounding(250, 1000) == (250, 250.0)
    assert svc.apply_batch_rounding(300, 1000) == (500, 250.0)
    assert svc.apply_batch_rounding(520, 1000) == (750, 250.0)
    assert svc.apply_batch_rounding(80, None) == (80, 0.0)


def test_batch_rounding_in_forecast_and_mrp():
    with tempfile.TemporaryDirectory() as td, patch.object(settings, "forecast_data_dir", td):
        svc._CACHE.clear(); svc._EFFECTIVE_CACHE.clear(); svc._MRP_CACHE.clear()
        plan = _sample_plan()
        mrp_doc = _sample_mrp_doc()
        svc.set_batch_size("SKU1", 1000.0, note="میکسر ۱ تنی", user="tester")

        eff = svc.effective_plan(plan)
        sku1_eff = next(p for p in eff["products"] if p["code"] == "SKU1")
        # 4m demand = 100, stock = 20 -> raw need = 80 -> rounds up to 250
        assert sku1_eff["raw_production_need"] == 80.0
        assert sku1_eff["production_need"] == 250.0

        hz = svc.product_horizons(plan["products"][0], plan["overview"]["months"], seasonality=plan["overview"]["seasonality"])
        # 4m raw need = 100 - 20 = 80 -> rounds up to 250
        assert hz["raw_production_need_4"] == 80
        assert hz["production_need_4"] == 250
        assert hz["min_batch_qty"] == 250.0

        computed = svc.compute_mrp(plan, mrp_doc, 4)
        raw1 = next(r for r in computed["rows"] if r["code"] == "RAW1")
        # 250 units * 2.0 = 500 required; stock=100 -> gross=400; open_pr=40 -> net_buy=360
        assert raw1["required_qty"] == 500.0
        assert raw1["current_stock"] == 100.0
        assert raw1["temp_stock"] == 50.0
        assert raw1["net_buy_qty"] == 360.0
        assert raw1["open_pr_count"] == 1
        assert raw1["open_prs"][0]["number"] == "7294"


def test_non_bom_forecast_and_store4():
    with tempfile.TemporaryDirectory() as td, patch.object(settings, "forecast_data_dir", td):
        svc._CACHE.clear(); svc._EFFECTIVE_CACHE.clear(); svc._MRP_CACHE.clear()
        plan = _sample_plan()
        mrp_doc = _sample_mrp_doc()
        computed = svc.compute_mrp(plan, mrp_doc, 4)

        cat_row = next(r for r in computed["rows"] if r["code"] == "1509901001")
        assert cat_row["is_non_bom"] is True
        assert cat_row["demand_source"] == "forecast_plan"
        # 4m demand = 80, Store 4 stock = 30 -> net_buy = 50
        assert cat_row["required_qty"] == 80.0
        assert cat_row["current_stock"] == 30.0
        assert cat_row["net_buy_qty"] == 50.0

        bowl_row = next(r for r in computed["rows"] if r["code"] == "1159919001")
        assert bowl_row["is_non_bom"] is True
        assert bowl_row["demand_source"] == "outflow_forecast"
        # 4m demand = 50*4 + safety (5*2=10) = 210; Store 4 stock = 95 -> net_buy = 115
        assert bowl_row["required_qty"] == 210.0
        assert bowl_row["current_stock"] == 95.0
        assert bowl_row["net_buy_qty"] == 115.0

        nb_only = _filter_mrp_rows(computed["rows"], "non_bom", "all", "")
        assert {r["code"] for r in nb_only} == {"1509901001", "1159919001"}


def test_export_only_sku_flows_into_mrp():
    with tempfile.TemporaryDirectory() as td, patch.object(settings, "forecast_data_dir", td):
        svc._CACHE.clear(); svc._EFFECTIVE_CACHE.clear(); svc._MRP_CACHE.clear()
        plan = _sample_plan()
        plan["overview"]["totals"]["export_3m"] = 200.0
        plan["products"].append({
            "code": "EXP1",
            "name": "خمیردندان صادراتی تست",
            "brand": "اورادنت",
            "category": "خمیردندان",
            "has_forecast": True,
            "inactive": False,
            "produced_18m": True,
            "produced_12m": True,
            "hybrid_class": None,
            "b2b_class": None,
            "factory_stock_1_4": 10.0,
            "branch_stock": 0.0,
            "safety": 0.0,
            "safety_3": 0.0,
            "annual_base": 400.0,
            "export_12m_actual": 400.0,
            "hybrid_1405/09": 0.0, "hybrid_1405/10": 0.0, "hybrid_1405/11": 0.0, "hybrid_1405/12": 0.0,
            "b2b_1405/09": 0.0, "b2b_1405/10": 0.0, "b2b_1405/11": 0.0, "b2b_1405/12": 0.0,
            "export_1405/09": 50.0, "export_1405/10": 50.0, "export_1405/11": 50.0, "export_1405/12": 50.0,
            "hybrid_3m": 0.0,
            "b2b_3m": 0.0,
            "export_3m": 200.0,
            "demand_3m": 200.0,
            "production_need": 190.0,
        })
        mrp_doc = _sample_mrp_doc()
        mrp_doc["sku_bom"]["EXP1"] = {"bom_title": "فرمول صادراتی", "items": [["RAW_EXP", 3.0]]}
        mrp_doc["ingredients"]["RAW_EXP"] = {
            "code": "RAW_EXP",
            "name": "ماده اولیه صادراتی",
            "unit": "عدد",
            "kind": "raw",
            "is_non_bom": False,
            "stores": [{"store": "5", "store_name": "انبار ۵", "qty": 70.0}],
            "weighing_stock": 0.0,
            "dormant_stock": 0.0,
            "temp_stock": 0.0,
            "open_pr_qty": 0.0,
            "open_prs": [],
            "suppliers": [],
        }

        eff = svc.effective_plan(plan)
        assert eff["overview"]["totals"]["export_3m"] == 200.0
        exp_prod = next(p for p in eff["products"] if p["code"] == "EXP1")
        hz = svc.product_horizons(exp_prod, eff["overview"]["months"], seasonality=eff["overview"]["seasonality"])
        assert hz["demand_4"] == 200.0
        assert hz["production_need_4"] == 190

        computed = svc.compute_mrp(plan, mrp_doc, 4)
        raw_exp = next(r for r in computed["rows"] if r["code"] == "RAW_EXP")
        assert raw_exp["required_qty"] == 570.0
        assert raw_exp["net_buy_qty"] == 500.0


def test_supplier_claims_dedup_and_proposal_enrichment():
    from datetime import date

    class _FakeMappings:
        def __init__(self, rows):
            self._rows = rows

        def all(self):
            return self._rows

    class _FakeResult:
        def __init__(self, rows):
            self._rows = rows

        def mappings(self):
            return _FakeMappings(self._rows)

    class _FakeConn:
        def __init__(self, log_list):
            self.calls = 0
            self.log_list = log_list

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, stmt, params=None):
            self.calls += 1
            sql = str(stmt)
            self.log_list.append((sql, params))
            if "FROM PRC3.Quotation q" in sql:
                return _FakeResult([
                    {
                        "QuotationID": 90,
                        "QuotationNumber": "1404.00900",
                        "QuotationDate": date(2026, 3, 20),  # 1404/12/29 - should be excluded
                        "QState": 3,
                        "SupplierID": 910,
                        "SupplierName": "هونام تجارت گیاه گستر",
                        "DLCode": "130853",
                        "PartCode": "3100250002",
                        "PartName": "قوطی اکسیدان جوو 750 میل آبی",
                        "UnitName": "عدد",
                        "PRItemID": 19000,
                        "Qty": 5000.0,
                        "Fee": 1.0,
                        "NetPrice": 5000.0,
                        "DeliveredQty": 0.0,
                        "OrderID": None,
                        "OrderNumber": None,
                        "OrderDate": None,
                    },
                    {
                        "QuotationID": 100,
                        "QuotationNumber": "1405.00092",
                        "QuotationDate": date(2026, 12, 10),
                        "QState": 3,
                        "SupplierID": 910,
                        "SupplierName": "هونام تجارت گیاه گستر",
                        "DLCode": "130853",
                        "PartCode": "3100250002",
                        "PartName": "قوطی اکسیدان جوو 750 میل آبی",
                        "UnitName": "عدد",
                        "PRItemID": 19340,
                        "Qty": 25000.0,
                        "Fee": 1.0,
                        "NetPrice": 25000.0,
                        "DeliveredQty": 19240.0,
                        "OrderID": 16178,
                        "OrderNumber": "9784",
                        "OrderDate": date(2026, 12, 6),
                    },
                    {
                        "QuotationID": 99,
                        "QuotationNumber": "1405.00082",
                        "QuotationDate": date(2026, 12, 6),
                        "QState": 8,
                        "SupplierID": 910,
                        "SupplierName": "هونام تجارت گیاه گستر",
                        "DLCode": "130853",
                        "PartCode": "3100250002",
                        "PartName": "قوطی اکسیدان جوو 750 میل آبی",
                        "UnitName": "عدد",
                        "PRItemID": 19340,
                        "Qty": 19240.0,
                        "Fee": 1.0,
                        "NetPrice": 19240.0,
                        "DeliveredQty": 19240.0,
                        "OrderID": 16178,
                        "OrderNumber": "9784",
                        "OrderDate": date(2026, 12, 6),
                    },
                ])
            if "FROM PRC3.[Order] o" in sql:
                return _FakeResult([
                    {
                        "OrderID": 15000,
                        "OrderNumber": "8900",
                        "OrderDate": date(2026, 3, 15),  # 1404/12/24 - should be excluded
                        "OState": 4,
                        "OIState": 4,
                        "SupplierID": 910,
                        "SupplierName": "هونام تجارت گیاه گستر",
                        "DLCode": "130853",
                        "PartCode": "3100250002",
                        "PartName": "قوطی اکسیدان جوو 750 میل آبی",
                        "UnitName": "عدد",
                        "PRItemID": 18999,
                        "Qty": 3000.0,
                        "Fee": 1.0,
                        "NetPrice": 3000.0,
                        "DeliveredQty": 0.0,
                    },
                    {
                        "OrderID": 16178,
                        "OrderNumber": "9784",
                        "OrderDate": date(2026, 12, 6),
                        "OState": 4,
                        "OIState": 4,
                        "SupplierID": 910,
                        "SupplierName": "هونام تجارت گیاه گستر",
                        "DLCode": "130853",
                        "PartCode": "3100250002",
                        "PartName": "قوطی اکسیدان جوو 750 میل آبی",
                        "UnitName": "عدد",
                        "PRItemID": 19340,
                        "Qty": 19240.0,
                        "Fee": 1.0,
                        "NetPrice": 19240.0,
                        "DeliveredQty": 19240.0,
                    },
                ])
            return _FakeResult([])

    executed_queries = []

    class _FakeEngine:
        def connect(self):
            return _FakeConn(executed_queries)

    service = claims_svc.MrpSupplierClaimsService(engine=_FakeEngine())
    pending = service._fetch_pending_procurement()
    assert len(executed_queries) == 2
    for _sql, q_params in executed_queries:
        assert q_params == {"start_date": date(2026, 3, 21)}
    assert len(pending) == 1
    assert pending[0]["quotation_no"] == "1405.00092"
    assert pending[0]["order_no"] == "9784"
    assert pending[0]["ordered_qty"] == 25000.0
    assert pending[0]["delivered_qty"] == 19240.0
    assert pending[0]["remaining_qty"] == 5760.0
    assert pending[0]["has_real_price"] is False

    # Test _enrich_available_suppliers & _build_supplier_proposal with mocked claims
    fake_summary = {
        claims_svc._norm_sup("هونام تجارت گیاه گستر"): {
            "supplier_name": "هونام تجارت گیاه گستر",
            "supplier_id": 910,
            "dl_code": "130853",
            "open_proforma_items_count": 1,
            "open_proforma_qty_total": 5760.0,
            "prepayment_balance_rial": 15503650997.0,
            "prepayment_balance_toman": 1550365100.0,
            "paid_proforma_count": 3,
            "open_cheque_count": 0,
            "open_cheque_rial": 0.0,
            "prepayment_status_label": "ورود خورده · بدون فاکتور/سند",
        },
        claims_svc._norm_sup("آناهیتا پلاست زمرد"): {
            "supplier_name": "آناهیتا پلاست زمرد",
            "supplier_id": 643,
            "dl_code": "130999",
            "open_proforma_items_count": 2,
            "open_proforma_qty_total": 200000.0,
            "prepayment_balance_rial": 0.0,
            "prepayment_balance_toman": 0.0,
            "paid_proforma_count": 0,
            "open_cheque_count": 0,
            "open_cheque_rial": 0.0,
            "prepayment_status_label": "",
        },
    }
    fake_detail = {
        "available": True,
        "supplier_name": "هونام تجارت گیاه گستر",
        "dl_code": "130853",
        "financial": {"balance_rial": 15503650997.0, "balance_toman": 1550365100.0, "open_cheque_count": 0, "status_label": "ورود خورده · بدون فاکتور/سند"},
        "pending_items": pending,
        "pending_items_count": 1,
        "paid_proformas": [{"proforma_no": "51", "payment_toman": 1375000000.0, "cheque_toman": 0.0, "total_paid_toman": 1375000000.0, "open_cheque_count": 0, "sample_descriptions": ["پرداخت 50% پ ف 51"]}],
        "paid_proformas_count": 1,
        "recent_payments": [],
        "open_cheques": [],
    }

    with patch.object(claims_svc, "get_all_supplier_claims_summary", return_value=fake_summary), \
         patch.object(claims_svc, "get_supplier_claims_detail", return_value=fake_detail):
        enriched = _enrich_available_suppliers([{"supplier": "هونام تجارت گیاه گستر", "total": 4, "to_buy": 2, "in_transit": 1}])
        assert len(enriched) == 2
        honam = next(s for s in enriched if s["supplier"] == "هونام تجارت گیاه گستر")
        assert honam["open_proforma_items_count"] == 1
        assert honam["prepayment_balance_toman"] == 1550365100.0
        anahita = next(s for s in enriched if s["supplier"] == "آناهیتا پلاست زمرد")
        assert anahita["open_proforma_items_count"] == 2
        assert anahita["total"] == 0

        mrp_doc = _sample_mrp_doc()
        mrp_doc["ingredients"]["RAW1"]["procurement_invoices"] = [{"supplier": "هونام تجارت گیاه گستر", "unit_price": 1000.0, "net_unit_price": 1090.0, "pd": "1405/08/01", "qty": 500.0}]
        all_rows = [{
            "code": "RAW1", "name": "ماده اولیه تست", "unit": "عدد", "item_group": "اسانس",
            "required_qty": 300.0, "current_stock": 100.0, "weighing_stock": 0.0,
            "open_pr_qty": 75.0, "open_pr_count": 2,
            "open_prs": [
                {"number": "6001", "pd": "1404/12/20", "d": "2026-03-11", "open_qty": 50.0},
                {"number": "7001", "pd": "1405/02/10", "d": "2026-04-30", "open_qty": 25.0},
            ],
            "net_buy_qty": 125.0,
            "typical_order_qty": 200.0, "suppliers": ["هونام تجارت گیاه گستر"], "status": "buy",
            "last_unit_price": 1000.0, "last_net_unit_price": 1090.0, "last_invoice_pd": "1405/08/01",
        }]
        prop = _build_supplier_proposal(mrp_doc, all_rows, "هونام تجارت گیاه گستر")
        assert prop["to_buy_count"] == 1
        assert prop["in_transit_count"] == 1
        assert prop["in_transit_items"][0]["open_pr_qty"] == 25.0
        assert prop["in_transit_items"][0]["open_pr_count"] == 1
        assert prop["pending_proforma_count"] == 1
        assert prop["paid_proforma_count"] == 1
        assert prop["prepayment_balance_toman"] == 1550365100.0
        assert prop["supplier_claims"]["available"] is True

    # Test fail-safe fallback when SQL Server raises
    with patch.object(claims_svc._default_service, "get_all_supplier_claims_summary", side_effect=RuntimeError("db down")), \
         patch.object(claims_svc._default_service, "get_supplier_claims_detail", side_effect=RuntimeError("db down")):
        assert claims_svc.get_all_supplier_claims_summary() == {}
        fallback = claims_svc.get_supplier_claims_detail("هونام")
        assert fallback["available"] is False
        assert fallback["pending_items"] == []


def test_mrp_purchase_filters_and_sorting():
    rows = [
        {
            "code": "L1", "name": "لیبل جدید", "unit": "عدد", "kind": "packaging", "status": "buy",
            "required_qty": 100.0, "current_stock": 10.0, "net_buy_qty": 90.0,
            "bought_1404": 0.0, "bought_1405": 5000.0, "used_1404": 100.0, "used_1405": 200.0,
            "last_invoice_pd": "1405/08/20", "last_purchase_pd": "1405/08/21",
            "last_unit_price": 10000.0, "last_net_unit_price": 11000.0,
        },
        {
            "code": "L2", "name": "لیبل پارسال", "unit": "عدد", "kind": "packaging", "status": "buy",
            "required_qty": 200.0, "current_stock": 50.0, "net_buy_qty": 150.0,
            "bought_1404": 3000.0, "bought_1405": 0.0, "used_1404": 400.0, "used_1405": 150.0,
            "last_invoice_pd": "", "last_purchase_pd": "1404/11/15",
            "last_unit_price": 5000.0, "last_net_unit_price": 5500.0,
        },
        {
            "code": "L3", "name": "لیبل بدون خرید", "unit": "عدد", "kind": "packaging", "status": "covered",
            "required_qty": 50.0, "current_stock": 100.0, "net_buy_qty": 0.0,
            "bought_1404": 0.0, "bought_1405": 0.0, "used_1404": 0.0, "used_1405": 0.0,
            "last_invoice_pd": "", "last_purchase_pd": None,
            "last_unit_price": 0.0, "last_net_unit_price": 0.0,
        },
    ]

    assert [r["code"] for r in _filter_mrp_rows(rows, "all", "all", "", purchase_filter="bought_1405")] == ["L1"]
    assert [r["code"] for r in _filter_mrp_rows(rows, "all", "all", "", purchase_filter="bought_1404")] == ["L2"]
    assert [r["code"] for r in _filter_mrp_rows(rows, "all", "all", "", purchase_filter="bought_1404_1405")] == ["L1", "L2"]
    assert [r["code"] for r in _filter_mrp_rows(rows, "all", "all", "", purchase_filter="has_price")] == ["L1", "L2"]

    # Date sorting: desc puts newest first, asc puts oldest non-empty first, empty always last
    by_date_desc = _filter_mrp_rows(rows, "all", "all", "", sort_by="last_purchase_date", sort_dir="desc")
    assert [r["code"] for r in by_date_desc] == ["L1", "L2", "L3"]
    assert by_date_desc[0]["last_buy_pd"] == "1405/08/20"
    assert by_date_desc[1]["last_buy_pd"] == "1404/11/15"  # fallback to last_purchase_pd

    by_date_asc = _filter_mrp_rows(rows, "all", "all", "", sort_by="last_purchase_date", sort_dir="asc")
    assert [r["code"] for r in by_date_asc] == ["L2", "L1", "L3"]

    # Price sorting (net unit price with tax in Toman): empty/zero always last
    by_price_desc = _filter_mrp_rows(rows, "all", "all", "", sort_by="last_price", sort_dir="desc")
    assert [r["code"] for r in by_price_desc] == ["L1", "L2", "L3"]
    assert by_price_desc[0]["last_net_unit_price_toman"] == 1100.0
    assert by_price_desc[1]["last_net_unit_price_toman"] == 550.0

    by_price_asc = _filter_mrp_rows(rows, "all", "all", "", sort_by="last_price", sort_dir="asc")
    assert [r["code"] for r in by_price_asc] == ["L2", "L1", "L3"]

    # Bought year sorting
    assert [r["code"] for r in _filter_mrp_rows(rows, "all", "all", "", sort_by="bought_1405", sort_dir="desc")][0] == "L1"
    assert [r["code"] for r in _filter_mrp_rows(rows, "all", "all", "", sort_by="bought_1404", sort_dir="desc")][0] == "L2"


if __name__ == "__main__":
    test_apply_batch_rounding()
    test_batch_rounding_in_forecast_and_mrp()
    test_non_bom_forecast_and_store4()
    test_export_only_sku_flows_into_mrp()
    test_supplier_claims_dedup_and_proposal_enrichment()
    test_mrp_purchase_filters_and_sorting()
    print("ALL 6 MRP ENHANCEMENT TESTS PASSED")
